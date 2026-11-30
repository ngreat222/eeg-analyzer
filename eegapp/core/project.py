"""项目：一组被试 + 一套预处理设置。所有分析都从项目里的分段数据（Epochs）出发。

一个被试可以有多条记录（例如“文本”“图像”两个条件各录一次）。流程分三步，互不依赖：
    预处理   连续数据 → 干净的连续数据（不需要事件）
    事件     每条记录一张事件表，可以随时导入、添加、改名
    分段     干净数据 + 事件（或固定长度）→ 被试的分段数据，供各项分析使用

项目保存在一个文件夹里：
    project.json              被试、记录、设置
    clean/<记录>-raw.fif      预处理后的连续数据
    events/<记录>.csv         事件表
    epochs/<被试>-epo.fif     分段数据
"""
import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from functools import lru_cache

import mne
import numpy as np

from . import events as ev
from . import reading, single

REC_RAW = "待预处理"
REC_DONE = "已预处理"
REC_PARTIAL = "已单步处理"
STATUS_RAW = "未分段"
STATUS_DONE = "可分析"
EPOCH_EVENTS = "按事件"
EPOCH_FIXED = "固定长度"


STEPS = ("陷波", "高低通", "重采样", "坏道插值", "重参考")
SINGLE_STEPS = ("通道", *STEPS, "ICA")


@dataclass
class Pipeline:
    order: list = field(default_factory=lambda: list(STEPS))
    # 通道与电极
    montage: str = "自动识别"          # 自动识别 / 标准模板名 / 不设置
    reref: str = "不改变"              # 不改变 / 平均参考 / 指定通道
    reref_channels: str = ""
    # 滤波
    notch: float = 50.0               # 0 = 不做
    harmonics: bool = False
    l_freq: float = 0.1               # 0 = 不做
    h_freq: float = 30.0              # 0 = 不做
    resample: float = 0.0             # 0 = 不改变
    # 坏导与 ICA
    interpolate: bool = True
    ica: bool = True
    ica_n: str = ""                   # 空 = 全部；整数或 0–1 小数
    ica_method: str = "fastica"
    ica_auto_eog: bool = True         # 没有眼电通道时用前额电极代替
    # 分段
    epoch_mode: str = EPOCH_EVENTS
    events: list = field(default_factory=list)   # 空 = 全部事件（BAD_ 开头的除外）
    tmin: float = -0.2
    tmax: float = 0.8
    baseline: bool = True
    bl0: float = -0.2
    bl1: float = 0.0
    fixed_len: float = 2.0
    fixed_overlap: float = 0.0
    reject_uv: float = 150.0          # 0 = 不剔除
    # 事件表格的导入方式（批量用）
    event_import: dict = field(default_factory=dict)
    events_explicit: bool = False     # 明确取消全选时，空列表表示没有勾选事件
    segment_limit_uv: float = 150.0   # 自动坏段检测的峰峰阈值


@dataclass
class Recording:
    id: str
    source: str
    condition: str = ""
    status: str = REC_RAW
    non_eeg: list = None              # None = 还没确认，按自动建议
    bads: list = field(default_factory=list)
    ica_exclude: list = field(default_factory=list)
    ica_manual: bool = False          # True = 排除成分由用户手动指定
    bad_segments: list = field(default_factory=list)  # 起止秒、来源
    events_file: str = ""
    clean_file: str = ""
    note: str = ""
    reviewed_ica: str = ""
    processed_ica: dict = field(default_factory=dict)  # 上次成功写入连续数据时的模式和实际排除的成分
    step_history: list = field(default_factory=list)
    record_epochs_file: str = ""

    @property
    def label(self):
        return self.condition or os.path.basename(self.source)


@dataclass
class Subject:
    name: str
    recordings: list = field(default_factory=list)
    status: str = STATUS_RAW
    epochs_file: str = ""
    locs: str = ""                    # 该被试专用的电极位置文件（可选）
    rename_from_locs: bool = False
    n_trials: dict = field(default_factory=dict)
    note: str = ""

    @property
    def source(self):
        return self.recordings[0].source if self.recordings else ""


