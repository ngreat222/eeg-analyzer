"""Time-resolved power density on the clock of a single continuous recording."""
from pathlib import Path

import mne
import numpy as np
from matplotlib.figure import Figure
from scipy.signal import periodogram

from . import project as pj
from .analysis import Result, _picks


def source_signature(project, rid):
    subject, record = project.get_rec(rid)
    clean = pj.has_continuous_result(project, record)
    path = Path(project.path(record.clean_file) if clean else record.source)
    try:
        stat = path.stat()
        stamp = (stat.st_size, stat.st_mtime_ns)
    except OSError:
        stamp = None
    return (str(path), stamp, subject.locs, subject.rename_from_locs, tuple(record.non_eeg or ()),
            tuple(record.bads), tuple(tuple(v) for v in record.bad_segments))


def _open(project, rid, log):
    subject, record = project.get_rec(rid)
    if pj.has_continuous_result(project, record):
        raw = pj._read_step_base(project, subject, record, record.clean_file, record.step_history, log)
        return raw, "当前预处理结果"
    return pj.open_raw(subject, record, project.pipeline, log=log)[0], "原始记录"


def record_channels(project, rid, log):
    raw, _ = _open(project, rid, log)
    try:
        return [raw.ch_names[i] for i in mne.pick_types(raw.info, meg=False, eeg=True)]
    finally:
        raw.close()


def continuous_tfr(project, scope, channels, fmin, fmax, fstep, log=print):
    raw, source = _open(project, scope, log)
    try:
        sfreq = raw.info["sfreq"]
        if not 0 < fmin < fmax < sfreq / 2 or fstep <= 0:
            raise ValueError(f"请设置正的频率步长，频率范围须在 0 到 {sfreq/2:g} Hz 之间。")
        picks = _picks(raw, channels)
        good = {raw.ch_names[i] for i in mne.pick_types(raw.info, meg=False, eeg=True)}
        if not picks or not set(picks) <= good:
            raise ValueError("请选择未标为坏导的 EEG 通道。")
        width = max(8, int(np.ceil(sfreq / fstep)), int(np.ceil(2 * sfreq / fmin)))
        if raw.n_times < width:
            raise ValueError(f"记录太短，当前频率设置至少需要 {width/sfreq:.2f} 秒。可以调高最低频率或增大频率步长。")
        hop = max(1, width // 2)
        starts = np.arange(0, raw.n_times - width + 1, hop)
        if starts[-1] != raw.n_times - width:
            starts = np.append(starts, raw.n_times - width)
        hz = np.fft.rfftfreq(width, 1 / sfreq)
        band = (hz >= fmin) & (hz <= fmax)
        if not np.any(band):
            raise ValueError("范围内没有可用频点，请减小频率步长。")
        # Accumulate linear power before the logarithm. Preserve the record clock
        # when excluding bad windows, and bound the saved display to 4000 bins.
        bin_size = max(1, int(np.ceil(len(starts) / 4000)))
        bins = np.arange(len(starts)) // bin_size
        totals = np.zeros((bins[-1] + 1, int(band.sum())))
        counts = np.zeros(len(totals), dtype=int)
        positions = np.arange(width)
        block = max(1, min(128, 500_000 // (width * len(picks))))
        for offset in range(0, len(starts), block):
            section = starts[offset:offset+block]
            block_data = raw.get_data(picks=picks, start=int(section[0]), stop=int(section[-1])+width,
                                      reject_by_annotation="NaN", verbose=False)
            segments = block_data[:, section[:, None] - section[0] + positions]
            valid = np.isfinite(segments).all(axis=(0, 2))
            if valid.any():
                _, power = periodogram(segments[:, valid], fs=sfreq, window="hann", axis=-1, scaling="density")
                which = bins[offset:offset+len(section)][valid]
                np.add.at(totals, which, power.mean(axis=0)[:, band] * 1e12)
                np.add.at(counts, which, 1)
        if not counts.any():
            raise ValueError("所有计算窗都含坏段或非有限值，请检查坏段标记或选择其他记录。")
        densities = np.divide(totals, counts[:, None], where=counts[:, None] > 0, out=np.full_like(totals, np.nan))
        power_db = 10 * np.log10(np.maximum(densities, np.finfo(float).tiny)).T
        seconds = (starts + (width - 1) / 2) / sfreq
        times = np.bincount(bins, weights=seconds) / np.bincount(bins)
        freqs = hz[band]
        duration = raw.n_times / sfreq
        fig = Figure(figsize=(8, 4), layout="constrained")
        ax = fig.add_subplot()
        # Explicit edges also support a record containing only a single window or frequency.
        xedges = np.r_[0., (times[1:] + times[:-1]) / 2, duration]
        df = sfreq / width
        yedges = np.r_[freqs[0] - df/2, freqs + df/2]
        im = ax.pcolormesh(xedges, yedges, power_db, cmap="viridis", shading="flat")
        fig.colorbar(im, ax=ax, label="dB (µV²/Hz)")
        ax.set(xlabel="记录时间（秒）", ylabel="频率（Hz）", title="整条连续记录的功率谱密度")
        valid_count = int(counts.sum())
        res = Result("时频", f"连续时频 · {scope} · {'、'.join(picks)}")
        res.params = {"记录":scope, "输入":source, "通道":", ".join(picks), "方法":"滑窗短时傅里叶",
                      "窗长":f"{width/sfreq:g} 秒", "步长":f"{hop/sfreq:g} 秒", "实际频率间隔":f"{df:g} Hz"}
        res.figures = [("连续时频图", fig)]
        res.metrics = [("记录时长", f"{duration:.2f} 秒", source), ("有效计算窗", str(valid_count), f"共 {len(starts)} 个"),
                       ("跳过的计算窗", str(len(starts)-valid_count), "含有坏段标记或非有限采样值")]
        res.notes = ["横轴从记录开头计时，颜色为绝对功率谱密度。未按事件对齐，也未做刺激前基线校正。",
                     f"相邻有效窗在取对数前平均，每个显示时间点最多合并 {bin_size} 个计算窗。"]
        res.arrays = dict(freqs=freqs, times=times, power_db_uv2_per_hz=power_db, valid_windows=counts)
        return res
    finally:
        raw.close()
