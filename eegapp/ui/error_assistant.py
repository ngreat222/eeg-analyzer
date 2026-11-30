"""Read-only diagnostic replies scoped to the originating project and conversation."""
import time
from hashlib import sha256
from threading import Thread

from PySide6.QtCore import QEvent, QObject, QTimer, Signal, Slot
from PySide6.QtWidgets import QMessageBox

from ..core import error_explanation


class ErrorAssistant(QObject):
    answered = Signal(object, str)

    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.recent = {}
        self.pending = {}
        self.answered.connect(self._receive)

    def invalidate(self):
        self.pending.clear()
        self.recent.clear()
        if self.studio.host is not None:
            self.studio.host._diagnostic_generation += 1

    def report(self, title, reason, details="", remote=True):
        issue = error_explanation.classify(title, reason, details)
        fingerprint = sha256(f"{title}\0{reason}".encode("utf8", errors="replace")).digest()
        now = time.monotonic()
        self.recent = {key: ts for key, ts in self.recent.items() if now - ts < 15}
        if fingerprint in self.recent or any(v[2] == fingerprint for v in self.pending.values()):
            return
        self.recent[fingerprint] = now
        self.studio.say("错误解析 · 本地", issue.summary())
        if not remote or len(self.pending) >= 2:
            return
        try:
            connection = self.studio.connection()
        except (OSError, RuntimeError, ValueError):
            return
        key, provider, model, base = connection
        if not model or not base or (not key and provider != "自定义兼容服务"):
            return
        ticket = object()
        self.pending[ticket] = (self.studio.bound, self.studio.session_id, fingerprint, provider)

        def work():
            try:
                answer = error_explanation.model_explanation(issue, connection)
            except Exception:
                # A diagnostic failure should never feed itself back into the assistant.
                answer = ""
            try:
                self.answered.emit(ticket, answer)
            except RuntimeError:
                pass  # The window was destroyed while the network read was pending.

        Thread(target=work, daemon=True, name="BIAP error explanation").start()

    @Slot(object, str)
    def _receive(self, ticket, answer):
        origin = self.pending.pop(ticket, None)
        if origin is None or self.studio.bound is not origin[0] or self.studio.session_id != origin[1]:
            return
        if answer:
            self.studio.say(origin[3] + " · 错误解析", answer)
        else:
            self.studio.say("错误解析 · 本地", "模型暂时未返回解释，可以先按上面的建议核对。")


class WorkspaceWarnings(QObject):
    """Surface existing workspace warnings; leave user decisions alone."""
    def __init__(self, host):
        super().__init__(host)
        self.host = host

    def eventFilter(self, widget, event):
        if (event.type() == QEvent.Show and isinstance(widget, QMessageBox)
                and widget.icon() in (QMessageBox.Warning, QMessageBox.Critical)
                and widget.standardButtons() in (QMessageBox.Ok, QMessageBox.Close)
                and widget.windowTitle() != "打开 AI 助手" and self.host.isAncestorOf(widget)):
            title, reason = widget.windowTitle(), widget.text()
            if title == "流程工作台" and any(s in reason for s in ("本轮请求结束", "对话仍在执行", "请求正在执行")):
                return False
            origin = self.host.diagnostic_context()
            QTimer.singleShot(0, self.host, lambda: self.host.explain_failure(origin, title, reason))
        return False
