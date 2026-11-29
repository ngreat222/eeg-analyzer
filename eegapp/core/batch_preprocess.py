"""Run the saved project pipeline on an explicit list of original recordings."""
import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import project as pj


def history_dir(project):
    return Path(project.folder) / "clean" / "batches"


def run_batch(project, record_ids, progress, stop, log=print):
    records = [project.get_rec(rid) for rid in dict.fromkeys(record_ids)]
    if not records:
        raise ValueError("请勾选需要预处理的连续记录。")
    now = datetime.now()
    root = history_dir(project)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{now:%Y%m%d_%H%M%S_%f}_{uuid4().hex[:8]}.json"
    tmp = path.with_suffix(".tmp")
    pipeline = deepcopy(project.pipeline)
    jobs = [dict(subject=s.name, record=r.id, label=r.label, status="等待", detail="", output="")
            for s, r in records]
    state = dict(started=now.isoformat(sep=" ", timespec="seconds"), finished=False, jobs=jobs,
                 order=list(pipeline.order), ica=pipeline.ica)

    def save():
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    save()
    for i, (subject, record) in enumerate(records):
        job = jobs[i]
        if stop.is_set() or project.pipeline != pipeline:
            reason = "已按要求停止" if stop.is_set() else "项目参数已变化，请按新参数重新开始"
            for index in range(i, len(jobs)):
                jobs[index].update(status="已跳过", detail=reason)
                progress(index, "已跳过", reason)
            break
        job["status"] = "运行中"
        save()
        progress(i, "运行中", record.label)
        log(f"批量预处理 {i+1}/{len(records)} · {subject.name} · {record.id}")
        try:
            with pj.preprocess_recording(project, subject, record, log=log) as raw:
                count = len(record.processed_ica.get("exclude", []))
                info = f"{len(raw.ch_names)} 通道 · {raw.info['sfreq']:g} Hz"
                if pipeline.ica:
                    info += f" · 去除 {count} 个 ICA 成分"
                job.update(status="完成", detail=info, output=record.clean_file)
        except Exception as exc:
            job.update(status="失败", detail=str(exc) or type(exc).__name__)
            log(f"{record.id} 失败：{job['detail']}")
        save()
        progress(i, job["status"], job["detail"])
    state["finished"] = True
    save()
    return path
