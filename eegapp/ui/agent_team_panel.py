"""Route a reviewed task back to the work window at most once."""
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel,
                               QScrollArea, QVBoxLayout, QWidget)

from ..core import workbench


def execution_plan(question, refs):
    """Separate review from explicitly requested work, in the user's order."""
    if re.search(r"先别动|不要执行|不要运行|怎么|如何|能否|如果|[?？]", question):
        return []
    clauses = re.split(r"[，,。；;\n]|然后|接着|之后|(?:并且|并|再)(?=按|用|做|跑|算|执行|运行|完成|导出)", question)
    parts = []
    review = r"复核|检查|评估|看看|辨认|识别|判断|讨论|建议"
    for clause in clauses:
        part = clause.strip(" 、！!")
        if part and not (re.search(review, part) and not re.search(r"拟合|重新分解", part)):
            parts.append(part)
    if not parts:
        return []
    remaining = "，".join(parts)
    explicit_flow = re.search(r"从预处理|一路|全流程|完整流程|整条流程", remaining)
    if (explicit_flow and workbench.requested_record_run(remaining)) or workbench.requested_workflow_resume(remaining):
        return [(None, remaining)]
    plan = []
    qualifiers = []
    for part in parts:
        # The workbench already knows the domain aliases and negative clauses.
        # Normalize ordinary imperative verbs before asking it for a single step.
        normalized = re.sub(r"^(请)?(?:帮我)?(?:完成|接着做)", "运行", part)
        step = workbench.requested_single_step(normalized, refs)
        if step:
            scope = "，".join([*qualifiers, normalized])
            plan.append((step, f"仅运行{step}。{scope}"))
            qualifiers = []
        else:
            qualifiers.append(part)
    if plan:
        if qualifiers:
            step, last = plan[-1]
            plan[-1] = step, last + "，" + "，".join(qualifiers)
        return plan
    if workbench.requested_record_run(remaining):
        return [(None, remaining)]
    return []


def execution_requested(question, refs):
    return bool(execution_plan(question, refs))


def run_review(worker, notify):
    from ..core import agent_team

    state, refs, history, question, *connection = worker.args
    cancelled = worker.isInterruptionRequested
    snapshot, team_refs = worker.team_capture.prepare(state, refs, cancelled)
    result = agent_team.review(snapshot, team_refs, question, *connection,
                               progress=notify, cancelled=cancelled,
                               role_connections=worker.team_connections)
    if cancelled():
        raise ValueError("已停止等待模型回复。")
    worker.team_result = result
    if not worker.team_execution or not result.can_continue or result.proposals or result.disagreements:
        return result.answer, result.proposals, result.trace
    worker._ui_request(worker.team_validating)
    worker.team_executing = True
    return execute(worker, result.answer, notify)


def execute(worker, summary, notify):
    state, refs, history, question, *connection = worker.args
    plan = execution_plan(question, refs)
    # A text-only coordinator can run a reviewed task using the saved marks.
    # Keep the original image refs available for evidence in the conversation.
    refs = [(kind, name) for kind, name in refs if not (
        kind == "attachment" and state["attachments"].get(name, {}).get("ica"))]
    history = [*history, {"role": "assistant", "content":
        "协作审阅已完成。下列文字是待核对的审阅意见。按用户本条请求及工作窗口中的实际参数执行，"
        "已复核的 ICA 标记使用当前已保存清单。\n" + summary}]
    trace = list(worker.team_result.trace) if worker.team_result else []
    proposals = []
    answers = []
    for step, request in plan:
        if worker.isInterruptionRequested():
            break
        if step and workbench.requested_single_step(request, refs) != step:
            answers.append(f"「{step}」的执行范围需要确认，请单独指定这一步的设置。")
            break
        try:
            answer, changes, receipts = workbench.discuss(state, refs, history, request, *connection,
                progress=notify, cancelled=worker.isInterruptionRequested)
        except workbench.ModelRequestError as exc:
            exc.trace = [*trace, *exc.trace]
            raise
        answers.append(answer)
        proposals.extend(changes)
        trace.extend(receipts)
        if changes or (step and not any(
                tool == "run_single_step" and result.get("步骤") == step and "error" not in result
                for tool, result in receipts)):
            break
    result = "\n\n".join(answers)
    if worker.team_result:
        result = summary + "\n\n**工作窗口**\n" + result
    return result, proposals, trace


class EvidenceImage(QScrollArea):
    def __init__(self):
        super().__init__()
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.setWidget(self.image)
        self.setAlignment(Qt.AlignCenter)
        self.original = QPixmap()
        self.zoom = False

    def display(self):
        if self.original.isNull():
            self.image.setText("该成分图已不可用，请重新生成。")
        else:
            pixmap = self.original if self.zoom else self.original.scaled(
                self.viewport().size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image.setPixmap(pixmap)
        self.image.adjustSize()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.display()


def evidence_page(images, selected=None):
    widget = QWidget()
    layout = QVBoxLayout(widget)
    picker = QComboBox()
    picker.addItems(list(images))
    picker.setAccessibleName("查看成分")
    layout.addWidget(picker)
    view = EvidenceImage()
    layout.addWidget(view, 1)
    zoom = QCheckBox("原始大小")
    layout.addWidget(zoom)

    def load(name):
        view.original = QPixmap(str(images[name]["path"]))
        view.display()

    def magnify(checked):
        view.zoom = checked
        view.display()

    if selected in images:
        picker.setCurrentText(selected)
    picker.currentTextChanged.connect(load)
    zoom.toggled.connect(magnify)
    load(picker.currentText())
    return widget


def show_evidence(parent, capture):
    dialog = QDialog(parent)
    dialog.setWindowTitle("本轮 ICA 原图")
    dialog.resize(780, 610)
    layout = QVBoxLayout(dialog)
    layout.addWidget(evidence_page(capture.images), 1)
    close = QDialogButtonBox(QDialogButtonBox.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.exec()