class Project:
    def __init__(self, folder, name=None):
        self.folder = os.path.abspath(folder)
        self.name = name or os.path.basename(self.folder)
        self.subjects = []
        self.pipeline = Pipeline()
        self._cache = {}
        self.assistant_data = {}
        self._saved_bytes = None

    # ------------------------------------------------------------ 保存与读取
    @property
    def json_path(self):
        return os.path.join(self.folder, "project.json")

    @property
    def epochs_dir(self):
        return os.path.join(self.folder, "epochs")

    def path(self, rel):
        return rel if os.path.isabs(rel) else os.path.join(self.folder, rel)

    def save(self):
        os.makedirs(self.epochs_dir, exist_ok=True)
        subs = []
        for s in self.subjects:
            d = asdict(s)
            d["recordings"] = [asdict(r) for r in s.recordings]
            subs.append(d)
        data = dict(name=self.name, pipeline=asdict(self.pipeline), subjects=subs, version=3)
        if self.assistant_data:
            data["assistant_data"] = self.assistant_data
        # 同一项目可以在两个窗口打开。提交清单前检查版本，避免旧窗口覆盖已采用的建议。
        from pathlib import Path
        from PySide6.QtCore import QLockFile, QSaveFile, QIODevice
        path = Path(self.json_path)
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        lock = QLockFile(self.json_path + ".lock")
        if not lock.tryLock(2000):
            raise OSError("项目正在另一个窗口保存，请稍后重试")
        try:
            disk = path.read_bytes() if path.is_file() else None
            if disk != self._saved_bytes and disk != payload:
                if self._saved_bytes is not None and json.loads(self._saved_bytes) == data:
                    return
                raise ValueError("项目已在另一个窗口发生变化，请重新打开后再保存")
            if disk != payload:
                f = QSaveFile(self.json_path)
                if not f.open(QIODevice.WriteOnly) or f.write(payload) != len(payload) or not f.commit():
                    raise OSError(f.errorString())
            self._saved_bytes = payload
        finally:
            lock.unlock()

    @classmethod
    def load(cls, folder):
        p = cls(folder)
        from pathlib import Path
        p._saved_bytes = Path(p.json_path).read_bytes()
        data = json.loads(p._saved_bytes)
        p.assistant_data = data.get("assistant_data", {})
        p.name = data.get("name", p.name)
        p.pipeline = Pipeline(**{k: v for k, v in data.get("pipeline", {}).items()
                                 if k in Pipeline.__dataclass_fields__})
        for d in data.get("subjects", []):
            recs = [Recording(**{k: v for k, v in r.items() if k in Recording.__dataclass_fields__})
                    for r in d.get("recordings", [])]
            if not recs and d.get("source"):          # 旧版项目：一个被试一个文件
                recs = [Recording(id=d["name"], source=d["source"], bads=d.get("bads", []),
                                  ica_exclude=d.get("ica_exclude", []), ica_manual=d.get("ica_manual", False))]
            s = Subject(**{k: v for k, v in d.items() if k in Subject.__dataclass_fields__ and k != "recordings"})
            s.recordings = recs
            if s.epochs_file:
                s.status = STATUS_DONE
            p.subjects.append(s)
        return p

    # ------------------------------------------------------------ 被试与记录
    def unique_name(self, base):
        base = _safe(base) or "sub"
        names = {s.name for s in self.subjects}
        if base not in names:
            return base
        i = 2
        while f"{base}_{i}" in names:
            i += 1
        return f"{base}_{i}"

    def unique_rec_id(self, base):
        base = _safe(base) or "rec"
        ids = {r.id for _, r in self.recordings()}
        if base not in ids:
            return base
        i = 2
        while f"{base}_{i}" in ids:
            i += 1
        return f"{base}_{i}"

    def get(self, name):
        for s in self.subjects:
            if s.name == name:
                return s
        raise KeyError(name)

    def find(self, name):
        return next((s for s in self.subjects if s.name == name), None)

    def recordings(self):
        return [(s, r) for s in self.subjects for r in s.recordings]

    def get_rec(self, rec_id):
        for s, r in self.recordings():
            if r.id == rec_id:
                return s, r
        raise KeyError(rec_id)

    def remove(self, name):
        self.subjects = [s for s in self.subjects if s.name != name]
        self._cache.pop(name, None)

    def remove_rec(self, rec_id):
        for s in self.subjects:
            s.recordings = [r for r in s.recordings if r.id != rec_id]
        self.subjects = [s for s in self.subjects if s.recordings or s.epochs_file]

    def done_subjects(self):
        return [s for s in self.subjects if s.epochs_file]

    # ------------------------------------------------------------ 事件
    def events_path(self, rec):
        return self.path(rec.events_file) if rec.events_file else os.path.join(self.folder, "events", f"{rec.id}.csv")

    def events(self, rec, log=print):
        """读取一条记录的事件表。第一次读取时，从数据自带的标记里取出来存好。"""
        path = self.events_path(rec)
        if os.path.exists(path):
            return ev.load(path)
        try:
            raw, _ = reading.read_raw_any(rec.source, log=log)
            df = ev.from_raw(raw)
        except Exception as e:  # noqa: BLE001
            log(f"{rec.id}：读取数据自带的事件失败：{e}")
            return ev.empty()
        ev.save(df, path)
        if len(df):
            log(f"{rec.id}：数据自带 {len(df)} 个事件")
        return df

    def save_events(self, rec, df, expected=None):
        """Commit table and epoch invalidation together, keeping the previous CSV until commit."""
        from copy import copy, deepcopy
        from pathlib import Path
        from uuid import uuid4

        subject, current = self.get_rec(rec.id)
        if current is not rec:
            raise ValueError("这条记录已经变化，请重新打开事件表。")
        old = Path(self.events_path(rec))
        table = ev.tidy(df)
        if old.is_file():
            before = ev.load(old)
            if expected is not None and not before.equals(expected):
                raise ValueError("事件表已在另一处修改。请重新打开当前记录的波形，再核对标记。")
            if table.equals(before):
                return
        elif expected is not None:
            raise ValueError("原事件表已移动，请重新打开记录。")
        staged = copy(self)
        staged.subjects = deepcopy(self.subjects)
        target, updated = staged.get_rec(rec.id)
        rel = os.path.join("events", "versions", uuid4().hex + ".csv")
        path = Path(self.path(rel))
        updated.events_file = rel
        updated.record_epochs_file = ""
        target.status, target.epochs_file, target.n_trials = STATUS_RAW, "", {}
        try:
            ev.save(table, path)
            staged.save()
        except Exception:
            path.unlink(missing_ok=True)
            raise
        self._saved_bytes = staged._saved_bytes
        rec.events_file = rel
        rec.record_epochs_file = ""
        subject.status, subject.epochs_file, subject.n_trials = target.status, "", {}
        self._cache.pop(subject.name, None)

    # ------------------------------------------------------------ 分段数据
    def epochs(self, name):
        """读取（并缓存）一个被试的分段数据。"""
        if name not in self._cache:
            s = self.get(name)
            self._cache[name] = read_epochs(self.path(s.epochs_file))
        return self._cache[name]

    def store_epochs(self, subj, epochs, relative_path=None):
        os.makedirs(self.epochs_dir, exist_ok=True)
        rel = relative_path or os.path.join("epochs", f"{subj.name}-epo.fif")
        os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
        save_epochs(epochs, os.path.join(self.folder, rel))
        subj.epochs_file = rel
        subj.status = STATUS_DONE
        subj.n_trials = {k: int(len(epochs[k])) for k in epochs.event_id}
        self._cache[subj.name] = epochs

    def epoch_header(self, name):
        if name in self._cache:
            return self._cache[name]
        path = self.path(self.get(name).epochs_file)
        stat = os.stat(path)
        return _read_epoch_header(path, stat.st_mtime_ns, stat.st_size)

    def conditions(self):
        """所有已分段被试共有的条件。"""
        counts = self.condition_counts()
        if not counts:
            return []
        exact = [{name for name in self.epoch_header(subject).event_id if name in counts[subject]}
                 for subject in counts]
        common = set.intersection(*exact)
        return [name for name in self.epoch_header(next(iter(counts))).event_id if name in common]

    def condition_counts(self, scope=None):
        """按被试列出实际保留的试次数，包括 MNE 的层级事件选择器。"""
        subjects = [self.get(scope)] if scope and scope != "全组" else self.done_subjects()
        return {s.name: retained_condition_counts(self.epoch_header(s.name)) for s in subjects}

    def condition_options(self, scope=None):
        """可选的条件：所有被试出现过的事件名，以及“文本/刺激出现”拆开后的“文本”“刺激出现”。

        返回 [(条件, 有这个条件的被试数, 被试总数)]，按覆盖的被试数从多到少排。
        scope 为某个被试名时只看这个被试。
        """
        by_subject = self.condition_counts(scope)
        coverage = Counter(name for counts in by_subject.values() for name in counts)
        return [(name, n, len(by_subject)) for name, n in coverage.most_common()]

    def label_columns(self, scope=None):
        """可用于解码 / RSA 的标签：条件本身，加上分段数据 metadata 里的列。"""
        cols = ["条件"]
        done = self.done_subjects()
        if done:
            md = self.epoch_header(scope if scope and scope != "全组" else done[0].name).metadata
            if md is not None:
                cols += [c for c in md.columns if c != "条件" and md[c].nunique() >= 2]
        return cols

    def summary(self):
        done = self.done_subjects()
        recs = self.recordings()
        info = dict(n=len(self.subjects), done=len(done), sfreq=None, n_ch=None, conds=[],
                    n_rec=len(recs), rec_done=sum(r.status == REC_DONE for _, r in recs))
        if done:
            ep = self.epoch_header(done[0].name)
            info.update(sfreq=ep.info["sfreq"], n_ch=len(mne.pick_types(ep.info, eeg=True)),
                        conds=self.conditions(), tmin=ep.tmin, tmax=ep.tmax)
        return info


def retained_condition_counts(epochs):
    """Count events still in the epochs, using the same tag matching as epochs[name]."""
    by_code = Counter(epochs.events[:, 2].tolist())
    if not any("/" in key for key in epochs.event_id):
        return {name: by_code[code] for name, code in epochs.event_id.items() if code in by_code}

    names_by_tag = {}
    selectors = {}
    for name, code in epochs.event_id.items():
        tags = name.split("/")
        selectors.update(dict.fromkeys((name, *tags)))
        if code in by_code:
            for tag in tags:
                names_by_tag.setdefault(tag, set()).add(name)
    counts = {}
    for selector in selectors:
        matches = set.intersection(*(names_by_tag.get(tag, set()) for tag in selector.split("/")))
        if matches:
            codes = {epochs.event_id[name] for name in matches}
            counts[selector] = sum(by_code[code] for code in codes)
    return counts


