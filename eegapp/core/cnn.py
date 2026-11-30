"""Prepare EEG trials for independent evaluation of official Braindecode networks."""
import json
from hashlib import blake2b
from dataclasses import dataclass
from pathlib import Path

import mne
import numpy as np
from matplotlib.figure import Figure

from .analysis import GROUP, Result
from .project import read_epochs


@dataclass(frozen=True)
class Input:
    subject: str
    path: str
    record: str = ""
    raw_sources: tuple = ()


def sources(project, scope=GROUP, record=None):
    inputs = []
    for owner in project.subjects if project else []:
        if scope not in (GROUP, owner.name):
            continue
        if owner.epochs_file and not record:
            raw = tuple(r.source for r in owner.recordings if r.source)
            inputs.append(Input(owner.name, project.path(owner.epochs_file), raw_sources=raw))
            continue
        for rec in owner.recordings:
            if record and rec.id != record:
                continue
            rel = rec.record_epochs_file or (owner.epochs_file if len(owner.recordings) == 1 else "")
            if rel:
                inputs.append(Input(owner.name, project.path(rel), rec.id, (rec.source,) if rec.source else ()))
    return inputs


def label_columns(inputs):
    common = None
    for item in inputs:
        ep = mne.read_epochs(item.path, preload=False, verbose=False)
        names = [] if ep.metadata is None else [c for c in ep.metadata if c not in ("条件", "记录")]
        common = names if common is None else [c for c in common if c in names]
    return ["条件", *(common or [])]


def _dataset(inputs, label):
    if not inputs:
        raise ValueError("所选范围没有分段。请先生成分段，或导入已有分段。")
    if len({Path(item.path).resolve() for item in inputs}) != len(inputs):
        raise ValueError("所选范围重复引用了同一分段文件。请先核对被试和记录的对应关系。")
    original = [Path(p).resolve() for item in inputs for p in item.raw_sources]
    if len(set(original)) != len(original):
        raise ValueError("同一原始文件出现在多条选中记录中，可能把相同信号用于训练和测试。请去掉重复记录后重试。")
    arrays, labels, subjects, origins, onsets, durations = [], [], [], [], [], []
    eeg_names = None
    for item in inputs:
        ep = read_epochs(item.path)
        good = [ep.ch_names[i] for i in mne.pick_types(ep.info, eeg=True, exclude="bads")]
        if eeg_names is None:
            eeg_names = good
            times = ep.times
            sfreq = ep.info["sfreq"]
        else:
            if len(times) != len(ep.times) or not np.allclose(times, ep.times, atol=1e-6, rtol=0):
                raise ValueError(f"{item.subject} 的分段时间或采样率不同，请统一分段时间和采样率。")
            shared = [ch for ch in eeg_names if ch in good]
            if shared != eeg_names:
                keep = [eeg_names.index(ch) for ch in shared]
                arrays = [a[:, keep, :] for a in arrays]
                eeg_names = shared
        if not eeg_names:
            raise ValueError("没有共同可用的 EEG 通道，请检查通道名和坏导标记。")
        valid = np.ones(len(ep), dtype=bool)
        if label == "条件":
            names = {v: k for k, v in ep.event_id.items()}
            values = np.array([names[code] for code in ep.events[:, 2]], dtype=str)
        else:
            if ep.metadata is None or label not in ep.metadata:
                raise ValueError(f"{item.subject} 缺少分段标签列「{label}」。")
            column = ep.metadata[label]
            values = column.astype(str).str.strip().to_numpy(dtype=str)
            valid = column.notna().to_numpy() & (values != "")
        if not valid.any():
            raise ValueError(f"{item.subject} 的「{label}」没有有效标签。")
        idx = np.flatnonzero(valid)
        arrays.append(ep.get_data(item=idx, picks=eeg_names, units="uV").astype(np.float32))
        labels.extend(values[idx])
        subjects.extend([item.subject] * len(idx))
        origins.extend([item.path] * len(idx))
        # events retain the recording sample clock when Epochs have been resampled.
        event_rate = getattr(ep, "_raw_sfreq", None) or sfreq
        onsets.extend(ep.events[idx, 0] / event_rate + ep.times[0])
        durations.extend([ep.times[-1] - ep.times[0]] * len(idx))
    x = np.concatenate(arrays)
    if not np.isfinite(x).all():
        raise ValueError("所选分段中有缺失或无穷大的信号值，请复核后再训练。")
    classes, y = np.unique(labels, return_inverse=True)
    if len(classes) < 2:
        raise ValueError("CNN 分类至少需要两个有试次的类别。请选择其他标签或检查事件与分段。")
    if np.bincount(y).min() < 2:
        raise ValueError("每个类别至少要有两个试次，才能分别用于训练和测试。")
    return x, y, classes, np.array(subjects), np.array(origins), np.array(onsets), np.array(durations), eeg_names, sfreq


