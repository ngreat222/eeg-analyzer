"""Bind a read-only team review to one recording and, for visual review, one ICA fit."""
from collections import Counter
from copy import copy, deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..core import attachments, events, project as pj, reading, workbench
from . import project_bridge
from .record_workflow import RecordWorkflow, current_record


def _wants_ica_review(question, has_images):
    # A single-step ICA fit uses the normal runner. Only a request to assess the
    # components needs an existing fit and visual evidence.
    declined = False
    for clause in re.split(r"[，,。；;！？!?\n]", question):
        if re.search(r"(?:不用|不要|跳过|无需|不必|先不)(?:再)?(?:复核|检查|看|分析|评估)?\s*(?:ICA|成分)", clause, re.I):
            declined = True
            continue
        if re.search(r"IC[-_ ]?\d+", clause, re.I) and re.search(r"为什么|依据|原因|理由", clause):
            return True
        if (re.search(r"ICA|独立成分|IC[-_ ]?\d+|成分", clause, re.I)
                and re.search(r"检查|复核|看|审核|识别|判断|伪迹|剔除|去除|排除|标记|评估|review|inspect|artifact", clause, re.I)):
            return True
    # The composer can retain images from a prior turn. A new single-step run
    # (including fitting an ICA) must not quietly reopen that visual review.
    return has_images and not declined and not workbench.requested_single_step(question)


def _input_stamp(panel, rid):
    project = panel.host.project
    subject, record = project.get_rec(rid)
    _, _, epochs = pj.record_epoch_scope(project, record)
    paths = [Path(record.source), Path(project.events_path(record))]
    for relative in (record.clean_file, epochs, subject.locs):
        if relative:
            paths.append(Path(project.path(relative)))
    files = []
    for path in paths:
        try:
            stat = path.stat()
            files.append((str(path), stat.st_size, stat.st_mtime_ns))
        except FileNotFoundError:
            files.append((str(path), None, None))
    return (asdict(record), asdict(project.pipeline), subject.locs, subject.rename_from_locs,
            files, project_bridge.steps(panel.host), deepcopy(project.assistant_data.get("analysis", {})))


def _record_counts(source, event_path, epoch_path):
    # Project.events() would import and save events on first read. A review must
    # have no side effects, including when it is stopped before any model call.
    output = {}
    try:
        if event_path.is_file():
            table = events.load(str(event_path))
        else:
            raw = reading.read_header(str(source), log=lambda _: None)
            try:
                table = events.from_raw(raw)
            finally:
                raw.close()
        output["原始事件计数"] = dict(Counter(str(v) for v in table["description"]))
    except Exception as exc:
        output["事件读取"] = f"无法核实事件数量（{type(exc).__name__}）"
    if epoch_path is None:
        output["分段状态"] = "这条记录尚无独立分段结果"
    else:
        try:
            epochs = pj.read_epochs(str(epoch_path), preload=False)
            output["分段保留数"] = {k: int(v) for k, v in pj.retained_condition_counts(epochs).items()}
        except Exception as exc:
            output["分段状态"] = f"无法读取这条记录的分段结果（{type(exc).__name__}）"
    return output


def _check_cancelled(cancelled):
    if cancelled and cancelled():
        raise InterruptedError("协作已停止。")


@dataclass
class TeamCapture:
    project: object
    rid: str
    stamp: tuple
    summary: dict
    source: Path
    event_path: Path
    epoch_path: object
    epoch_stamp: tuple = None
    fit: str = ""
    marks: frozenset = frozenset()
    picks: tuple = ()
    raw_ica: object = None
    ica: object = None
    images: dict = field(default_factory=dict)
    folder: object = None
    previous_review: str = ""

    def _check_target(self, panel):
        if panel.bound is not self.project or panel.host.project is not self.project or current_record(panel.host) != self.rid:
            raise ValueError("工作窗口的项目或当前记录已切换，请重新发起协作。")
        project = self.project
        if project._saved_bytes is not None and Path(project.json_path).read_bytes() != project._saved_bytes:
            raise ValueError("项目文件已经变化，请重新打开项目后发起协作。")
        if self.fit:
            page = panel.host.pages["预处理"]
            _, record = page.check_fit(self.fit)
            if record.id != self.rid:
                raise ValueError("当前 ICA 分解属于另一条记录，请重新复核。")

    def validate(self, panel):
        self._check_target(panel)
        if self.stamp != _input_stamp(panel, self.rid):
            raise ValueError("协作期间记录数据或分析设置已变化，请按当前记录重新复核。")
        if self.fit and self.marks != panel.host.pages["预处理"].marked_components():
            raise ValueError("ICA 排除清单已被修改，请重新复核当前标记。")

    def existing_epoch_scope(self, project, rid):
        """Read the exact older epochs the user chose, even if ICA invalidated the live pointer."""
        if self.project is not project or self.rid != rid or self.epoch_path is None:
            raise ValueError("这份分段不属于当前复核的记录。")
        try:
            stat = self.epoch_path.stat()
        except FileNotFoundError as exc:
            raise ValueError("本轮复核所用的分段文件已移除，请重新分段。") from exc
        if self.epoch_stamp != (stat.st_size, stat.st_mtime_ns):
            raise ValueError("本轮复核所用的分段文件已被更改，请重新复核。")
        owner, record = project.get_rec(rid)
        subject = copy(owner)
        subject.recordings = [record]
        subject.status, subject.epochs_file, subject.n_trials = pj.STATUS_DONE, str(self.epoch_path), {}
        scope = copy(project)
        scope.subjects, scope._cache = [subject], {}
        return scope, subject

    def after_apply(self, panel):
        """Called synchronously by the UI after it commits this team's own checked items."""
        self._check_target(panel)
        self.stamp = _input_stamp(panel, self.rid)
        if self.fit:
            self.marks = frozenset(panel.host.pages["预处理"].marked_components())

    def prepare(self, state, refs, cancelled=None):
        """Worker thread: read only the captured input and build evidence outside the Qt loop."""
        # Chats keep the capture for evidence previews and validation. The
        # recording and its fitted arrays are needed only during this request.
        raw, ica = self.raw_ica, self.ica
        self.raw_ica = self.ica = None
        _check_cancelled(cancelled)
        context = dict(self.summary, **_record_counts(self.source, self.event_path, self.epoch_path))
        files = dict(state.get("attachments", {}))
        references = [ref for ref in refs if ref[0] != "attachment" or
                      not files[ref[1]].get("ica") or ref[1] in self.images]
        have = {info["ica"]["component"] for info in self.images.values()}
        missing = [i for i in self.picks if i not in have]
        if missing:
            from ..core.ica_visual import evidence
            self.folder = TemporaryDirectory(prefix="biap-team-ica-")
            _check_cancelled(cancelled)
            paths = evidence(raw, ica, missing, Path(self.folder.name), cancelled=cancelled)
            for i, path in zip(missing, paths, strict=True):
                info = attachments.inspect_file(path)
                name = f"ICA复核 · {info['name']}"
                while name in files or name in self.images:
                    name = "复核 · " + name
                info["ica"] = dict(record=self.rid, fit=self.fit, component=i, excluded=i in self.marks)
                self.images[name] = info
                references.append(("attachment", name))
        files.update(self.images)
        _check_cancelled(cancelled)
        return dict(state, team_context=context, previous_review=self.previous_review, attachments=files), references


