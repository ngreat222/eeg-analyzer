"""Run independent single-input analyses on a fixed set of already segmented files."""
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import unquote

import mne
import numpy as np

from . import analysis
from .project import Project, Subject, retained_condition_counts
from .single import format_channels


@dataclass(frozen=True)
class BatchInput:
    subject: str
    record: str
    path: str
    description: str
    preferred: bool = True

    @property
    def label(self):
        return f"{self.subject} · {self.record}" if self.record and self.record != self.subject else self.subject


def batch_inputs(project):
    if project is None:
        return []
    result = []
    for subject in project.subjects:
        separate = []
        for rec in subject.recordings:
            path = rec.record_epochs_file or (subject.epochs_file if len(subject.recordings) == 1 else "")
            if path:
                separate.append(BatchInput(subject.name, rec.id, project.path(path), "单条记录"))
        if subject.epochs_file:
            path = project.path(subject.epochs_file)
            if not any(Path(s.path) == Path(path) for s in separate):
                description = "合并分段" if len(subject.recordings) > 1 else "被试分段"
                result.append(BatchInput(subject.name, "", path, description, not separate))
        result.extend(separate)
    return result


def input_options(inputs):
    """Offer condition selectors and channels shared across inputs; read headers only."""
    conditions = {}
    common_channels = None
    failures = []
    for item in inputs:
        try:
            ep = mne.read_epochs(item.path, preload=False, verbose=False)
            ep.event_id = {unquote(k): v for k, v in ep.event_id.items()}
            for name in retained_condition_counts(ep):
                conditions[name] = conditions.get(name, 0) + 1
            channels = [ep.ch_names[i] for i in mne.pick_types(ep.info, eeg=True)]
            common_channels = channels if common_channels is None else [n for n in common_channels if n in channels]
        except Exception as exc:
            failures.append(f"{item.label}：{exc}")
    return conditions, common_channels or [], failures


@dataclass(frozen=True)
class BatchSettings:
    channels: str = ""
    conditions: tuple = ()
    metric_win: tuple = (0.3, 0.5)
    baseline: tuple = (-0.2, 0.0)
    frequencies: tuple = (4.0, 30.0)
    band: tuple = (8.0, 12.0)
    pool_tfr: bool = False

    def validate(self, methods):
        if not methods or any(m not in ("ERP", "时频") for m in methods):
            raise ValueError("请选择 ERP 或时频分析。")
        if self.metric_win[0] >= self.metric_win[1]:
            raise ValueError("指标时间窗的终点须晚于起点。")
        if "时频" in methods:
            if self.baseline[0] >= self.baseline[1]:
                raise ValueError("基线的终点须晚于起点。")
            if not 0 < self.frequencies[0] < self.frequencies[1]:
                raise ValueError("频率范围须大于零且上限须高于下限。")
            if not self.frequencies[0] <= self.band[0] < self.band[1] <= self.frequencies[1]:
                raise ValueError("指标频段须位于分析频率范围内，且上限须高于下限。")


def analyze_input(item, method, settings, log):
    """Create a read-only project view so sibling records never enter this analysis."""
    scope = Project(str(Path(item.path).parent))
    subject = Subject(name=item.subject, epochs_file=item.path)
    scope.subjects = [subject]
    ep = scope.epochs(subject.name)
    counts = retained_condition_counts(ep)
    pooled = method == "时频" and settings.pool_tfr
    conditions = [] if pooled else list(settings.conditions) or [name for name in ep.event_id if name in counts]
    if not conditions and not (pooled and len(ep)):
        raise ValueError("分段内没有保留试次的条件。")
    missing = [name for name in conditions if name not in counts]
    if missing:
        raise ValueError("缺少已选条件：" + "、".join(missing))
    win = (float(ep.times[0]), float(ep.times[-1]))
    tol = 0.51 / ep.info["sfreq"]
    windows = [("指标时间窗", settings.metric_win)]
    if method == "时频":
        if not pooled:
            windows.append(("基线", settings.baseline))
        if settings.frequencies[1] >= ep.info["sfreq"] / 2:
            raise ValueError(f"分析频率上限须低于此记录采样率的一半（{ep.info['sfreq'] / 2:g} Hz）。")
    for name, limits in windows:
        if limits[0] < win[0] - tol or limits[1] > win[1] + tol:
            raise ValueError(f"{name}超出本分段（{win[0]:.3f} 至 {win[1]:.3f} s）。")
    channels = settings.channels.strip()
    # Text pasted from the file may use names such as "EEG 001" without quotes.
    typed = [s.strip() for s in re.split(r"[,，、;；]", channels)]
    by_name = {name.casefold(): name for name in ep.ch_names}
    if all(s.casefold() in by_name and not s.isdigit() for s in typed):
        channels = format_channels([by_name[s.casefold()] for s in typed])
    options = dict(scope=subject.name, channels=channels, metric_win=settings.metric_win, win=win, log=log)
    # The existing time-frequency comparison is defined only for one or two conditions.
    sets = [[c] for c in conditions] if method == "时频" and len(conditions) > 2 else [conditions]
    for group in sets:
        if method == "ERP":
            result = analysis.erp(scope, conditions=group, test="不做检验", correction="不校正", **options)
        else:
            fmin, fmax = settings.frequencies
            step = min(1.0, fmax - fmin, settings.band[1] - settings.band[0])
            # Land exactly on fmax without overshooting Nyquist.
            step = (fmax - fmin) / np.ceil((fmax - fmin) / step)
            result = analysis.tfr(scope, conditions=group, fmin=fmin, fmax=fmax, fstep=step, cycles_div=3,
                                  baseline=settings.baseline, metric_band=settings.band, do_stats=False,
                                  normalization="自动" if pooled else "相对基线", **options)
            result.params["指标时间窗"] = f"{settings.metric_win[0]}–{settings.metric_win[1]} s"
            if len(sets) > 1:
                result.title += f" · {group[0]}"
        result.params.update({"批量分析单位": item.description, "被试": item.subject, "记录或分段": item.record or item.subject})
        yield result
