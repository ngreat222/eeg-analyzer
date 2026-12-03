"""Saved signals and measured outcomes for one recording's preprocessing steps."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp
import os

import numpy as np

from . import project as pj


@contextmanager
def output_folder(project, group):
    parent = Path(project.folder) / "clean" / group
    parent.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(dir=parent))
    try:
        yield folder
    except Exception:
        # Only remove files in the newly-created folder, including split FIF parts.
        for part in folder.iterdir():
            part.unlink()
        folder.rmdir()
        raise


def _stamp(path):
    if not path:
        return None
    p = Path(path)
    try:
        stat = p.stat()
        return [str(p), stat.st_size, stat.st_mtime_ns]
    except OSError:
        return [str(p), None, None]


def source_settings(subj, rec):
    path = Path(rec.source)
    companions = {".set": (".fdt",), ".vhdr": (".eeg", ".vmrk", ".dat")}.get(path.suffix.lower(), ())
    return dict(source=_stamp(path), companions=[_stamp(path.with_suffix(s)) for s in companions],
                locs=_stamp(subj.locs), rename=subj.rename_from_locs, non_eeg=rec.non_eeg,
                bads=rec.bads, segments=rec.bad_segments)


def ica_input_key(project, subject, record, source):
    path, _, _ = pj._step_base(record, "ICA", source)
    return path, source_settings(subject, record), _stamp(project.path(path)) if path else None


def step_settings(pipe, rec, step):
    params = {key: getattr(pipe, key) for key in pj._STEP_FIELDS.get(step, ())}
    if step == "ICA":
        params.update(manual=rec.ica_manual, reviewed=rec.reviewed_ica,
                      marked=list(rec.ica_exclude) if rec.ica_manual else [])
    return params


def _legacy(rec):
    return dict(step="已有连续结果", input="", output=rec.clean_file, input_ica={},
                result_ica=rec.processed_ica, status=rec.status, bads=list(rec.bads),
                bad_segments=deepcopy(rec.bad_segments), params={},
                outcome="历史文件仅保存了最终信号，可查看该结果或回到原始记录。")


def versions(rec):
    items = {item["output"]: item for item in (*rec.step_archive, *rec.step_history) if item.get("output")}
    if rec.clean_file and rec.clean_file not in items:
        items[rec.clean_file] = _legacy(rec)
    # Early single-step versions could start from an older full FIF without
    # keeping its metadata in their history. Its input itself is recoverable.
    for item in list(items.values()):
        base = item.get("input", "")
        if base and base not in items:
            items[base] = dict(_legacy(rec), output=base, status=pj.REC_PARTIAL, result_ica=item.get("input_ica", {}))
    return items


def remember_replaced(old, target):
    active = {item["output"] for item in target.step_history}
    target.step_archive = [item for path, item in versions(old).items() if path not in active]


def restore(project, subject, record, output):
    """Switch the current signal without rerunning a filter or removing a saved branch."""
    if output == record.clean_file:
        return
    staged = pj._stage_continuous(project, subject, record)
    _, target = staged.get_rec(record.id)
    all_entries = versions(target)
    if output:
        if output not in all_entries or not Path(project.path(output)).is_file():
            raise ValueError("这条记录的步骤结果文件已移动或缺失，无法恢复。")
        branch, seen = [], set()
        path = output
        while path in all_entries:
            if path in seen:
                raise ValueError("处理历史中的步骤相互引用，请重新选择输入。")
            seen.add(path)
            item = all_entries[path]
            branch.append(item)
            path = item.get("input", "")
        target.step_history = list(reversed(branch))
        entry = branch[0]
        target.status = entry.get("status", pj.REC_PARTIAL)
        signature = target.step_history[0].get("source_settings")
        if (signature and signature != source_settings(subject, target)
                or any("before" in node and node["step"] in pj.SINGLE_STEPS and
                       node["params"] != step_settings(staged.pipeline, target, node["step"])
                       for node in target.step_history)):
            target.status = pj.REC_RAW
        params = entry.get("params", {})
        previous_ica = dict(mode=params["mode"], exclude=params["exclude"]) if "mode" in params else entry.get("input_ica", {})
        target.processed_ica = deepcopy(entry.get("result_ica", previous_ica))
    else:
        target.step_history, target.status, target.processed_ica = [], pj.REC_RAW, {}
    target.clean_file = output
    pj._publish_continuous(project, staged, subject, record)


def skip_reason(step, raw, pipe):
    if step == "陷波" and not pipe.notch:
        return "未设置陷波频率。"
    if step == "陷波" and not 0 < pipe.notch < raw.info["sfreq"] / 2:
        return "陷波频率应大于零并低于当前采样率的一半。"
    if step == "高低通" and not (pipe.l_freq or pipe.h_freq):
        return "未设置高通或低通截止频率。"
    if step == "重采样" and pipe.resample <= 0:
        return "未设置目标采样率。"
    if step == "重采样" and pipe.resample == raw.info["sfreq"]:
        return f"采样率已经是 {pipe.resample:g} Hz。"
    if step == "重参考" and (pipe.reref == "不改变" or pipe.reref == "指定通道" and not pipe.reref_channels.strip()):
        return "未选择新的参考通道。"
    if step == "坏道插值":
        if not pipe.interpolate:
            return "插值已关闭。"
        if not raw.info["bads"]:
            return "没有需要插值的坏导。"
        if raw.get_montage() is None:
            return "缺少电极位置，坏导保留标记。"
    return ""


def _measure(raw):
    sf = float(raw.info["sfreq"])
    picks = [i for i,t in enumerate(raw.get_channel_types()) if t == "eeg"]
    # Bound the read to five seconds; report the measurement window explicitly.
    data = raw.get_data(picks=picks, stop=min(raw.n_times, max(1, round(5 * sf))),
                        reject_by_annotation="omit", verbose=False) if picks else None
    ptp = None
    if data is not None and data.shape[1]:
        spans = np.ptp(data, axis=1)
        spans = spans[np.isfinite(spans)]
        if spans.size:
            ptp = float(np.median(spans) * 1e6)
    return dict(sfreq=sf, channels=len(raw.ch_names), samples=int(raw.n_times), ptp_uv=ptp,
                bads=list(raw.info["bads"]))


def apply_and_save(project, subject, rec, raw, step, folder, dropped, log, ica=None):
    pipe = project.pipeline
    params = step_settings(pipe, rec, step)
    before = _measure(raw)
    input_ica = rec.processed_ica
    result_ica = input_ica
    if step == "通道":
        removed = "、".join(dropped) if dropped else "无"
        outcome = f"输入 {len(raw.ch_names)+len(dropped)} 通道，保留 {len(raw.ch_names)} 个；排除通道：{removed}。"
    elif step == "ICA":
        result_ica = pj._remove_ica(raw, pipe, rec, ica, log)
        excluded = "、".join(f"IC-{n:03d}" for n in result_ica["exclude"])
        outcome = f"排除 {len(result_ica['exclude'])} 个成分" + (f"（{excluded}）。" if excluded else "，保留全部成分。")
    elif step in pj.STEPS:
        pj.filter_raw(raw, pipe, log=log, only_step=step)
        if step == "重采样":
            outcome = f"{before['sfreq']:g} → {raw.info['sfreq']:g} Hz，{before['samples']} → {raw.n_times} 个采样点。"
        elif step == "陷波":
            freqs = np.arange(pipe.notch, before["sfreq"] / 2, pipe.notch) if pipe.harmonics else [pipe.notch]
            outcome = "已对 " + "、".join(f"{f:g}" for f in freqs) + " Hz 做陷波。"
        elif step == "高低通":
            filters = ([f"高通 {pipe.l_freq:g} Hz"] if pipe.l_freq else ["减去各通道中位数"]) + (
                       [f"低通 {pipe.h_freq:g} Hz"] if pipe.h_freq else [])
            outcome = "，".join(filters) + "。"
        elif step == "坏道插值":
            outcome = "已插值：" + "、".join(before["bads"]) + "。"
        else:
            outcome = "已应用" + (pipe.reref_channels + " 参考。" if pipe.reref == "指定通道" else "平均参考。")
    else:
        outcome = "由调用方提供已滤波的连续记录。"
    after = _measure(raw)
    pj._drop_event_annotations(raw)
    dest = folder / f"{len(rec.step_history)+1:02d}-raw.fif"
    existing_files = set(folder.iterdir())
    try:
        raw.save(dest, fmt="double", verbose=False)
    except Exception:
        for part in set(folder.iterdir()) - existing_files:
            part.unlink()
        raise
    output = os.path.relpath(dest, project.folder)
    entry = dict(step=step, input=rec.clean_file, output=output, input_ica=input_ica,
                 result_ica=result_ica, params=params, before=before, after=after, outcome=outcome,
                 bads=list(rec.bads), bad_segments=deepcopy(rec.bad_segments), status=pj.REC_PARTIAL,
                 at=datetime.now().isoformat(timespec="seconds"))
    if not rec.step_history:
        entry["source_settings"] = source_settings(subject, rec)
    rec.step_history.append(entry)
    rec.clean_file, rec.status = output, pj.REC_PARTIAL
    rec.processed_ica = result_ica
    if step == "ICA":
        rec.ica_exclude = list(result_ica["exclude"])
    log(f"{step} · {outcome}")
    return entry


def run_pipeline(project, subj, rec, raw=None, ica=None, log=print):
    staged = pj._stage_continuous(project, subj, rec)
    owner, target = staged.get_rec(rec.id)
    pipe = staged.pipeline
    if sorted(pipe.order) != sorted(pj.STEPS):
        raise ValueError("步骤必须各出现一次。")
    # A partial branch may originate from a different processing order. Reuse
    # only an exact prefix with the same original inputs and step settings.
    planned = ["通道", *pipe.order] + (["ICA"] if pipe.ica else [])
    history = target.step_history
    reusable = []
    if raw is None and target.status != pj.REC_DONE and history and (
            history[0].get("source_settings") == source_settings(owner, target) and history[0]["step"] == "通道"):
        for entry in history:
            step = entry["step"]
            if step not in planned or entry.get("params") != step_settings(pipe, target, step):
                break
            if not Path(project.path(entry["output"])).is_file():
                break
            idx = planned.index(step)
            skipped_before = entry.get("skipped_before", {})
            if list(skipped_before) != planned[:idx] or any(
                    settings != step_settings(pipe, target, name) for name, settings in skipped_before.items()):
                break
            planned = planned[idx+1:]
            reusable.append(entry)
    uses_external = raw is not None
    dropped = []
    if reusable:
        last = reusable[-1]
        raw = pj._read_step_base(staged, owner, target, last["output"], reusable, log)
        target.clean_file, target.processed_ica = last["output"], last.get("result_ica", {})
        log("接续已有结果：" + " → ".join(e["step"] for e in reusable))
    else:
        if raw is None:
            raw, dropped = pj.open_raw(owner, target, pipe, log=log)
        else:
            planned = ["既有滤波结果"] + (["ICA"] if pipe.ica else [])
        target.clean_file, target.processed_ica = "", {}
    target.step_history = reusable
    target.status = pj.REC_PARTIAL
    failure = None
    reused_count = len(reusable)
    skipped, skip_settings = [], {}
    try:
        with output_folder(project, "records") as folder:
            for step in planned:
                try:
                    reason = skip_reason(step, raw, pipe)
                    if reason:
                        skipped.append(f"{step} · {reason}")
                        skip_settings[step] = step_settings(pipe, target, step)
                        log("跳过" + skipped[-1])
                        continue
                    entry = apply_and_save(staged, owner, target, raw, step, folder, dropped, log, ica)
                except Exception as exc:
                    if len(target.step_history) == reused_count:
                        raise
                    failure = exc
                    break
                entry["skipped_before"] = skip_settings
                skip_settings = {}
            if not failure:
                target.status = pj.REC_DONE
                target.step_history[-1]["status"] = pj.REC_DONE
                target.step_history[-1]["skipped"] = skipped
                if not pipe.ica:
                    target.processed_ica = {"mode":"disabled","exclude":[]}
                    target.step_history[-1]["result_ica"] = target.processed_ica
            pj._publish_continuous(project, staged, subj, rec)
            if not any(folder.iterdir()):
                folder.rmdir()
        if failure:
            raise ValueError(f"「{step}」未完成：{failure}。已保留此前步骤，可以修正参数后接着运行。") from failure
    except Exception:
        if not uses_external:
            raw.close()
        raise
    log(f"{rec.id}：预处理完成，{len(raw.ch_names)} 个通道，{raw.times[-1]:.0f} 秒")
    return raw