def capture(panel, state, refs, question):
    """GUI thread: select one project/record/fit; capture the evidence identities before dispatch."""
    host = panel.host
    project = panel.bound
    if host is None or project is None or host.project is not project:
        raise ValueError("请先打开项目，在工作窗口选中要协作分析的记录。")
    if host.runner.busy:
        raise ValueError("工作窗口正在处理数据，请等当前任务结束后再发起协作。")
    rid = current_record(host)
    if not rid:
        raise ValueError("请先在工作窗口选中一条记录，再发起这条记录的协作。")
    subject, record = project.get_rec(rid)
    _, _, epoch_path = pj.record_epoch_scope(project, record)
    via_refs = RecordWorkflow(panel, rid, question).ref_records
    if any(other != rid for other in via_refs):
        raise ValueError("引用记录和工作窗口的当前记录不一致，请选择同一条记录后协作。")
    selected = {name: deepcopy(state["attachments"][name]) for kind, name in refs
                if kind == "attachment" and state["attachments"][name].get("ica")}
    review = _wants_ica_review(question, bool(selected))
    context = {"记录": rid, "被试": subject.name, "处理状态": record.status, "坏导": list(record.bads),
               "已标记坏段数": len(record.bad_segments), "review_ica": review}
    analysis = workbench.requested_analysis(question)
    if analysis:
        steps = {step["name"]: step["params"] for step in state.get("flow", ())}
        context["工作窗口分析参数"] = {key: value for key, value in steps.get(analysis, {}).items()
                                      if key != "模型文件"}
        context["当前分段参数"] = deepcopy(steps.get("事件分段", {}))
    gate = TeamCapture(project, rid, _input_stamp(panel, rid), context, Path(record.source),
                       Path(project.events_path(record)), Path(project.path(epoch_path)) if epoch_path else None)
    if gate.epoch_path and gate.epoch_path.is_file():
        stat = gate.epoch_path.stat()
        gate.epoch_stamp = stat.st_size, stat.st_mtime_ns
    if review:
        page = host.pages["预处理"]
        token = getattr(page, "fit_token", "")
        if not token or page.ica is None:
            raise ValueError("当前记录还没有可复核的 ICA 图。请在预处理的「更多操作 → 拟合 ICA」完成拟合，然后再次发起协作。")
        _, fitted = page.check_fit(token)
        if fitted.id != rid:
            raise ValueError("请先在预处理页为当前记录拟合 ICA 后再复核。")
        total = int(page.ica.n_components_)
        gate.fit, gate.marks = token, frozenset(page.marked_components())
        gate.raw_ica, gate.ica = page.raw_ica, page.ica
        for info in selected.values():
            marker = info["ica"]
            if (marker["record"] != rid or marker["fit"] != token or
                    type(marker["component"]) is not int or not 0 <= marker["component"] < total):
                raise ValueError("引用的 ICA 成分图不属于当前记录的这次分解，请重新选图。")
            marker["excluded"] = marker["component"] in gate.marks
        requested = [int(i) for i in re.findall(r"\bIC[-_ ]?(\d+)", question, re.I | re.ASCII)]
        attached = [info["ica"]["component"] for info in selected.values()]
        gate.picks = tuple(dict.fromkeys(requested or attached or range(total)))
        if not gate.picks or any(i >= total for i in gate.picks):
            raise ValueError(f"这次 ICA 分解包含 IC-000 到 IC-{total-1:03d}；请核对成分编号。")
        gate.images = {name: info for name, info in selected.items() if info["ica"]["component"] in gate.picks}
        context["本轮复核成分"] = list(gate.picks)
        context["当前已标记排除"] = sorted(gate.marks)
    if re.search(r"刚才|上次|上面|上一轮|之前|你们|为什么|依据|理由|这个成分", question):
        active_fit = getattr(host.pages["预处理"], "fit_token", "")
        for entry in reversed(getattr(panel, "entries", [])):
            if entry.get("review_record") == rid:
                if not entry.get("review_fit") or entry["review_fit"] == active_fit:
                    gate.previous_review = entry["text"][:4000]
                break
    gate._check_target(panel)
    return gate
