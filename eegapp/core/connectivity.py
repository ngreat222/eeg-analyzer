"""Sensor-space functional connectivity estimated from the project's EEG epochs."""
import mne
import numpy as np
from mne.io.constants import FIFF

from .analysis import Result, _subjects
from .single import channel_tokens


def _aligned_channels(subjects, channels):
    mappings = []
    for subject, epochs in subjects:
        names = [epochs.ch_names[i] for i in mne.pick_types(epochs.info, meg=False, eeg=True)]
        mapping = {name.casefold(): name for name in names}
        if len(mapping) != len(names):
            raise ValueError(f"「{subject}」有仅大小写不同的 EEG 通道名，请先核对通道名称。")
        mappings.append(mapping)
    common = set.intersection(*(set(mapping) for mapping in mappings))
    tokens = channel_tokens(channels)
    if tokens:
        first = list(mappings[0].values())
        names = []
        for token, literal in tokens:
            if not literal and token.isdecimal() and 0 < int(token) <= len(first):
                token = first[int(token) - 1]
            if token.casefold() not in common:
                raise ValueError(f"「{token}」未在每名参与者中同时保留为良好 EEG 通道。")
            name = mappings[0][token.casefold()]
            if name not in names:
                names.append(name)
    else:
        names = [name for key, name in mappings[0].items() if key in common]
    if len(names) < 2:
        raise ValueError("绘制网络至少需要两个良好 EEG 通道。请检查选中的通道、坏导标记或分析范围。")
    return names, [[mapping[name.casefold()] for name in names] for mapping in mappings]


def _head_positions(epochs, names):
    """Use the first participant's head frame, then named template locations as needed."""
    positions = np.full((len(names), 3), np.nan)
    sources = ["无坐标"] * len(names)
    for i, name in enumerate(names):
        ch = epochs.info["chs"][epochs.ch_names.index(name)]
        xyz = ch["loc"][:3]
        if ch["coord_frame"] == FIFF.FIFFV_COORD_HEAD and np.isfinite(xyz).all() and np.any(xyz):
            positions[i] = xyz
            sources[i] = "分段文件"
    if any(source == "无坐标" for source in sources):
        template = mne.create_info(names, epochs.info["sfreq"], ch_types="eeg")
        montage = "colin27_1020" if "colin27_1020" in mne.channels.get_builtin_montages() else "standard_1020"
        template.set_montage(montage, match_case=False, on_missing="ignore")
        for i, ch in enumerate(template["chs"]):
            xyz = ch["loc"][:3]
            if sources[i] == "无坐标" and np.isfinite(xyz).all() and np.any(xyz):
                positions[i] = xyz
                sources[i] = "标准 10–20 模板"
    return positions, sources


def _subject_matrix(subject, epochs, condition, channels):
    """Each usable epoch contributes once to every edge of this person's matrix."""
    if len(epochs.times) < 3:
        raise ValueError(f"「{subject}」的分段不足 3 个采样点，请增加分段时长后再计算相关。")
    # Use MNE's hierarchical event-name matching without copying a full condition's EEG.
    event_names = mne.event.match_event_names(epochs.event_id, condition)
    event_codes = [epochs.event_id[name] for name in event_names]
    indices = np.flatnonzero(np.isin(epochs.events[:, 2], event_codes))
    sums = np.zeros((len(channels), len(channels)))
    invalid_channels = np.zeros(len(channels), dtype=bool)
    used = 0
    for start in range(0, len(indices), 16):
        trials = epochs.get_data(picks=channels, item=indices[start:start + 16], copy=True)
        for trial in trials:
            finite = np.isfinite(trial).all(axis=1)
            flat = np.all(trial == trial[:, :1], axis=1)
            invalid = ~finite | flat
            if invalid.any():
                invalid_channels |= invalid
                continue
            # Rescale first for numerical stability; correlation is invariant to positive scaling.
            scaled = trial / np.max(np.abs(trial), axis=1, keepdims=True)
            scaled -= scaled.mean(axis=1, keepdims=True)
            scaled /= np.linalg.norm(scaled, axis=1, keepdims=True)
            sums += np.abs(scaled @ scaled.T)
            used += 1
    affected = "、".join(name for name, bad in zip(channels, invalid_channels) if bad)
    if not used:
        raise ValueError(f"「{subject}」的「{condition}」没有可计算的试次。"
                         f"请检查或取消选择含恒定值或无效值的通道：{affected or '当前条件无试次'}。")
    matrix = np.clip(sums / used, 0, 1)
    np.fill_diagonal(matrix, 0)
    return matrix, used, len(indices), affected