def save_epochs(epochs, path):
    """保存分段数据。MNE 1.12 读不回非 ASCII 的事件名，所以事件名先转成 %XX 编码再存。"""
    from urllib.parse import quote
    orig = dict(epochs.event_id)
    epochs.event_id = {quote(k, safe="/ ()[]-_.,+=@!~"): v for k, v in orig.items()}
    try:
        epochs.save(path, overwrite=True, verbose=False)
    finally:
        epochs.event_id = orig


def read_epochs(path, *, preload=True):
    from urllib.parse import unquote
    ep = mne.read_epochs(path, preload=preload, verbose=False)
    if any("%" in k for k in ep.event_id):
        ep.event_id = {unquote(k): v for k, v in ep.event_id.items()}
    return ep


@dataclass(frozen=True)
class _EpochHeader:
    events: np.ndarray
    event_id: dict
    metadata: object
    info: mne.Info
    tmin: float
    tmax: float


@lru_cache(maxsize=24)
def _read_epoch_header(path, modified_ns, size):
    """Keep menu metadata across visits without retaining the FIF reader or waveform."""
    ep = read_epochs(path, preload=False)
    return _EpochHeader(ep.events, ep.event_id, ep.metadata, ep.info, ep.tmin, ep.tmax)


def _safe(text):
    return re.sub(r"[\\/:*?\"<>|\s]+", "_", str(text)).strip("_")


# ====================================================================== 导入
def add_raw_files(project, paths, subject=None, condition=""):
    """每个文件一条记录。subject 为空时，每个文件单独成为一个被试（名字取文件名）。"""
    added = []
    for p in paths:
        stem = file_stem(p)
        name = subject or stem
        s = project.find(name)
        if s is None:
            s = Subject(name=project.unique_name(name))
            project.subjects.append(s)
        rid = project.unique_rec_id(f"{s.name}_{condition}" if condition else (s.name if not s.recordings else stem))
        r = Recording(id=rid, source=os.path.normpath(p), condition=condition)
        s.recordings.append(r)
        s.status, s.epochs_file = STATUS_RAW, ""
        added.append(r)
    return added


def add_sample_record(project, source, locations):
    record = add_raw_files(project, [str(source)])[0]
    subject, _ = project.get_rec(record.id)
    subject.locs = str(locations)
    subject.rename_from_locs = True
    subject.note = record.note = "EEGLAB 连续脑电示例"
    return record


SKIP_DIR_NAMES = {"eeg", "脑电", "data", "数据", "raw", "原始数据"}


def scan_folder(root):
    """扫描文件夹里的脑电文件，按目录结构猜被试和条件。

    root/被试/条件/…/文件  →  被试、条件；root/被试/文件 → 只有被试。
    同名但多一段扩展名的文件（如 X.md.edf 与 X.edf）通常是附属数据，默认不勾选。
    返回 [dict(path, subject, condition, use)]。
    """
    exts = reading.RAW_EXTS
    found = []
    for d, _, files in os.walk(root):
        for f in files:
            low = f.lower()
            if any(low.endswith(e) for e in exts) and not low.endswith((".fdt", ".vmrk", ".eeg")):
                found.append(os.path.join(d, f))
    found.sort()
    by_dir = {}
    for p in found:
        by_dir.setdefault(os.path.dirname(p), []).append(os.path.basename(p))
    rows = []
    for p in found:
        rel = os.path.relpath(p, root).split(os.sep)
        parts = rel[:-1]
        name = os.path.basename(p)
        subject = parts[0] if parts else file_stem(name)
        cond_parts = [x for x in parts[1:] if x.lower() not in SKIP_DIR_NAMES]
        ext = os.path.splitext(name)[1].lower()
        sidecar = any(o != name and o.lower().endswith(ext) and name.startswith(os.path.splitext(o)[0] + ".")
                      for o in by_dir[os.path.dirname(p)])
        rows.append(dict(path=p, subject=subject, condition="/".join(cond_parts), use=not sidecar))
    return rows


def file_stem(name):
    name = os.path.basename(name)
    if name.lower().endswith(".gz"):
        name = name[:-3]
    return os.path.splitext(name)[0]


def add_scanned(project, rows):
    added = []
    for r in rows:
        if r["use"]:
            added += add_raw_files(project, [r["path"]], subject=r["subject"] or None, condition=r["condition"])
    return added


def add_epochs_files(project, paths, log=print):
    added = []
    for p in paths:
        ep = read_epochs(p)
        stem = re.sub(r"[-_]epo$", "", os.path.basename(p).split(".")[0])
        s = Subject(name=project.unique_name(stem), note=f"导入：{p}")
        project.subjects.append(s)
        project.store_epochs(s, ep)
        added.append(s)
        log(f"导入分段数据 {s.name}：{len(ep)} 个试次")
    return added


def _make_info(n_ch, sfreq, ch_names):
    names = list(ch_names) if ch_names else []
    if names and len(names) != n_ch:
        raise ValueError(f"填写了 {len(names)} 个通道名，但数据有 {n_ch} 个通道")
    if not names:
        names = [f"EEG{i + 1:03d}" for i in range(n_ch)]
    info = mne.create_info(names, sfreq, "eeg")
    try:
        std = mne.channels.make_standard_montage("standard_1005")
        low = {c.lower() for c in std.ch_names}
        if sum(n.lower() in low for n in names) >= 0.6 * n_ch:
            info.set_montage(std, on_missing="ignore", match_case=False)
    except Exception:  # noqa: BLE001
        pass
    return info


def _epochs_array(data_uv, info, labels, tmin, label_names=None, metadata=None):
    """data_uv: [试次, 通道, 时间]（µV）；labels: 每个试次的条件名。"""
    conds = list(dict.fromkeys(labels))
    event_id = {c: i + 1 for i, c in enumerate(conds)}
    n = data_uv.shape[0]
    events = np.c_[np.arange(n) * (data_uv.shape[2] + 10), np.zeros(n, int), [event_id[x] for x in labels]]
    return mne.EpochsArray(data_uv * 1e-6, info, events=events, event_id=event_id, tmin=tmin,
                           metadata=metadata, baseline=None, verbose=False)


def import_arrays_by_condition(project, conditions, dim_order, sfreq, tmin, ch_names=None, log=print):
    """手册第 3 章格式：每个条件一组文件（每个被试一个），被试按列表顺序对应。

    conditions: [(条件名, [文件...], 变量名)]
    """
    from .arrays import load_condition
    n_sub = {len(f) for _, f, _ in conditions}
    if len(n_sub) != 1:
        raise ValueError("各条件的文件数量不同，被试无法一一对应")
    added = []
    for i in range(n_sub.pop()):
        parts, labels, meta = [], [], None
        for name, files, key in conditions:
            d, m = load_condition(files[i], key, dim_order)
            meta = meta or m
            parts.append(d)
            labels += [name] * d.shape[0]
        data = np.concatenate(parts)
        sf, t0 = (meta["sfreq"], meta["tmin"]) if meta else (sfreq, tmin)
        info = _make_info(data.shape[1], sf, (meta or {}).get("ch_names") or ch_names)
        ep = _epochs_array(data, info, labels, t0)
        stem = os.path.basename(conditions[0][1][i]).split(".")[0]
        stem = re.sub(r"_(first|rep|" + "|".join(re.escape(c[0]) for c in conditions) + r")$", "", stem,
                      flags=re.I)
        s = Subject(name=project.unique_name(stem), note="导入数组（条件分文件）")
        project.subjects.append(s)
        project.store_epochs(s, ep)
        added.append(s)
        log(f"导入 {s.name}：{len(ep)} 个试次")
    return added