def split_trials(y, subjects, origins, starts, durations, seed):
    """Leave out subjects, or hold out trials while purging overlapping raw samples."""
    n = len(y)
    all_rows = np.arange(n)
    n_classes = len(np.unique(y))
    if len(np.unique(subjects)) > 1:
        from sklearn.model_selection import GroupShuffleSplit
        for train, test in GroupShuffleSplit(n_splits=96, test_size=.25, random_state=seed).split(all_rows, y, subjects):
            if len(np.unique(y[train])) == len(np.unique(y[test])) == n_classes:
                return train, test, 0
        raise ValueError("无法按被试留出并让训练集和测试集都包含每个类别。请检查各被试的标签分布，或选择单个被试。")
    rng = np.random.default_rng(seed)
    by_class = [all_rows[y == i] for i in range(n_classes)]
    ends = starts + durations
    # Try stratified holdouts, then contiguous class blocks for dense overlapping epochs.
    for attempt in range(64):
        chunks = []
        for indices in by_class:
            size = max(1, int(round(len(indices) / 4)))
            if attempt < 16:
                chosen = rng.choice(indices, size=size, replace=False)
            else:
                ordered = indices[np.lexsort((starts[indices], origins[indices]))]
                offset = rng.integers(len(indices) - size + 1)
                chosen = ordered[offset:offset + size]
            chunks.append(chosen)
        test = np.sort(np.concatenate(chunks))
        remaining = np.ones(n, dtype=bool)
        remaining[test] = False
        for source in np.unique(origins[test]):
            hold = test[origins[test] == source]
            other = all_rows[remaining & (origins == source)]
            order = hold[np.argsort(starts[hold])]
            # Any test interval beginning before this training epoch ends can overlap it.
            pos = np.searchsorted(starts[order], ends[other] + 1e-9, side="right") - 1
            latest_end = np.maximum.accumulate(ends[order])
            overlap = (pos >= 0) & (latest_end[np.maximum(pos, 0)] >= starts[other] - 1e-9)
            remaining[other[overlap]] = False
        train = all_rows[remaining]
        if len(np.unique(y[train])) == n_classes:
            return train, test, n - len(train) - len(test)
    raise ValueError("分段重叠，无法为所有类别保留相互独立的训练和测试试次。请减小分段重叠，或加入独立记录。")


ARCHITECTURES = ("EEGNet", "ShallowFBCSPNet", "Deep4Net")


def independent_signals(x, y, train, test):
    """Older projects may store renamed copies of the same imported epochs."""
    def fingerprint(index):
        return blake2b(np.ascontiguousarray(x[index]).data, digest_size=20).digest()
    held_out = {fingerprint(i) for i in test}
    keep = np.array([fingerprint(i) not in held_out for i in train], dtype=bool)
    if len(np.unique(y[train[keep]])) != len(np.unique(y)):
        raise ValueError("训练与测试中存在逐点相同的分段。去除重复试次后，训练数据不足以覆盖各类别。请检查是否重复导入了同一被试或分段。")
    return train[keep], int((~keep).sum())