def functional_connectivity(project, scope, conditions, channels="", max_edges=60, log=print):
    """Average absolute within-epoch Pearson correlations, first within each participant."""
    from .network_figure import network_figure

    conditions = list(dict.fromkeys(conditions))
    if not conditions:
        raise ValueError("请至少选择一个有试次的条件。")
    if isinstance(max_edges, bool) or not isinstance(max_edges, (int, np.integer)) or max_edges < 1:
        raise ValueError("显示连线数必须为正整数。")
    subjects = _subjects(project, scope, conditions, log)
    names, picks = _aligned_channels(subjects, channels)
    positions, sources = _head_positions(subjects[0][1], names)
    group_matrices = []
    used_epochs = np.zeros((len(conditions), len(subjects)), dtype=int)
    total_epochs = np.zeros_like(used_epochs)
    res = Result("功能连接", f"功能连接图谱 · {scope}")
    for ci, condition in enumerate(conditions):
        total = np.zeros((len(names), len(names)))
        for si, ((subject, epochs), subject_picks) in enumerate(zip(subjects, picks)):
            log(f"计算「{subject}」的「{condition}」电极连接")
            matrix, used, count, affected = _subject_matrix(subject, epochs, condition, subject_picks)
            total += matrix
            used_epochs[ci, si], total_epochs[ci, si] = used, count
            if used != count:
                note = f"「{subject}」的「{condition}」跳过 {count-used}/{count} 个试次（{affected} 含恒定值或非有限值）。"
                res.notes.append(note)
                log(note)
        group_matrices.append(total / len(subjects))

    matrices = np.stack(group_matrices)
    node_strength = matrices.sum(axis=2) / (len(names) - 1)
    node_vmax = max(float(node_strength.max()), np.finfo(float).eps)
    rows = []
    upper = np.triu_indices(len(names), 1)
    for ci, condition in enumerate(conditions):
        title = f"{condition} · 功能连接图谱"
        figure = network_figure(names, positions, matrices[ci], node_strength[ci], title,
                                max_edges=max_edges, node_vmax=node_vmax)
        res.figures.append((title, figure))
        for i, j in zip(*upper):
            rows.append((condition, names[i], names[j], float(matrices[ci, i, j])))
        res.metrics.append((f"{condition} · 可用试次", f"{used_epochs[ci].sum()}/{total_epochs[ci].sum()}",
                            f"{len(subjects)} 名参与者，先按被试平均"))
    res.table_title = "各条件的全部电极连接"
    res.table = (["条件", "电极 A", "电极 B", "平均绝对相关 |r|"], rows)
    res.params = {"范围": scope, "条件": "、".join(conditions), "通道": "、".join(names),
                  "连接指标": "试次内时域 Pearson |r|", "显示连线数上限": int(max_edges),
                  "节点指标": "与其他电极的平均连接强度"}
    res.arrays = dict(conditions=np.asarray(conditions), subjects=np.asarray([s for s, _ in subjects]),
                      channel_names=np.asarray(names), connectivity=matrices, node_strength=node_strength,
                      used_epochs=used_epochs, total_epochs=total_epochs,
                      positions_head_m=positions, position_sources=np.asarray(sources),
                      epoch_tmin_s=np.asarray([ep.tmin for _, ep in subjects]),
                      epoch_tmax_s=np.asarray([ep.tmax for _, ep in subjects]),
                      sampling_hz=np.asarray([ep.info["sfreq"] for _, ep in subjects]))
    res.notes.extend([
        "在各试次的完整时间窗内计算电极间 Pearson 相关的绝对值，再平均同一被试的试次。全组结果对每名参与者等权。"
        "计算沿用输入分段的频带和参考设置。",
        "电极间的统计关联可能受共同参考和容积传导影响。该指标没有方向，不区分正负，也不提供因果或显著性结论。",
        "图中显示高于全部电极对均值的最强连线；仅有一对电极且权重大于零时显示该连线。"
        "表格和矩阵保留全部电极对；矩阵对角线设为 0 表示不计自身连接。",
    ])
    geometry = "，".join(f"{label} {sources.count(label)} 个" for label in dict.fromkeys(sources))
    res.notes.append(f"电极位置根据「{subjects[0][0]}」确定：{geometry}。无坐标的电极仍参加连接计算及圆环绘图。")
    if np.isfinite(positions).all(axis=1).sum() >= 2:
        from .brain_surface import brain_for_sensors
        _, _, registration = brain_for_sensors(names, positions * 1000)
        res.params["解剖参照"] = "ICBM152 非线性非对称 2009c 标准脑"
        res.params["模板对齐"] = registration
        res.notes.append("大脑表面提供空间参照。节点位于头皮电极，连线表示该电极对的信号关联。")
    if any(np.ptp(res.arrays[key]) > 1e-6 for key in ("epoch_tmin_s", "epoch_tmax_s", "sampling_hz")):
        res.notes.append("所选被试的分段时间范围或采样率不一致。已使用各自完整分段，具体范围和采样率保存在数值文件中。")
    return res