def import_arrays_with_labels(project, files, key, dim_order, label_sets, sfreq, tmin, crop=None,
                              ch_names=None, log=print):
    """手册第 4 章格式：每个被试一个数据文件，配一个或多个标签文件。

    label_sets: [(标签名, [每个被试的标签文件], 列号从 0 起)]；第一组标签同时作为“条件”。
    """
    import pandas as pd

    from .arrays import load_condition, load_labels
    if not label_sets:
        raise ValueError("请至少添加一组标签文件")
    for lname, lfiles, _ in label_sets:
        if len(lfiles) != len(files):
            raise ValueError(f"标签“{lname}”有 {len(lfiles)} 个文件，数据有 {len(files)} 个，数量要一致")
    added = []
    for i, f in enumerate(files):
        d, m = load_condition(f, key, dim_order)
        sf, t0 = (m["sfreq"], m["tmin"]) if m else (sfreq, tmin)
        cols = {}
        for lname, lfiles, col in label_sets:
            lab = load_labels(lfiles[i], col)
            if len(lab) != d.shape[0]:
                raise ValueError(f"{os.path.basename(f)}：数据 {d.shape[0]} 个试次，"
                                 f"标签“{lname}”有 {len(lab)} 个")
            cols[lname] = [_fmt_label(v) for v in lab]
        if crop:
            times = t0 + np.arange(d.shape[2]) / sf
            idx = np.where((times >= crop[0] - 1e-9) & (times <= crop[1] + 1e-9))[0]
            d = d[:, :, idx]
            t0 = times[idx[0]]
        info = _make_info(d.shape[1], sf, (m or {}).get("ch_names") or ch_names)
        first = label_sets[0][0]
        ep = _epochs_array(d, info, cols[first], t0, metadata=pd.DataFrame(cols))
        stem = os.path.basename(f).split(".")[0]
        s = Subject(name=project.unique_name(stem), note="导入数组（带标签）")
        project.subjects.append(s)
        project.store_epochs(s, ep)
        added.append(s)
        log(f"导入 {s.name}：{len(ep)} 个试次，标签 {', '.join(cols)}")
    return added


def _fmt_label(v):
    try:
        f = float(v)
        return str(int(f)) if f.is_integer() else f"{f:g}"
    except (TypeError, ValueError):
        return str(v)

# ====================================================================== 预处理（连续数据，不需要事件）
_STD = None
FRONTAL = ("Fp1", "Fp2", "Fpz", "AF7", "AF8", "AF3", "AF4")


def _std_names():
    global _STD
    if _STD is None:
        _STD = {c.lower() for c in mne.channels.make_standard_montage("standard_1005").ch_names}
    return _STD


def _auto_types(raw):
    changed = {}
    for ch, t in zip(raw.ch_names, raw.get_channel_types()):
        up = ch.upper()
        for key, typ in (("EOG", "eog"), ("ECG", "ecg"), ("EKG", "ecg"), ("EMG", "emg")):
            if key in up and t != typ:
                changed[ch] = typ
    if changed:
        raw.set_channel_types(changed, on_unit_change="ignore")
    return changed


def suggest_non_eeg(raw):
    """找出不像脑电的通道（时间戳、计数器、电量、接触质量、标记等）。返回 {通道: 原因}。

    规则是通用的：大多数通道是标准电极名时，名字对不上的算非脑电；另外数值恒定或只有几个固定值的也算。
    """
    eeg = [c for c, t in zip(raw.ch_names, raw.get_channel_types()) if t == "eeg"]
    if not eeg:
        return {}
    std = _std_names()
    hits = [c for c in eeg if c.lower() in std]
    # 有一批通道是标准电极名时（8 个以上，或过半），名字对不上的就不是脑电
    by_name = len(hits) >= 8 or (len(hits) >= 4 and len(hits) >= 0.5 * len(eeg))
    seg = None
    if raw.preload:
        stop = min(raw.n_times, int(60 * raw.info["sfreq"]))
        seg = raw.get_data(picks=eeg, stop=stop)
    out = {}
    for i, c in enumerate(eeg):
        if by_name and c.lower() not in std:
            out[c] = "不是标准电极名"
        elif seg is not None:
            x = seg[i]
            if np.ptp(x) == 0:
                out[c] = "数值不变"
            elif np.unique(np.round(x[:5000] * 1e6, 3)).size <= 5:
                out[c] = "只有几个固定数值"
    return out


def open_raw(subj, rec, pipe, log=print, hint_out=None):
    """读取一条记录，并完成通道设置（去掉非脑电通道、电极位置、坏导标记）。返回 (raw, 去掉的通道)。

    hint_out 传入字典时，会填入自动识别的非脑电通道 {通道: 原因}。
    """
    raw, _ = reading.read_raw_any(rec.source, log=log)
    if subj.locs:
        single.apply_channel_setup(raw, "file", subj.locs, subj.rename_from_locs, None, log=log)
    ch = _auto_types(raw)
    if ch:
        log(f"按通道名设置类型：{ch}")
    hint = suggest_non_eeg(raw)
    if hint_out is not None:
        hint_out.update(hint)
    non = rec.non_eeg if rec.non_eeg is not None else list(hint)
    non = [c for c in non if c in raw.ch_names]
    if non:
        raw.drop_channels(non)
        log(f"去掉 {len(non)} 个非脑电通道，剩 {len(raw.ch_names)} 个")
    if not subj.locs:
        if pipe.montage == "自动识别":
            _auto_montage(raw, log)
        elif pipe.montage != "不设置":
            raw.set_montage(mne.channels.make_standard_montage(pipe.montage), on_missing="warn",
                            match_case=False)
    raw.info["bads"] = [b for b in rec.bads if b in raw.ch_names]
    for start, stop, source in rec.bad_segments:
        raw.annotations.append(raw.first_time + start, stop - start, "BAD_qc_" + source)
    return raw, non


def _auto_montage(raw, log):
    std = mne.channels.make_standard_montage("standard_1005")
    eeg = [c for c, t in zip(raw.ch_names, raw.get_channel_types()) if t == "eeg"]
    hit = sum(c.lower() in _std_names() for c in eeg)
    if eeg and hit >= 0.6 * len(eeg):
        raw.set_montage(std, on_missing="ignore", match_case=False)
        log(f"自动匹配标准 10-05 电极位置：{hit}/{len(eeg)} 个通道")
        return True
    log("通道名不是标准 10-20 名称，未设置电极位置（地形图、插值需要电极位置）")
    return False