def train_cnn(inputs, label="条件", epochs=18, seed=42, log=print, *, architecture="EEGNet"):
    from .cnn_runtime import run_model
    if architecture not in ARCHITECTURES:
        raise ValueError("请从模型列表中选择 Braindecode 网络。")
    if not isinstance(epochs, int) or not 1 <= epochs <= 200:
        raise ValueError("训练轮数范围为 1 到 200。")
    x, y, classes, people, origins, starts, durations, channels, sfreq = _dataset(inputs, label)
    train, test, purged = split_trials(y, people, origins, starts, durations, seed)
    train, duplicate = independent_signals(x, y, train, test)
    training = x[train]
    mean = training.mean(axis=(0, 2), keepdims=True, dtype=np.float64).astype(np.float32)
    std = training.std(axis=(0, 2), keepdims=True, dtype=np.float64).astype(np.float32).clip(1e-6)
    testing = x[test]
    del x
    for data in (training, testing):
        data -= mean
        data /= std
    output = run_model(training, y[train], testing, architecture=architecture, epochs=epochs, seed=seed,
                       sfreq=float(sfreq), n_classes=len(classes), log=log)
    predicted = output["y_pred"]
    if (predicted.shape != (len(test),) or predicted.dtype.kind not in "ui" or
            predicted.min() < 0 or predicted.max() >= len(classes)):
        raise ValueError("模型运行环境返回了无效的测试类别。")
    matrix = np.zeros((len(classes), len(classes)), dtype=int)
    np.add.at(matrix, (y[test], predicted), 1)
    acc = np.trace(matrix) / len(test)
    balanced = np.mean(matrix.diagonal() / matrix.sum(axis=1))
    result = Result("CNN", architecture + " · 卷积神经网络分类")
    users_train = sorted(set(people[train].tolist()))
    users_test = sorted(set(people[test].tolist()))
    split = "独立被试留出" if len(np.unique(people)) > 1 else "单被试试次留出"
    result.params = {"预测标签":label, "评估方式":split, "训练试次":len(train), "测试试次":len(test),
                     "训练被试":users_train, "测试被试":users_test, "重叠隔离试次":int(purged), "重复隔离试次":duplicate,
                     "模型":architecture, "官方模型类":str(output["class_name"].item()),
                     "Braindecode":str(output["braindecode_version"].item()), "PyTorch":str(output["torch_version"].item()),
                     "可训练参数量":int(output["n_parameters"].item()), "结构参数":json.loads(output["params_json"].item()),
                     "训练轮数":epochs, "随机种子":seed, "学习率":.001, "最大批大小":32, "优化器":"Adam",
                     "采样率 Hz":sfreq, "通道数":len(channels)}
    result.metrics = [("测试准确率", f"{acc:.1%}", f"测试集中 {np.trace(matrix)}/{len(test)} 个试次分类正确"),
                      ("平衡准确率", f"{balanced:.1%}", "各类别召回率的平均值"),
                      ("多数类基线", f"{np.mean(y[test] == np.bincount(y[train]).argmax()):.1%}", "始终预测训练集最常见的类别")]
    result.notes = ["模型从随机权重开始训练。训练集用于学习卷积核和归一化参数。混淆矩阵的行是真实类别，列是模型预测类别。",
                    "时间卷积和池化长度随分段采样点数调整，实际取值见结构参数。各层权重和归一化参数随报告导出。",
                    "结果来自一次固定划分。测试比例和各类样本数会影响评估精度。"]
    fig = Figure(figsize=(6.4, 4), layout="constrained")
    axis = fig.subplots()
    im = axis.imshow(matrix, cmap="Blues", vmin=0)
    fig.colorbar(im, ax=axis, label="试次数")
    axis.set(xlabel="预测类别", ylabel="真实类别")
    ticks = np.arange(len(classes))
    if len(classes) > 24:
        ticks = ticks[::int(np.ceil(len(classes)/24))]
    axis.set_xticks(ticks, classes[ticks], rotation=30, ha="right")
    axis.set_yticks(ticks, classes[ticks])
    if len(classes) <= 12:
        for row, col in np.ndindex(matrix.shape):
            axis.text(col, row, str(matrix[row, col]), ha="center", va="center",
                      color="white" if matrix[row, col] > matrix.max() * .55 else "#263240")
    result.figures = [("测试集混淆矩阵", fig)]
    result.table_title = "按类别核对"
    result.table = (["类别", "训练试次", "测试试次", "预测正确"], [
        [str(name), str(sum(y[train] == i)), str(matrix[i].sum()), str(matrix[i, i])] for i, name in enumerate(classes)])
    result.arrays = dict(confusion_matrix=matrix, classes=classes, channels=np.asarray(channels),
                         loss=output["loss"], train_index=train, test_index=test, y_true=y[test], y_pred=predicted,
                         subject=people, epoch_file=origins, onset_sec=starts,
                         channel_mean_uv=mean.ravel(), channel_std_uv=std.ravel())
    result.arrays.update({k:v for k, v in output.items() if k.startswith("weight_")})
    return result