def filter_raw(raw, pipe, log=print, interpolate=True, stop_before=None, only_step=None):
    if sorted(pipe.order) != sorted(STEPS):
        raise ValueError("步骤必须各出现一次。")
    # 已标记缺失值在连续数组中使用有限占位，避免重采样把 NaN 扩散到整条记录。
    if not np.isfinite(raw._data).all():
        good = raw.get_data(reject_by_annotation="omit")
        if not np.isfinite(good).all():
            raise ValueError("有效区间含缺失值，请先自动检测并确认相应坏段。")
        raw._data[~np.isfinite(raw._data)] = 0
    if only_step is not None and only_step not in STEPS:
        raise ValueError(f"未知处理步骤：{only_step}")
    for step in ((only_step,) if only_step else pipe.order):
        if step == stop_before:
            break
        log(f"执行步骤：{step}")
        if step == "陷波" and pipe.notch:
            single.apply_filters(raw, notch=pipe.notch, harmonics=pipe.harmonics, log=log)
        elif step == "高低通":
            if not pipe.l_freq:
                picks = mne.pick_types(raw.info, eeg=True, eog=True, exclude=[])
                usable = raw.get_data(picks=picks, reject_by_annotation="omit")
                if not usable.shape[1]:
                    raise ValueError("没有剩余可用样本")
                raw._data[picks] -= np.median(usable, axis=1, keepdims=True)
            single.apply_filters(raw, l_freq=pipe.l_freq or None, h_freq=pipe.h_freq or None, log=log)
        elif step == "重采样" and pipe.resample:
            flagged = [(o, d) for o, d, name in zip(raw.annotations.onset, raw.annotations.duration,
                                                       raw.annotations.description)
                       if name.lower().startswith(("bad", "edge"))]
            if flagged and pipe.resample != raw.info["sfreq"]:
                # 与桌面参考流程一致，使用局部多相重采样并保留边缘保护区。
                start = raw.first_time
                end = start + raw.n_times / raw.info["sfreq"]
                guard = max(1., 12. / min(pipe.resample, raw.info["sfreq"]))
                for onset, duration in flagged:
                    left = max(start, onset - guard)
                    right = min(end, onset + duration + guard)
                    raw.annotations.append(left, right - left, "BAD_resample_guard")
                raw.resample(pipe.resample, method="polyphase")
                log(f"重采样至 {pipe.resample:g} Hz，坏段两侧保护 {guard:g} 秒")
            else:
                single.apply_filters(raw, resample=pipe.resample, log=log)
        elif step == "坏道插值" and interpolate and pipe.interpolate and raw.info["bads"]:
            if raw.get_montage() is None:
                log("没有电极位置，坏导只标记、不插值")
            else:
                single.interpolate_bads(raw, log=log)
        elif step == "重参考":
            if pipe.reref == "平均参考":
                raw.set_eeg_reference("average", projection=False, verbose=False)
            elif pipe.reref == "指定通道" and pipe.reref_channels.strip():
                raw.set_eeg_reference(single.channel_names(pipe.reref_channels), projection=False, verbose=False)
    return raw


def suggest_bads(raw, win_sec=2.0):
    """根据信号本身建议坏导，返回 {通道: 原因}。

    把整段数据切成 2 秒的小窗，在每个小窗里和其他电极比较；长时间“几乎没有信号”或“噪声明显偏大”的算坏导，
    和所有电极都不相关的也算。只在某一段坏的电极也能找出来。
    """
    picks = mne.pick_types(raw.info, eeg=True, exclude=[])
    if len(picks) < 4:
        return {}
    names = np.array([raw.ch_names[i] for i in picks])
    step = max(1, int(raw.info["sfreq"] // 100))
    x = raw.get_data(picks=picks, reject_by_annotation="omit")[:, ::step]
    win = max(int(win_sec * raw.info["sfreq"] / step), 10)
    nw = x.shape[1] // win
    if nw < 3:
        return {}
    sd = x[:, :nw * win].reshape(len(picks), nw, win).std(-1)
    ls = np.log(sd + 1e-12)
    med = np.median(ls, axis=0)
    mad = np.median(np.abs(ls - med), axis=0) * 1.4826 + 1e-6
    z = (ls - med) / mad
    flat = (sd < 0.5e-6).mean(1)
    noisy = (z > 3).mean(1)
    ratio = np.exp(np.median(ls - med, axis=1))
    out = {}
    for i, n in enumerate(names):
        if flat[i] > 0.3:
            out[n] = f"{flat[i]:.0%} 的时间几乎没有信号"
        elif noisy[i] > 0.4 or (noisy[i] > 0.2 and ratio[i] > 3):
            out[n] = f"{noisy[i]:.0%} 的时间噪声明显偏大（约为其他电极的 {ratio[i]:.1f} 倍）"
    ok = flat <= 0.3
    if ok.sum() >= 4:
        c = np.corrcoef(x[ok])
        np.fill_diagonal(c, 0)
        best = np.nanmax(np.abs(c), axis=1)
        for n, b in zip(names[ok], best):
            if b < 0.4 and n not in out:
                out[n] = f"和其他电极都不相关（最大相关 {b:.2f}）"
    return {str(k): v for k, v in out.items()}


def drop_summary(epochs, top=5):
    """哪些通道导致分段被剔除最多：[(通道, 次数)]。"""
    from collections import Counter
    c = Counter(ch for log_ in epochs.drop_log for ch in log_ if ch not in ("IGNORED", "NO_DATA"))
    return c.most_common(top)


def ica_identity(ica):
    import hashlib
    import numpy as np
    digest = hashlib.sha256(json.dumps(ica.ch_names, ensure_ascii=False).encode())
    digest.update(np.round(ica.get_components(), 9).astype("<f8").tobytes())
    return digest.hexdigest()


def ica_n(pipe):
    t = (pipe.ica_n or "").strip()
    if not t:
        return None
    return float(t) if "." in t else int(t)


def fit_ica(raw, pipe, log=print):
    return single.fit_ica(raw, ica_n(pipe), pipe.ica_method, 1.0, 97, log=log)


def auto_exclude(ica, raw, pipe=None, log=print):
    """建议去除的眼电成分。有眼电通道时用眼电通道；没有时用前额电极（Fp1/Fp2 等）代替。"""
    eog = [ch for ch, t in zip(raw.ch_names, raw.get_channel_types()) if t == "eog"]
    try:
        if eog:
            idx, _ = ica.find_bads_eog(raw, ch_name=eog, verbose=False)
            log(f"根据 {', '.join(eog)} 建议去除成分：{idx or '无'}")
            return [int(i) for i in idx]
        if pipe is not None and not pipe.ica_auto_eog:
            return []
        front = [c for c in FRONTAL if c in raw.ch_names and c not in raw.info["bads"]]
        if not front:
            log("没有眼电通道，也没有前额电极，未自动识别眼电成分，请在成分地形图里人工判断")
            return []
        idx, _ = ica.find_bads_eog(raw, ch_name=front, threshold=3.0, verbose=False)
        idx = [int(i) for i in idx][:3]
        log(f"没有眼电通道，用 {', '.join(front)} 代替，建议去除成分：{idx or '无'}")
        return idx
    except Exception as e:  # noqa: BLE001
        log(f"未自动识别眼电成分：{e}")
        return []


def has_continuous_result(project, rec):
    snapshot = rec.step_history and rec.step_history[-1]["output"] == rec.clean_file
    return bool((rec.status == REC_DONE or snapshot) and rec.clean_file and os.path.isfile(project.path(rec.clean_file)))


def _remove_ica(raw, pipe, rec, ica, log):
    if ica is None:
        ica, _ = fit_ica(raw, pipe, log=log)
    if rec.ica_manual and rec.reviewed_ica and ica_identity(ica) != rec.reviewed_ica:
        raise ValueError("ICA 分解已改变，请重新查看成分图并确认去除成分。")
    exclude = rec.ica_exclude if rec.ica_manual else auto_exclude(ica, raw, pipe, log=log)
    removed = [int(x) for x in exclude]
    if any(not 0 <= i < ica.n_components_ for i in removed):
        raise ValueError(f"去除清单含本次拟合以外的成分，编号应在 0 到 {ica.n_components_ - 1} 之间。")
    mode = "manual" if rec.ica_manual else "auto" if pipe.ica_auto_eog else "keep"
    ica.exclude = list(removed)
    if removed:
        ica.apply(raw, verbose=False)
        log(f"ICA 去除成分 {removed}")
    return {"mode": mode, "exclude": removed}


def _drop_event_annotations(raw):
    raw.annotations.delete([i for i, tag in enumerate(raw.annotations.description)
                            if not tag.lower().startswith(("bad", "edge"))])


_STEP_FIELDS = {
    "通道": ("montage",), "陷波": ("notch","harmonics"), "高低通": ("l_freq","h_freq"),
    "重采样": ("resample",), "坏道插值": ("interpolate",), "重参考": ("reref","reref_channels"),
    "ICA": ("ica_method","ica_n","ica_auto_eog"),
}

def preprocessing_change_affects(rec, fields):
    """Check a saved result's actual inputs before invalidating its dependent epochs."""
    fields = set(fields) - {"segment_limit_uv"}
    if not fields:
        return False
    history = rec.step_history
    if not history or history[-1].get("output") != rec.clean_file:
        return True
    # A chain starting from another saved FIF may inherit a full pipeline.
    if rec.status == REC_DONE:
        return True
    previous = ""
    used = {"montage", "locs", "rename_from_locs", "non_eeg", "bads", "bad_segments"}
    ica_marks = {"ica_manual", "ica_exclude", "reviewed_ica"}
    known = used | ica_marks | {"order", "ica"} | {key for keys in _STEP_FIELDS.values() for key in keys}
    if fields - known:
        return True
    for entry in history:
        step = entry.get("step")
        if step not in _STEP_FIELDS or entry.get("input") != previous or not entry.get("output"):
            return True
        previous = entry["output"]
        used.update(_STEP_FIELDS[step])
        if step == "ICA":
            used.update(ica_marks)
    return bool(fields & used)


def _step_base(rec, step, source):
    if step not in SINGLE_STEPS or source not in ("raw", "current", "auto"):
        raise ValueError("请选择一个单步处理操作及其输入。")
    if source == "raw" or step == "通道":
        if source == "current" and step == "通道":
            raise ValueError("重新选择通道需要原始记录，请选择「原始记录」作为输入。")
        return "", [], {}
    history = list(rec.step_history)
    if history and rec.clean_file != history[-1]["output"]:
        raise ValueError("单步历史与当前连续文件不一致，请从原始记录开始。")
    for index, entry in enumerate(history):
        if entry["step"] == step:
            # Replacing a step starts a new branch at its input, even when it
            # was the last step. Never filter previously filtered samples twice.
            return entry["input"], history[:index], entry["input_ica"]
    if history or source == "current":
        if not rec.clean_file:
            raise ValueError("没有可接续的连续数据，请选择原始记录作为输入。")
        return rec.clean_file, history, rec.processed_ica
    return "", [], {}


def _read_step_base(project, subj, rec, input_file, history, log):
    if not input_file:
        return open_raw(subj, rec, project.pipeline, log=log)[0]
    path = project.path(input_file)
    if not os.path.isfile(path):
        raise ValueError("所选单步的输入文件已移动，请从原始记录重新开始。")
    raw = mne.io.read_raw_fif(path, preload=True, verbose=False)
    if history:
        # Carry forward interpolated channels as good. Apply channel marks and
        # project annotations entered by the user since producing the base FIF.
        last = history[-1]
        old_bads = set(last["bads"])
        new_bads = set(rec.bads)
        marked = (set(raw.info["bads"]) - (old_bads - new_bads)) | (new_bads - old_bads)
        raw.info["bads"] = [ch for ch in raw.ch_names if ch in marked]
        if last["bad_segments"] != rec.bad_segments:
            raw.annotations.delete([i for i, tag in enumerate(raw.annotations.description) if tag.startswith("BAD_qc_")])
            for start, stop, reason in rec.bad_segments:
                raw.annotations.append(raw.first_time + start, stop - start, "BAD_qc_" + reason)
    return raw


def open_step_input(project, subj, rec, step, *, source="auto", log=print):
    """Load the same signal that running this step will use, for ICA review."""
    input_file, history, _ = _step_base(rec, step, source)
    return _read_step_base(project, subj, rec, input_file, history, log)


def _stage_continuous(project, subj, rec):
    from copy import copy, deepcopy

    owner, current = project.get_rec(rec.id)
    if owner is not subj or current is not rec:
        raise ValueError("记录已切换，请重新选择。")
    staged = copy(project)
    staged.pipeline = deepcopy(project.pipeline)
    staged.subjects = deepcopy(project.subjects)
    return staged


def _save_continuous(project, staged, subj, rec, raw, *, single_step):
    """Keep previous FIFs, including split files, valid until the manifest points to a complete new result."""
    from pathlib import Path
    from tempfile import mkdtemp

    subject, target = staged.get_rec(rec.id)
    parent = Path(project.folder) / "clean" / ("steps" if single_step else "records")
    parent.mkdir(parents=True, exist_ok=True)
    destination = Path(mkdtemp(dir=parent))
    path = destination / "signal-raw.fif"
    target.clean_file = os.path.relpath(path, project.folder)
    if single_step:
        target.step_history[-1]["output"] = target.clean_file
    target.record_epochs_file = ""
    subject.status, subject.epochs_file, subject.n_trials = STATUS_RAW, "", {}
    try:
        raw.save(path, fmt="single", verbose=False)
        if project._saved_bytes != staged._saved_bytes:
            raise ValueError("计算期间项目已修改，请核对后重新运行。")
        staged.save()
    except Exception:
        # This directory was created for this result only. It may contain multiple split FIFs.
        for part in destination.iterdir():
            part.unlink()
        destination.rmdir()
        raise
    project._saved_bytes = staged._saved_bytes
    for key in ("step_history", "clean_file", "status", "processed_ica", "ica_exclude", "record_epochs_file"):
        setattr(rec, key, getattr(target, key))
    subj.status, subj.epochs_file, subj.n_trials = subject.status, "", {}
    project._cache.pop(subj.name, None)


def preprocess_step(project, subj, rec, step, *, source="auto", log=print):
    """Run one operation, save a new continuous FIF and atomically publish its project pointer."""
    from copy import deepcopy

    staged = _stage_continuous(project, subj, rec)
    subject, target = staged.get_rec(rec.id)
    pipe = staged.pipeline
    input_file, history, input_ica = _step_base(target, step, source)
    log(f"{rec.id}：只运行「{step}」，输入为 {input_file or '原始记录'}")
    raw = _read_step_base(staged, subject, target, input_file, history, log)
    params = {name:getattr(pipe, name) for name in _STEP_FIELDS[step]}
    details = input_ica
    if step == "ICA":
        details = _remove_ica(raw, pipe, target, None, log)
        params.update(details)
        target.ica_exclude = details["exclude"]
    elif step == "通道":
        params.update(电极位置=subject.locs, 按位置重命名=subject.rename_from_locs, 排除非脑电通道=target.non_eeg)
    else:
        if step == "陷波" and not 0 < pipe.notch < raw.info["sfreq"] / 2:
            raise ValueError("请选择正的陷波频率，且小于当前采样率的一半。")
        if step == "高低通" and not (pipe.l_freq or pipe.h_freq):
            raise ValueError("请先设置高通或低通截止频率。")
        if step == "重采样" and pipe.resample <= 0:
            raise ValueError("请先填写目标采样率。")
        if step == "重参考" and (pipe.reref == "不改变" or pipe.reref == "指定通道" and not pipe.reref_channels.strip()):
            raise ValueError("请选择平均参考或指定参考通道。")
        if step == "坏道插值":
            if not pipe.interpolate or not raw.info["bads"] or raw.get_montage() is None:
                raise ValueError("请开启插值、标记坏导并设置电极位置。")
        filter_raw(raw, pipe, log=log, only_step=step)
    _drop_event_annotations(raw)
    entry = dict(step=step, input=input_file, input_ica=input_ica, params=params,
                 bads=list(target.bads), bad_segments=deepcopy(target.bad_segments))
    target.step_history = [*history, entry]
    target.status, target.processed_ica = REC_PARTIAL, details
    _save_continuous(project, staged, subj, rec, raw, single_step=True)
    log(f"{rec.id}：已单独完成「{step}」，已保存 {rec.clean_file}")
    return raw


def preprocess_recording(project, subj, rec, raw=None, ica=None, log=print):
    """预处理一条连续数据并保存。raw/ica 可传入界面里已经检查过的对象（raw 必须已滤波）。"""
    staged = _stage_continuous(project, subj, rec)
    subject, target = staged.get_rec(rec.id)
    pipe = staged.pipeline
    owns_raw = raw is None
    try:
        if owns_raw:
            raw, _ = open_raw(subject, target, pipe, log=log)
            filter_raw(raw, pipe, log=log)
        details = _remove_ica(raw, pipe, target, ica, log) if pipe.ica else {"mode":"disabled","exclude":[]}
        _drop_event_annotations(raw)
        target.processed_ica = details
        if pipe.ica:
            target.ica_exclude = details["exclude"]
        target.step_history, target.status = [], REC_DONE
        _save_continuous(project, staged, subj, rec, raw, single_step=False)
    except Exception:
        if owns_raw and raw is not None:
            raw.close()
        raise
    log(f"{rec.id}：预处理完成，{len(raw.ch_names)} 个通道，{raw.times[-1]:.0f} 秒")
    return raw


# ====================================================================== 分段
def _key(rec, name):
    return f"{rec.condition}/{name}" if rec.condition else str(name)


def epoch_subject(project, subj, log=print, relative_path=None, *, raw_record_id=None):
    """把一个被试所有预处理好的记录分段，合并成该被试的分段数据。

    有条件的记录，事件名前加条件，例如“文本/刺激出现”；分析时可以按“文本”或“刺激出现”选取。
    """
    import pandas as pd
    pipe = project.pipeline
    if pipe.epoch_mode == EPOCH_EVENTS and pipe.events_explicit and not pipe.events:
        raise ValueError("尚未勾选分段事件。请到「事件与分段 → 分段」选择事件。")
    if raw_record_id is not None:
        rec = next((r for r in subj.recordings if r.id == raw_record_id), None)
        if rec is None:
            raise ValueError("当前被试中找不到指定的原始记录。")
        raws = [(rec, open_raw(subj, rec, pipe, log=log)[0])]
    else:
        recs = [r for r in subj.recordings if has_continuous_result(project, r)]
        if not recs:
            raise ValueError(f"{subj.name} 还没有可用的连续处理结果。可选择从当前原始记录直接分段。")
        raws = [(r, _read_step_base(project, subj, r, r.clean_file, r.step_history, log)) for r in recs]
    common = [c for c in raws[0][1].ch_names if all(c in x.ch_names for _, x in raws)]
    sf0 = raws[0][1].info["sfreq"]
    bads = sorted(set().union(*[set(x.info["bads"]) for _, x in raws]) & set(common))
    reject = dict(eeg=pipe.reject_uv * 1e-6) if pipe.reject_uv else None
    fixed = pipe.epoch_mode == EPOCH_FIXED

    tables = {r.id: project.events(r, log=log) for r, _ in raws}
    want = set(pipe.events)
    keys = []
    for r, _ in raws:
        if fixed:
            keys.append(r.condition or "片段")
        else:
            keys += [_key(r, n) for n in ev.names(tables[r.id]) if not want or n in want]
    code = {k: i + 1 for i, k in enumerate(dict.fromkeys(keys))}
    if not code:
        raise ValueError(f"{subj.name}：没有可用的事件。到「事件」页添加事件，或把分段方式改成“固定长度”")

    parts = []
    for r, raw in raws:
        raw.pick(common)
        if raw.info["sfreq"] != sf0:
            raw.resample(sf0)
        raw.info["bads"] = list(bads)
        df = tables[r.id]
        bad = df[df["description"].map(ev.is_bad)]
        for row in bad.itertuples():
            raw.annotations.append(raw.first_time + row.onset, row.duration, row.description)
        if fixed:
            k = r.condition or "片段"
            events = mne.make_fixed_length_events(raw, id=code[k], duration=pipe.fixed_len,
                                                  overlap=min(pipe.fixed_overlap, pipe.fixed_len * 0.9))
            md = pd.DataFrame({"记录条件": r.condition or "—", "事件": "片段", "记录": r.id}, index=range(len(events)))
            ep = mne.Epochs(raw, events, {k: code[k]}, tmin=0, tmax=pipe.fixed_len - 1 / sf0, baseline=None,
                            reject=reject, reject_by_annotation=True, preload=True, metadata=md, verbose=False)
        else:
            sel = df[~df["description"].map(ev.is_bad)]
            if want:
                sel = sel[sel["description"].isin(want)]
            if not len(sel):
                log(f"{r.id}：没有选中的事件，跳过")
                continue
            samp = raw.first_samp + np.round(sel["onset"].values * sf0).astype(int)
            inside = (samp >= raw.first_samp) & (samp < raw.first_samp + raw.n_times)
            sel, samp = sel[inside], samp[inside]
            ks = [_key(r, n) for n in sel["description"]]
            events = np.c_[samp, np.zeros(len(samp), int), [code[k] for k in ks]]
            md = pd.DataFrame({"记录条件": r.condition or "—", "事件": sel["description"].values, "记录": r.id})
            for col in sel.columns:
                if col not in ev.COLS and col not in md:
                    md[col] = sel[col].values
            bl = (pipe.bl0, pipe.bl1) if pipe.baseline else None
            ep = mne.Epochs(raw, events, {k: code[k] for k in dict.fromkeys(ks)}, tmin=pipe.tmin, tmax=pipe.tmax,
                            baseline=bl, reject=reject, reject_by_annotation=True, preload=True, metadata=md,
                            event_repeated="drop", on_missing="ignore", verbose=False)
        n0 = sum(1 for d in ep.drop_log if "IGNORED" not in d)
        worst = drop_summary(ep, 3)
        log(f"{r.id}：保留 {len(ep)}/{n0} 段" +
            (f"；剔除最多的通道：{'、'.join(f'{c} {n} 次' for c, n in worst)}" if worst else ""))
        if len(ep):
            parts.append(ep)
    if not parts:
        raise ValueError(f"{subj.name}：所有分段都被剔除了。可以调高振幅剔除阈值，或检查预处理")
    ep = mne.concatenate_epochs(parts, verbose=False) if len(parts) > 1 else parts[0]
    project.store_epochs(subj, ep, relative_path)
    log(f"{subj.name}：分段完成，" + "，".join(f"{k} {v}" for k, v in subj.n_trials.items()))
    return ep


def record_epoch_scope(project, rec):
    """Resolve the epochs belonging to one recording without borrowing its siblings' trials."""
    from copy import copy
    owner, current = project.get_rec(rec.id)
    if current is not rec:
        raise ValueError("记录已经变化，请重新打开记录。")
    if len(owner.recordings) == 1:
        return project, owner, owner.epochs_file or None
    scope = copy(project)
    subject = copy(owner)
    subject.recordings = [rec]
    subject.epochs_file = rec.record_epochs_file
    subject.n_trials = {}
    subject.status = STATUS_DONE if subject.epochs_file else STATUS_RAW
    scope.subjects, scope._cache = [subject], {}
    return scope, subject, subject.epochs_file or None


def epoch_record(project, rec, *, source, log=print):
    """Segment one recording and publish its new file only once the computation succeeds."""
    from copy import copy
    from pathlib import Path
    from uuid import uuid4
    if source not in ("raw", "current"):
        raise ValueError("请选择原始记录或当前处理结果。")
    if source == "current" and not has_continuous_result(project, rec):
        raise ValueError("当前记录没有可用的处理结果。可以直接选择原始记录分段。")
    owner, _ = project.get_rec(rec.id)
    expected = project._saved_bytes
    scope = copy(project)
    subject = copy(owner)
    subject.recordings = [rec]
    scope.subjects, scope._cache = [subject], {}
    rel = f"epochs/records/{uuid4().hex}-epo.fif"
    updated = False
    try:
        epochs = epoch_subject(scope, subject, log=log, relative_path=rel,
                               raw_record_id=rec.id if source == "raw" else None)
        if project._saved_bytes != expected:
            raise ValueError("分段期间项目已修改，请按最新设置再次分段。")
        previous = rec.record_epochs_file, owner.epochs_file, owner.status, owner.n_trials
        rec.record_epochs_file = rel
        updated = True
        if len(owner.recordings) == 1:
            owner.epochs_file, owner.status, owner.n_trials = rel, subject.status, subject.n_trials
        project.save()
    except Exception:
        if updated:
            rec.record_epochs_file, owner.epochs_file, owner.status, owner.n_trials = previous
        output = Path(project.path(rel))
        for part in output.parent.glob(output.stem + "*.fif"):
            part.unlink()
        raise
    if len(owner.recordings) == 1:
        project._cache[owner.name] = epochs
        return project, owner, epochs
    return scope, subject, epochs


def run_pipeline(project, subj, log=print):
    """完整处理一个被试：所有记录预处理，然后分段。"""
    for rec in subj.recordings:
        preprocess_recording(project, subj, rec, log=log)
    return epoch_subject(project, subj, log=log)


# ====================================================================== 合成演示项目
STD32 = ["Fp1", "Fp2", "F7", "F3", "Fz", "F4", "F8", "FC5", "FC1", "FC2", "FC6", "T7", "C3", "Cz",
         "C4", "T8", "CP5", "CP1", "CP2", "CP6", "P7", "P3", "Pz", "P4", "P8", "PO3", "PO4", "O1",
         "Oz", "O2", "TP9", "TP10"]


def make_demo_project(folder, n_subs=10, n_per_cond=96, sfreq=250, seed=0, log=print):
    """生成合成演示项目（模拟信号，不是真实数据）。

    两个条件 First / Repetition：中央顶区 N400 样成分在 Repetition 减弱、枕区 alpha 刺激后下降；
    另有 8 类“朝向”标签（metadata），0.1–0.5 s 内可被解码，用于解码、RSA、IEM。
    """
    import pandas as pd
    rng = np.random.default_rng(seed)
    proj = Project(folder, name="合成演示项目")
    info = mne.create_info(STD32, sfreq, "eeg")
    mont = mne.channels.make_standard_montage("standard_1020")
    info.set_montage(mont)
    pos = np.array([info["chs"][i]["loc"][:3] for i in range(len(STD32))])
    t = np.arange(-0.5, 1.0 + 1e-9, 1 / sfreq)

    def spot(center, width=0.045):
        c = pos[STD32.index(center)]
        return np.exp(-np.sum((pos - c) ** 2, axis=1) / (2 * width ** 2))

    cz, oz, po = spot("Pz", 0.05) + 0.6 * spot("Cz", 0.05), spot("Oz", 0.05), spot("PO4", 0.06)
    for s in range(n_subs):
        w_ori = rng.normal(size=(len(STD32), 2))
        trials, labels, oris = [], [], []
        gain = 1 + 0.25 * rng.normal()
        for cond, n4, alpha_drop in (("First", -6.0, 0.6), ("Repetition", -3.0, 0.25)):
            for k in range(n_per_cond):
                ori = k % 8
                x = rng.normal(0, 5, (len(STD32), t.size))
                x += np.cumsum(rng.normal(0, 0.6, (len(STD32), t.size)), axis=1) * 0.15
                erp = (4 * np.exp(-((t - 0.12) / 0.03) ** 2) * po[:, None]
                       - 3 * np.exp(-((t - 0.17) / 0.03) ** 2) * oz[:, None]
                       + gain * n4 * np.exp(-((t - 0.40) / 0.08) ** 2) * cz[:, None])
                env = 1 - alpha_drop * ((t > 0.15) & (t < 0.8))
                alpha = 6 * env * np.sin(2 * np.pi * 10 * t + rng.uniform(0, 2 * np.pi))
                a = 2 * np.pi * ori / 8
                info_sig = 0.9 * (w_ori @ [np.cos(a), np.sin(a)])[:, None] * np.exp(-((t - 0.3) / 0.12) ** 2)
                trials.append(x + erp + alpha[None] * oz[:, None] + info_sig)
                labels.append(cond)
                oris.append(str(ori * 45))
        order = rng.permutation(len(trials))
        data = np.array(trials)[order]
        md = pd.DataFrame({"朝向": np.array(oris)[order]})
        ep = _epochs_array(data, info, list(np.array(labels)[order]), t[0], metadata=md)
        ep.apply_baseline((-0.2, 0), verbose=False)
        subj = Subject(name=f"sub{s + 1:02d}", note="合成演示数据")
        proj.subjects.append(subj)
        proj.store_epochs(subj, ep)
        log(f"合成演示项目：被试 {s + 1}/{n_subs}")
    proj.pipeline.tmin, proj.pipeline.tmax = -0.5, 1.0
    proj.save()
    with open(os.path.join(folder, "说明.txt"), "w", encoding="utf-8") as f:
        f.write("本项目是软件生成的模拟信号，只用于熟悉操作，不是真实被试数据，不能作为研究结果。\n")
    return proj
