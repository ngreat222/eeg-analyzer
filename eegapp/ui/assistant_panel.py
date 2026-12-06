"""可选 AI 助手：对话、附件、SQL 预览与工作副本。"""
import csv
import json
import os
import sqlite3
import sys
from queue import Empty, Queue
from copy import deepcopy
from functools import partial
from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QEvent, QIODevice, QModelIndex, QSaveFile, QSettings, QSignalBlocker, Qt, QThread, QTimer, Signal)
from PySide6.QtGui import QDrag, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
    QFrame, QComboBox, QFormLayout, QMenu, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QStackedWidget, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QTableView,
    QSizePolicy, QTextBrowser, QVBoxLayout, QWidget)

from eegapp import APP_NAME, compat, theme
from eegapp.core import workbench as engine, attachments, credentials
from .chat_transcript import ChatTranscript, ElidedButton
from . import chat_appearance
from .widgets import icon
from .conversation_library import ConversationLibrary
from ..core.conversation_store import ConversationStore, new_id, safe_text
from .assistant_inspector import Inspector, ReferenceWave
from . import project_bridge as bridge

MIME = "application/x-biap-reference"
USER = Qt.ItemDataRole.UserRole
STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BIAP-Workbench" / "workspace.json"


def button(text, fn, primary=False):
    b = QPushButton(text)
    b.clicked.connect(fn)
    if primary:
        b.setObjectName("primary")
        b.setProperty("kind", "primary")
    return b


def display(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def step_subset(proposal, fields, before=None):
    before = proposal["before"] if before is None else before
    after = deepcopy(before)
    for key in fields:
        after["params"][key] = proposal["after"]["params"][key]
    return dict(proposal, before=before, after=after, base=engine.stamp(before), fields=fields)


def parameter_text(value):
    if isinstance(value, bool):
        return "开启" if value else "关闭"
    if isinstance(value, list):
        return "、".join(map(str, value)) or "无"
    return str(value)


def panel():
    w = QWidget()
    layout = QVBoxLayout(w)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(8)
    return w, layout


class ReviewImage(QLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class RefList(QListWidget):
    def __init__(self, reorder=False):
        super().__init__()
        self.setDragEnabled(True)
        self.setDefaultDropAction(Qt.MoveAction if reorder else Qt.CopyAction)
        if reorder:
            self.setDragDropMode(QAbstractItemView.InternalMove)

    def startDrag(self, supported):
        item = self.currentItem()
        if not item:
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData([item]))
        drag.setPixmap(self.viewport().grab(self.visualItemRect(item)))
        drag.exec(Qt.CopyAction | Qt.MoveAction, Qt.CopyAction)

    def dropEvent(self, event):
        if event.source() is self and self.dragDropMode() == QAbstractItemView.InternalMove:
            row = self.currentRow()
            pos = event.position().toPoint()
            other = self.itemAt(pos)
            dest = self.count() if not other else self.row(other) + int(pos.y() > self.visualItemRect(other).center().y())
            if row >= 0 and dest not in (row, row+1):
                self.model().moveRow(QModelIndex(), row, QModelIndex(), dest)
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def mimeData(self, items):
        mime = super().mimeData(items)
        mime.setData(MIME, json.dumps(items[0].data(USER)).encode())
        return mime


class Composer(QPlainTextEdit):
    send_requested = Signal()

    def __init__(self):
        super().__init__()
        self.document().setDocumentMargin(3)
        self.document().documentLayout().documentSizeChanged.connect(self.fit_text)
        self.fit_text()

    def fit_text(self, *_):
        # QPlainTextDocumentLayout reports its height in wrapped lines.
        lines = min(5, max(2, int(self.document().size().height())))
        height = lines * (self.fontMetrics().lineSpacing() + 2) + 2 * (self.frameWidth() + 3)
        if self.height() != height:
            self.setFixedHeight(height)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() and not event.isAutoRepeat():
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


class TableModel(QAbstractTableModel):
    def __init__(self, data):
        super().__init__()
        self.table = data

    def rowCount(self, parent=QModelIndex()):
        return len(self.table["rows"])

    def columnCount(self, parent=QModelIndex()):
        return len(self.table["columns"])

    def headerData(self, idx, direction, role):
        if role == Qt.DisplayRole:
            return self.table["columns"][idx] if direction == Qt.Horizontal else str(idx+1)

    def data(self, idx, role):
        if idx.isValid() and role == Qt.DisplayRole:
            v = self.table["rows"][idx.row()][idx.column()]
            return "" if v is None else str(v)


def table_view(data):
    view = QTableView()
    model = TableModel(data)
    model.setParent(view)
    view.setModel(model)
    view.setAlternatingRowColors(True)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    view.horizontalHeader().setStretchLastSection(True)
    return view


class Worker(QThread):
    result = Signal(object)
    error = Signal(str)
    progress = Signal(object)
    workflow_requested = Signal(object)
    workspace_requested = Signal(object)
    view_requested = Signal(object)
    team_validating = Signal(object)

    def workflow_call(self, op, data=None):
        return self._ui_request(self.workflow_requested, op, data)

    def work_window(self, args):
        return self._ui_request(self.workspace_requested, args)

    def _ui_request(self, signal, *args):
        reply = Queue(1)
        signal.emit((*args, reply))
        while not self.isInterruptionRequested():
            try:
                result = reply.get(timeout=.25)
            except Empty:
                continue
            if isinstance(result, Exception):
                raise ValueError(str(result))
            return result
        raise ValueError("工作流已停止。")
    def request_view(self, target):
        reply = Queue(1)
        self.view_requested.emit((target, reply))
        try:
            result = reply.get(timeout=12)
        except Empty:
            raise ValueError("工作窗口忙，未能确认打开参数页。")
        if isinstance(result, Exception):
            raise ValueError(str(result))
        return result

    def __init__(self, args):
        super().__init__()
        self.args = args
        self.started_tools = False
        self.partial_result = ([], [])
        self.retry_cancel = None
        self.reported_objects = set(args[1])
        self.team_capture = None
        self.team_connections = {}
        self.team_result = None
        self.team_resume_summary = None
        self.team_execution = False
        self.team_executing = False
        self.team_window_started = False

    def run(self):
        def notify(event):
            if event.get("phase") == "start" and not event.get("tool", "").startswith("team_"):
                self.started_tools = True
            self.progress.emit(event)
        try:
            if self.team_capture is not None:
                from . import agent_team_panel
                if self.team_resume_summary is None:
                    result = agent_team_panel.run_review(self, notify)
                else:
                    self.team_executing = True
                    result = agent_team_panel.execute(self, self.team_resume_summary, notify)
            else:
                result = engine.discuss(*self.args, progress=notify, cancelled=self.isInterruptionRequested)
            self.result.emit(result)
        except engine.ModelRequestError as exc:
            self.partial_result = exc.proposals, exc.trace
            self.error.emit(str(exc))
        except Exception as e:
            self.error.emit(str(e))


class Studio(QMainWindow):
    def __init__(self, path=STATE, host=None):
        super().__init__()
        if host is None:
            from .popup_appearance import popup_appearance
            popup_appearance().refresh()
        self.path = path
        self.host = host
        self.bound = host.project if host else None
        self.event_refs = {}
        self.record_sources = {}
        self.files = {}
        self.ica_dirs = []
        self.state = bridge.session_state(host) if self.bound else json.loads(path.read_text(encoding="utf8")) if path.exists() else engine.initial_state()
        self.refs, self.history, self.proposals, self.undo = [], [], [], []
        self.worker = None
        self.workflow = None
        self.previous_workflow = None
        self.team_continuation = None
        self.team_reviews = {}
        self.desktop = None
        self.review_links = []
        self.trace = []
        self.sessions = {}
        self.session_id = new_id()
        self.entries = []
        self.catalog = {}
        self.store = None
        self.loading_chat = True
        self.chat_dirty = False
        self.save_timer = QTimer(self, singleShot=True, interval=350)
        self.save_timer.timeout.connect(self.flush_conversation)
        self.prefs = QSettings("EEGAnalyzer","Assistant")
        self.provider = self.prefs.value("provider", "DeepSeek")
        if self.provider not in engine.PROVIDERS:
            self.provider = "DeepSeek"
        self.keys = {}
        from .error_assistant import ErrorAssistant
        self.error_guide = ErrorAssistant(self)

        self.setWindowTitle("AI 助手")
        self.setWindowIcon(QIcon(compat.resource_path("assets", "icon.png")))
        self.resize(1080, 750)
        left, lay = panel()
        left.setObjectName("left")
        lay.addWidget(self.heading("分析流程"))
        self.allflow = RefList()
        self.allflow.setMaximumHeight(42)
        self.item(self.allflow, "整条流程", ("flow", "全部步骤"))
        lay.addWidget(self.allflow)
        self.flow = RefList(True)
        self.flow.setToolTip("拖动排序；拖入右侧对话区可引用单个步骤。双击可查看参数。")
        lay.addWidget(self.flow, 3)
        lay.addWidget(self.heading("工作表"))
        self.tables = RefList()
        lay.addWidget(self.tables, 1)
        row = QHBoxLayout()
        row.addWidget(button("导入表格", self.import_table))
        row.addWidget(button("导出副本", self.export_table))
        lay.addLayout(row)
        center, lay = panel()
        center.setObjectName("ChatPane")
        self.setCentralWidget(center)
        head = QHBoxLayout()
        self.threads = QComboBox()
        self.threads.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.threads.setMinimumContentsLength(4)
        self.threads.setToolTip("切换本项目的对话")
        self.threads.addItem("新对话", self.session_id)
        self.threads.setParent(center)
        self.threads.hide()
        self.thread_heading = self.heading("AI 助手")
        self.thread_heading.setTextFormat(Qt.PlainText)
        self.thread_heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.thread_heading.installEventFilter(self)
        head.addWidget(self.thread_heading, 1)
        self.history_button = button("历史", self.show_thread_history)
        self.history_button.setAccessibleName("历史对话")
        self.history_button.setToolTip("查看、重命名或删除本项目的对话")
        head.addWidget(self.history_button)
        add_chat = button("＋", self.new_conversation)
        add_chat.setAccessibleName("新对话")
        add_chat.setToolTip("新对话")
        head.addWidget(add_chat)
        self.models_button = button("选择模型", self.configure)
        head.addWidget(self.models_button)
        more = QPushButton("更多")
        menu = QMenu(more)
        if host:
            from . import agent_team_models
            menu.addAction("协作模型…", lambda: agent_team_models.configure(self))
            menu.addAction("运行当前记录到导出…", self.draft_record_workflow)
            menu.addAction("核对已保存参数", self.show_saved_parameters)
        if sys.platform == "win32":
            menu.addAction("授权操作其他软件窗口…", self.choose_desktop)
        menu.addAction("新对话", self.new_conversation)
        menu.addAction("试试看（离线示例）", self.demo)
        menu.addAction("查看本次工具记录", lambda: self.inspect("工具记录", self.trace))
        menu.addAction("撤销上一次修改", self.revert)
        more.setMenu(menu)
        head.addWidget(more)
        lay.addLayout(head)
        self.workflow_bar = QWidget()
        flow_row = QHBoxLayout(self.workflow_bar)
        self.workflow_pause = QPushButton("暂停在下一步")
        self.workflow_pause.setCheckable(True)
        self.workflow_pause.toggled.connect(self.toggle_workflow_pause)
        flow_row.addWidget(self.workflow_pause)
        flow_row.addWidget(button("停止工作流", self.stop_workflow))
        lay.addWidget(self.workflow_bar)
        self.workflow_bar.hide()

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.chat_views = QStackedWidget()
        self.chat_views.addWidget(self.splitter)
        self.thread_library = ConversationLibrary(self)
        self.chat_views.addWidget(self.thread_library)
        lay.addWidget(self.chat_views, 1)
        self.conversation = QWidget()
        self.conversation.setMinimumWidth(0)
        conversation = self.conversation
        messages = QVBoxLayout(conversation)
        self.message_layout = messages
        messages.setContentsMargins(0, 0, 0, 0)
        self.splitter.addWidget(conversation)
        self.library = QTabWidget()
        self.referenced = QListWidget()
        self.referenced.itemClicked.connect(lambda item: self.open_reference(*item.data(USER)))
        self.library.addTab(self.referenced, "本轮引用")
        if host:
            from .project_sources import ProjectSources
            host.project_sources = ProjectSources(host)
            self.library.addTab(host.project_sources, "项目素材")
        self.library.addTab(left, "流程与工作表")
        self.welcome = chat_appearance.quick_start(self)
        messages.addWidget(self.welcome, 1)
        self.chat = ChatTranscript()
        self.chat.hide()
        messages.addWidget(self.chat, 3)
        self.workspace_button = button("工作窗口", lambda: self.open_inspector(1))
        self.workspace_button.setObjectName("ComposeAction")
        self.workspace_button.setToolTip("查看当前记录的波形与已保存参数")

        box = QFrame()
        box.setObjectName("composer")
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        compose = QVBoxLayout(box)
        compose.setContentsMargins(10, 8, 10, 8)
        compose.setSpacing(5)
        if host:
            mode_row = QHBoxLayout()
            self.team_mode = QComboBox()
            self.team_mode.setObjectName("AssistantTeamMode")
            self.team_mode.setAccessibleName("助手模式")
            self.team_mode.addItem("单助手", "single")
            self.team_mode.addItem("多智能体", "team")
            self.team_mode.setToolTip("两个智能体独立检查，再由协调助手汇总。默认共用当前模型，可在「更多 → 协作模型」分别选择。")
            mode_row.addWidget(self.team_mode)
            mode_row.addStretch()
            self.cancel_team = button("停止本次协作", self.stop_team)
            self.cancel_team.hide()
            mode_row.addWidget(self.cancel_team)
            compose.addLayout(mode_row)
        self.attachbar = QWidget()
        chiprow = QHBoxLayout(self.attachbar)
        chiprow.setContentsMargins(0, 0, 0, 0)
        self.attachment_label = button("", self.show_references)
        chiprow.addWidget(self.attachment_label)
        chiprow.addStretch(1)
        self.image_button = button("查看图片", self.show_images)
        chiprow.addWidget(self.image_button)
        chiprow.addWidget(button("移除引用", self.clear_refs))
        self.attachbar.hide()
        compose.addWidget(self.attachbar)
        self.desktop_indicator = button("", self.stop_desktop)
        self.desktop_indicator.hide()
        compose.addWidget(self.desktop_indicator)
        self.edit = Composer()
        self.edit.setPlaceholderText("输入消息，或拖入记录、步骤和文件…")
        self.edit.send_requested.connect(self.submit)
        compose.addWidget(self.edit)
        row = QHBoxLayout()
        self.refs_button = button("引用项目", self.toggle_library)
        self.refs_button.setObjectName("ComposeAction")
        self.refs_button.setIcon(icon("mdi6.link-variant"))
        self.refs_button.setCheckable(True)
        row.addWidget(self.refs_button)
        attach_file = button("附件", self.choose_files)
        attach_file.setObjectName("ComposeAction")
        attach_file.setIcon(icon("mdi6.paperclip"))
        row.addWidget(attach_file)
        row.addWidget(self.workspace_button)
        row.addStretch()
        self.send = button("", self.submit, True)
        self.send.setIcon(icon("mdi6.arrow-up", theme.C["on_accent"]))
        self.send.setToolTip("发送消息（Enter）")
        self.send.setAccessibleName("发送消息")
        row.addWidget(self.send)
        compose.addLayout(row)
        messages.addWidget(box)
        for target in (self.chat.viewport(), self.edit.viewport(), self.welcome, center, box, self.attachbar):
            target.setAcceptDrops(True)
            target.installEventFilter(self)

        self.review = QWidget()
        lay = QVBoxLayout(self.review)
        lay.setContentsMargins(2, 4, 2, 2)
        self.review_title = QLabel("本轮还没有待采用的建议")
        self.review_title.setWordWrap(True)
        lay.addWidget(self.review_title)
        self.pending = QListWidget()
        self.pending.setMaximumHeight(140)
        self.pending.currentRowChanged.connect(self.preview)
        self.pending.itemChanged.connect(self.select_proposal)
        lay.addWidget(self.pending)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        row.addWidget(button("忽略这项", self.dismiss))
        row.addStretch()
        row.addWidget(button("撤销上次", self.revert))
        row.addWidget(button("采用勾选项", self.accept, True))
        lay.addLayout(row)
        self.apply_team_continue = button("确认本轮选择并继续原任务", self.confirm_team)
        self.apply_team_continue.hide()
        lay.addWidget(self.apply_team_continue)
        self.inspector = Inspector(self, self.library, self.review)
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.inspector.hide()
        if self.host:
            self.work_timer = QTimer(self)
            self.work_timer.setSingleShot(True)
            self.work_timer.timeout.connect(self.refresh_visible_work)
            self.host.stack.currentChanged.connect(self.queue_work_update)
            self.host.pages["项目"].table.itemSelectionChanged.connect(self.queue_work_update)
            for page in self.host.pages.values():
                for attr in ("recs", "scope"):
                    control = getattr(page, attr, None)
                    if isinstance(control, QComboBox):
                        control.currentIndexChanged.connect(self.queue_work_update)
            self.host.runner.busy_changed.connect(self.queue_work_update)
        self.threads.currentIndexChanged.connect(self.switch_conversation)
        self.edit.textChanged.connect(self.chat_changed)
        self.flow.itemDoubleClicked.connect(lambda item: self.inspect("步骤参数", self.step(item.text())))
        self.allflow.itemDoubleClicked.connect(lambda _: self.attach(("flow","全部步骤")))
        self.tables.itemDoubleClicked.connect(lambda item: self.inspect(item.text(), self.state["tables"][item.text()], True))
        self.flow.model().rowsMoved.connect(self.moved)
        self.refresh()
        self.edit.setFocus()
        self.apply_theme()
        self.sync_refs()
        if self.prefs.contains("provider"):
            self.models_button.setText(self.provider)
        self.load_conversations()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "splitter"):
            direction = Qt.Horizontal if self.width() >= 680 else Qt.Vertical
            if self.splitter.orientation() != direction:
                self.splitter.setOrientation(direction)
                self.size_inspector()
            if hasattr(self, "workspace_button"):
                self.workspace_button.setText("窗口" if self.width()<480 else "工作窗口")

    def queue_work_update(self, *_):
        if self.inspector.isVisible() and self.inspector.tabs.currentIndex() == 1:
            self.work_timer.start(80)

    def refresh_visible_work(self):
        if self.inspector.isVisible() and self.inspector.tabs.currentIndex() == 1:
            self.inspector.update_work()

    def size_inspector(self):
        wide = self.splitter.orientation() == Qt.Horizontal
        extent = self.splitter.width() if wide else self.splitter.height()
        self.splitter.setSizes([int(extent*.55), int(extent*.45)])

    def open_inspector(self, index):
        opening = self.inspector.isHidden()
        self.inspector.show()
        if index == 1 and self.inspector.tabs.currentIndex() == 1:
            self.inspector.update_work()
        self.inspector.tabs.setCurrentIndex(index)
        if opening:
            self.size_inspector()

    def close_inspector(self):
        if self.host and self.host.sources_action.isChecked():
            self.host.sources_action.setChecked(False)
        self.refs_button.setChecked(False)
        self.inspector.hide()
        self.edit.setFocus()

    def apply_theme(self):
        self.setStyleSheet(chat_appearance.stylesheet())

    def toggle_library(self, visible):
        if self.host:
            self.host.sources_action.setChecked(visible)
        else:
            self.show_library(visible)

    def show_library(self, visible):
        self.refs_button.setChecked(visible)
        if visible:
            if self.host:
                self.host.project_sources.fill()
                self.library.setCurrentWidget(self.host.project_sources)
            else:
                self.library.setCurrentIndex(self.library.count()-1)
            self.inspector.files.setCurrentIndex(0)
            self.open_inspector(0)
        elif self.inspector.tabs.currentIndex() == 0 and self.inspector.files.currentIndex() == 0:
            self.inspector.hide()

    def stop_desktop(self):
        if self.desktop:
            self.desktop.revoked.set()
            self.desktop = None
        self.desktop_indicator.hide()

    def choose_desktop(self):
        from .desktop_access import DesktopAccess
        if self.worker and self.worker.isRunning():
            return self.warn("请在发送下一条消息前选择窗口。")
        try:
            session = DesktopAccess.choose(self)
        except Exception as exc:
            return self.warn(exc)
        if session:
            self.stop_desktop()
            self.desktop = session
            self.desktop_indicator.setText("停止授权 · " + session.window["title"])
            self.desktop_indicator.show()

    def bind_project(self):
        self.error_guide.invalidate()
        self.loading_chat = True
        self.save_timer.stop()
        self.stop_workflow()
        self.forget_team_continuation()
        self.previous_workflow = None
        self.stop_desktop()
        if self.worker is not None:
            if self.worker.team_capture is not None:
                self.worker.requestInterruption()
            self.worker.bound = object()
        self.toggle_library(False)
        self.close_inspector()
        self.inspector.cached_wave = None
        self.inspector.files.setCurrentIndex(0)
        if self.inspector.files.count() > 1:
            old_preview = self.inspector.files.widget(1)
            self.inspector.files.removeWidget(old_preview)
            old_preview.deleteLater()
        for session in self.sessions.values():
            if session["chat"] is not self.chat:
                session["chat"].deleteLater()
        self.sessions.clear()
        self.team_reviews.clear()
        self.entries = []
        self.bound=self.host.project
        self.event_refs={}
        self.record_sources={}
        self.files.clear()
        self.ica_dirs.clear()
        self.refs.clear()
        self.history.clear()
        self.trace.clear()
        self.proposals.clear()
        self.undo.clear()
        self.pending.clear()
        self.edit.clear()
        self.chat.clear()
        self.review_links.clear()
        self.chat.hide()
        self.welcome.show()
        self.sync_refs()
        self.state=bridge.session_state(self.host)
        self.refresh()
        self.load_conversations()

    def current_snapshot(self):
        latest=bridge.session_state(self.host)
        latest["tables"]={**self.state["tables"],**latest["tables"]}
        for name, rid in self.event_refs.items():
            latest["tables"][name]=bridge.event_table(self.bound,self.bound.get_rec(rid)[1])
        self.state=latest

    def show_saved_parameters(self):
        if not self.bound:
            return self.warn("请先打开一个项目。")
        try:
            saved = bridge.saved_parameters(self.bound.json_path)
        except (OSError, ValueError, KeyError) as exc:
            return self.warn(exc)
        self.inspect(f"{self.bound.name} · 已保存参数", saved)

    def project_ref(self, folder, kind, name):
        if not self.bound or self.host.project is not self.bound or self.bound.folder!=folder:
            raise ValueError("引用来自其他项目，请重新拖入。")
        self.current_snapshot()
        if kind=="events":
            rec=self.bound.get_rec(name)[1]
            name=bridge.event_name(rec)
            self.state["tables"][name]=bridge.event_table(self.bound,rec)
            self.event_refs[name]=rec.id
            kind="table"
        elif kind in ("record","epochs"):
            if kind=="record":
                from ..core import reading
                rec=self.bound.get_rec(name)[1]
                data=reading.read_header(rec.source)
                title="记录摘要 · "+name
                self.record_sources[title] = rec.source
                details=[["采样率Hz",data.info["sfreq"]],["采样点",data.n_times],["条件",rec.condition],
                         ["状态",rec.status],["通道",", ".join(data.ch_names)]]
            else:
                import mne
                subj=self.bound.get(name)
                data=mne.read_epochs(self.bound.path(subj.epochs_file),preload=False,verbose=False)
                title="分段摘要 · "+name
                details=[["采样率Hz",data.info["sfreq"]],["分段数",len(data)],["通道",", ".join(data.ch_names)],
                         ["事件计数",json.dumps(subj.n_trials,ensure_ascii=False)]]
            if hasattr(data,"close"): data.close()
            self.state["tables"][title]=engine.valid_table(["项目","值"],details)
            kind,name="table",title
        self.refresh()
        self.attach((kind,name))

    def eventFilter(self, obj, event):
        if obj is self.thread_heading and event.type() == QEvent.Resize:
            self.update_thread_heading()
        if event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            mime = event.mimeData()
            if mime.hasFormat(MIME) or mime.hasUrls():
                if event.type()==QEvent.Drop:
                    if mime.hasFormat(MIME):
                        self.attach(tuple(json.loads(bytes(mime.data(MIME)))))
                    else:
                        for u in mime.urls():
                            if u.isLocalFile():
                                self.attach(("file",u.toLocalFile()))
                event.setDropAction(Qt.CopyAction)
                event.accept()
                return True
        return super().eventFilter(obj,event)

    def configure(self):
        dlg=QDialog(self)
        dlg.setWindowTitle("模型连接")
        form=QFormLayout(dlg)
        providers=QComboBox()
        providers.addItems(engine.PROVIDERS)
        providers.setCurrentText(self.provider)
        model, url, key = QLineEdit(), QLineEdit(), QLineEdit()
        key.setEchoMode(QLineEdit.Password)
        remember = QCheckBox("在这台电脑记住 API Key")
        forget = QPushButton("移除这个连接的密钥")
        remove_requested = False
        form.addRow("服务",providers)
        form.addRow("模型 ID",model)
        form.addRow("API 根地址",url)
        form.addRow("API Key",key)
        form.addRow("",remember)
        form.addRow("",forget)

        def refresh_key():
            nonlocal remove_requested
            remove_requested = False
            key.clear()
            name = providers.currentText()
            try:
                base = credentials.normalize_url(url.text())
            except ValueError:
                forget.setEnabled(False)
                remember.setChecked(True)
                key.setPlaceholderText("先填写服务地址，再输入密钥")
                return
            group = "credentials/" + credentials.credential_id(name, base)
            saved = self.prefs.value(group + "/saved", False, type=bool)
            temporary = bool(self.keys.get((name, base)))
            remember.setChecked(self.prefs.value(group + "/remember", True, type=bool))
            forget.setEnabled(saved or temporary)
            if saved:
                key.setPlaceholderText("已保存在系统凭据库；输入新密钥可替换")
            elif temporary:
                key.setPlaceholderText("本次已填写；输入新密钥可替换")
            else:
                default, _, env = engine.PROVIDERS[name]
                from_env = env and base == credentials.normalize_url(default) and env in os.environ
                key.setPlaceholderText("正在使用环境变量中的密钥" if from_env else "输入 API Key；本地服务可留空")

        def remove_key():
            nonlocal remove_requested
            remove_requested = True
            key.clear()
            key.setPlaceholderText("确认后移除；也可以输入新的 API Key")
            forget.setEnabled(False)

        def load(name):
            default_url, default_model, _ = engine.PROVIDERS[name]
            url.setText(self.prefs.value(name+"/url",default_url))
            url.setReadOnly(name not in ("自定义兼容服务","通义千问"))
            model.setText(self.prefs.value(name+"/model",default_model))
            refresh_key()
        url.textChanged.connect(refresh_key)
        forget.clicked.connect(remove_key)
        providers.currentTextChanged.connect(load)
        load(self.provider)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        dlg.resize(510,240)
        while dlg.exec():
            name = providers.currentText()
            try:
                base = credentials.normalize_url(url.text())
                if not model.text().strip():
                    raise ValueError("请填写模型 ID。")
                self._save_connection_key(name, base, key.text().strip(), remember.isChecked(), remove_requested)
            except ValueError as exc:
                self.warn(exc)
                continue
            except credentials.VaultError as exc:
                self.warn(f"{exc} 请检查系统凭据库。首次保存时也可以取消勾选，仅在本次使用。")
                continue
            self.provider=name
            self.prefs.setValue("provider",name)
            self.prefs.setValue(name+"/url",base)
            self.prefs.setValue(name+"/model",model.text().strip())
            self.prefs.sync()
            self.models_button.setText(name)
            return True
        return False

    def _save_connection_key(self, provider, base, typed, remember, forget):
        slot = (provider, base)
        group = "credentials/" + credentials.credential_id(provider, base)
        saved = self.prefs.value(group + "/saved", False, type=bool)
        value = typed or ("" if forget else self.keys.get(slot, ""))
        if remember and value:
            credentials.write_key(provider, base, value)
            saved = True
        elif saved and (forget or not remember):
            if not forget and not value:
                value = credentials.read_key(provider, base)
            credentials.delete_key(provider, base)
            saved = False
        if not remember and value:
            self.keys[slot] = value
        else:
            self.keys.pop(slot, None)
        self.prefs.setValue(group + "/remember", remember)
        self.prefs.setValue(group + "/saved", saved)

    def connection(self, provider=None):
        provider = provider or self.provider
        url, model, env = engine.PROVIDERS[provider]
        base = credentials.normalize_url(self.prefs.value(provider+"/url",url))
        group = "credentials/" + credentials.credential_id(provider, base)
        key = self.keys.get((provider, base), "")
        if not key and self.prefs.value(group + "/saved", False, type=bool):
            key = credentials.read_key(provider, base)
        if not key and env and base == credentials.normalize_url(url):
            key = os.environ.get(env, "")
        return key,provider,self.prefs.value(provider+"/model",model),base

    def sync_refs(self):
        self.chat_changed()
        self.attachment_label.setText(f"{len(self.refs)} 个引用")
        metrics = self.attachment_label.fontMetrics()
        self.attachment_label.setToolTip("\n".join(metrics.elidedText(name, Qt.ElideMiddle, 320)
                                                   for _, name in self.refs[:5]))
        self.image_button.setVisible(any(f["kind"] == "图片预览" for f in self.files.values()))
        self.attachbar.setVisible(bool(self.refs))
        self.referenced.clear()
        for kind, name in self.refs:
            self.item(self.referenced, name, (kind, name))
        self.edit.setFocus()

    def show_references(self):
        self.library.setCurrentWidget(self.referenced)
        self.inspector.files.setCurrentIndex(0)
        self.open_inspector(0)

    def ref_content(self, kind, name):
        if kind == "attachment":
            return self.files[name]
        if kind == "table":
            return self.state["tables"][name]
        if kind == "step":
            return self.step(name)
        if kind == "flow":
            return [s["name"] for s in self.state["flow"]]
        raise ValueError("这个引用已无法打开。")

    def open_reference(self, kind, name, content=None):
        try:
            if content is None:
                content = self.ref_content(kind, name)
            if kind == "attachment":
                self.inspector.attachment(name, content)
            elif kind == "table":
                if name in self.record_sources:
                    path = Path(self.record_sources[name])
                    self.inspector.record(path.name, path, content)
                else:
                    self.inspector.show_content(name, table_view(content))
            else:
                self.inspector.show_content(name, self.text_view(display(content)))
        except Exception as exc:
            self.inspector.show_content(name, self.text_view(f"无法打开此引用：{exc}"))

    def turn_cards(self):
        captured = []
        for kind, name in self.refs:
            try:
                data = self.ref_content(kind, name)
            except (KeyError, ValueError, StopIteration):
                continue
            captured.append((kind, name, data))
        if captured:
            self.remember_references([(kind, name) for kind, name, data in captured])
            card = QFrame()
            card.setObjectName("ChatReferences")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(11, 7, 11, 7)
            layout.setSpacing(3)
            caption = QLabel(f"本轮引用 · {len(captured)}")
            caption.setObjectName("ReferencesCaption")
            layout.addWidget(caption)
            def show_all():
                files = QListWidget()
                for idx, (_, name, _) in enumerate(captured):
                    self.item(files, name, idx)
                files.itemClicked.connect(lambda item: self.open_reference(*captured[item.data(USER)]))
                self.inspector.show_content("本轮引用", files)
            for kind, name, data in captured[:2]:
                kind_label = {"flow":"流程", "step":"步骤", "attachment":"文件", "table":"工作表"}[kind]
                title = f"脑电文件　{Path(self.record_sources[name]).name}" if kind=="table" and name in self.record_sources else f"{kind_label}　{name}"
                link = ElidedButton(title)
                link.setAccessibleName(title)
                link.setIcon(icon({"flow":"mdi6.source-branch", "step":"mdi6.tune",
                                   "attachment":"mdi6.paperclip", "table":"mdi6.table"}[kind]))
                link.clicked.connect(lambda _=False,k=kind,n=name,d=data: self.open_reference(k,n,d))
                link.setToolTip(name)
                layout.addWidget(link)
                path = self.record_sources.get(name) if kind=="table" else None
                if kind=="attachment" and data.get("path"):
                    from ..core.reading import RAW_EXTS
                    if str(data["path"]).lower().endswith(tuple(RAW_EXTS)):
                        path = data["path"]
                if path:
                    layout.addWidget(ReferenceWave(path))
            if len(captured)>2:
                layout.addWidget(button(f"查看全部 {len(captured)} 个引用", show_all))
            self.chat.rows.insertWidget(self.chat.rows.count()-1, card)

    def open_review(self):
        if self.proposals:
            self.open_inspector(2)
        else:
            self.say(APP_NAME, "这次的建议已经处理好了。")

    @staticmethod
    def heading(text):
        w = QLabel(text)
        w.setObjectName("heading")
        return w

    @staticmethod
    def item(widget, text, ref):
        it = QListWidgetItem(text)
        it.setData(USER, ref)
        widget.addItem(it)

    def step(self, name):
        return next(s for s in self.state["flow"] if s["name"] == name)

    def refresh(self):
        self.flow.setDragDropMode(QAbstractItemView.DragOnly if self.bound else QAbstractItemView.InternalMove)
        self.flow.clear()
        self.tables.clear()
        for s in self.state["flow"]:
            self.item(self.flow, s["name"], ("step", s["name"]))
        for name in self.state["tables"]:
            self.item(self.tables, name, ("table", name))
        self.tables.setCurrentRow(0)

    def save(self, state):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        data = json.dumps(state, ensure_ascii=False, allow_nan=False).encode()
        f = QSaveFile(str(self.path))
        if not f.open(QIODevice.WriteOnly) or f.write(data) != len(data) or not f.commit():
            raise OSError(f.errorString())

    def commit(self, state):
        if self.bound:
            self.state=state
            self.refresh()
            return
        self.save(state)
        self.undo = (self.undo + [self.state])[-8:]
        self.state = state
        self.refresh()

    def moved(self, *_):
        if self.bound:
            self.refresh()
            return
        names = [self.flow.item(i).text() for i in range(self.flow.count())]
        state = dict(self.state, flow=[self.step(n) for n in names])
        try:
            self.save(state)
            self.undo = (self.undo + [self.state])[-8:]
            self.state = state
        except Exception as e:
            self.refresh()
            self.warn(e)

    def warn(self, e):
        QMessageBox.warning(self, "流程工作台", str(e))

    def attach(self, ref):
        if ref[0] == "project":
            try: self.project_ref(*ref[1:])
            except Exception as exc: self.warn(exc)
            return
        if ref[0] == "file":
            self.add_file(ref[1])
        elif ref not in self.refs:
            self.refs.append(ref)
            self.sync_refs()

    def clear_refs(self):
        self.refs.clear()
        self.files.clear()
        self.ica_dirs.clear()
        self.sync_refs()

    def _blank_entry(self):
        cid = new_id()
        self.catalog[cid] = dict(id=cid, title="新对话", deleted=False, revision=0)
        return cid

    def load_conversations(self):
        folder = self.bound.folder if self.bound else None
        self.store = ConversationStore(folder) if folder else None
        self.chat_dirty = False
        self.catalog = {}
        selected = None
        try:
            if self.store:
                self.catalog, selected = self.store.catalog()
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.warn(f"项目对话历史未能读取：{exc}")
        active = [cid for cid, row in self.catalog.items() if not row["deleted"]]
        self.session_id = selected if selected in active else active[-1] if active else self._blank_entry()
        self.sync_titles()
        self.show_conversation()
        self.thread_library.reset()
        self._restore_saved()
        self.loading_chat = False
        self.chat_dirty = False

    def _restore_saved(self):
        entry = self.catalog[self.session_id]
        if not self.store or not entry["revision"]:
            return
        try:
            saved = self.store.read(self.session_id)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.warn(f"无法恢复对话：{exc}")
            return
        self.entries = saved.get("entries", [])
        self.history = saved.get("history", [])
        self.edit.setPlainText(saved.get("draft", ""))
        for event, technical in self._history_for_display(self.entries):
            if event["kind"] == "message":
                who = APP_NAME if event["who"] == "BIAP" else event["who"]
                self.chat.message(who, event["text"], markdown=who in engine.PROVIDERS or who == "协作助手")
            elif event["kind"] == "tools":
                self.chat.restored_activity(event["lines"])
            elif event["kind"] == "diagnostic":
                self.chat.diagnostic(event, technical)
            elif event["kind"] == "refs":
                self.chat.message("本轮引用", " · ".join(event["names"]))
        if saved.get("pending"):
            self.chat.message("修改预览", "上次还有未采用的建议。请根据当前项目重新生成预览。")
        # Attachments and tool capabilities need a new explicit reference after reopening.
        missing = []
        steps = {step["name"] for step in self.state["flow"]}
        for kind, name in saved.get("refs", []):
            if kind == "flow" or (kind == "step" and name in steps) or (kind == "table" and name in self.state["tables"]):
                self.refs.append((kind, name))
            else:
                missing.append(name)
        if missing:
            self.chat.message("上次引用", "、".join(missing) + "。若要继续使用，请重新引用当前文件。")
        self.sync_refs()
        self.chat.setVisible(bool(self.entries or missing or saved.get("pending")))
        self.welcome.setVisible(self.chat.isHidden())

    @staticmethod
    def _history_for_display(entries):
        """Render diagnostics from older releases without rewriting the saved transcript."""
        from ..core.error_explanation import classify
        authors = {"请求失败", "错误解析 · 本地", *(name + " · 错误解析" for name in engine.PROVIDERS)}
        pos = 0
        while pos < len(entries):
            event = entries[pos]
            pos += 1
            if event.get("kind") != "message" or event.get("who") not in authors:
                yield event, ""
                continue
            messages = [event]
            while pos < len(entries):
                next_event = entries[pos]
                who = next_event.get("who")
                if next_event.get("kind") != "message" or who not in authors or who == "请求失败":
                    break
                messages.append(next_event)
                pos += 1
            text = "\n\n".join(m["who"] + "\n" + m["text"] for m in messages)
            stage = "模型请求" if event["who"] == "请求失败" else "助手操作"
            issue = classify(stage, text)
            yield dict(kind="diagnostic", stage="上次" + stage, symptom=issue.symptom, action=issue.next_step), text

    def record_diagnostic(self, issue, technical):
        self.welcome.hide()
        self.chat.show()
        event = dict(kind="diagnostic", stage=issue.stage, symptom=issue.symptom, action=issue.next_step)
        self.entries.append(event)
        update = self.chat.diagnostic(event, safe_text(technical, self.keys.values())[:2000])
        self.chat_changed()
        def received(note):
            event["model_note"] = note
            update(note)
            self.chat_changed()
        return received

    def chat_changed(self):
        if self.loading_chat:
            return
        self.chat_dirty = True
        self.save_timer.start()

    def remember_references(self, refs):
        names = [name for _, name in refs]
        if names:
            self.entries.append({"kind": "refs", "names": names})
            self.chat_changed()

    def flush_conversation(self):
        self.save_timer.stop()
        if self.loading_chat or not self.chat_dirty:
            return True
        if self.store:
            entry = self.catalog[self.session_id]
            def clean(value):
                return safe_text(value, self.keys.values())
            # Persist conversational text and compact receipts only. Never serialize worker
            # requests, tool payloads, raw attachment contents, keys or executable previews.
            transcript = [{k: clean(v) if isinstance(v, str) else [clean(s) for s in v]
                           for k, v in event.items()} for event in self.entries]
            payload = dict(entries=transcript, history=[{"role": m["role"], "content": clean(m["content"])}
                           for m in self.history if isinstance(m.get("content"), str)],
                           draft=clean(self.edit.toPlainText()), pending=len(self.proposals),
                           refs=[[kind, clean(name)] for kind, name in self.refs])
            try:
                entry["title"] = clean(entry["title"])
                self.store.save(entry, payload)
            except (ValueError, sqlite3.Error, OSError) as exc:
                message = f"对话历史未保存：{exc}"
                self.history_button.setToolTip(message)
                (self.host or self).statusBar().showMessage(message)
                return False
        self.chat_dirty = False
        return True

    def finish_conversation(self):
        if self.flush_conversation():
            return True
        discard = QMessageBox.question(self, "对话未保存", self.history_button.toolTip() + "。放弃未保存的聊天内容吗？",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return discard == QMessageBox.Yes

    def sync_titles(self):
        with QSignalBlocker(self.threads):
            self.threads.clear()
            for cid, entry in self.catalog.items():
                if not entry["deleted"]:
                    self.threads.addItem(entry["title"], cid)
            self.threads.setCurrentIndex(self.threads.findData(self.session_id))
        self.history_button.setToolTip("管理对话 · " + self.catalog[self.session_id]["title"])
        self.update_thread_heading()

    def update_thread_heading(self):
        name = self.catalog.get(self.session_id, {}).get("title", "新对话")
        title = "AI 助手" if name == "新对话" else name
        label = self.thread_heading
        label.setToolTip(title)
        label.setText(label.fontMetrics().elidedText(title, Qt.ElideRight, max(1, label.width())))

    def show_thread_history(self):
        self.thread_library.reset()
        self.chat_views.setCurrentWidget(self.thread_library)

    def show_conversation(self):
        self.chat_views.setCurrentWidget(self.splitter)

    def open_conversation(self, cid):
        if cid == self.session_id:
            self.show_conversation()
        else:
            self.threads.setCurrentIndex(self.threads.findData(cid))

    def rename_conversation(self, cid, name):
        name = safe_text(name.strip()[:120], self.keys.values())
        if not name or not self._change_entry(cid, title=name):
            return False
        self.sync_titles()
        return True

    def _change_entry(self, cid, *, title=None, deleted=None, permanent=False):
        entry = self.catalog[cid]
        if cid == self.session_id and not self.flush_conversation():
            return False
        try:
            if permanent:
                if not entry["deleted"]:
                    return False
                if self.store and entry["revision"]:
                    self.store.purge(entry)
                del self.catalog[cid]
                return True
            title = title if title is not None else entry["title"]
            deleted = bool(entry["deleted"] if deleted is None else deleted)
            if self.store:
                if not entry["revision"]:
                    self.store.save(entry, {})
                self.store.change(entry, title, deleted)
            else:
                entry.update(title=title, deleted=deleted)
            return True
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.warn(f"无法更新对话：{exc}")
            return False

    def delete_conversation(self, cid, permanent=False):
        if cid == self.session_id and self.worker and self.worker.isRunning():
            self.warn("请等本轮请求结束后再删除当前对话。")
            return False
        if not self._change_entry(cid, deleted=True, permanent=permanent):
            return False
        if cid == self.session_id:
            next_id = next((k for k in reversed(self.catalog) if not self.catalog[k]["deleted"]), None)
            if next_id is None:
                next_id = self._blank_entry()
                self.threads.addItem("新对话", next_id)
            self.open_conversation(next_id)
        if permanent:
            cached = self.sessions.pop(cid, None)
            if cached:
                cached["chat"].deleteLater()
        self.sync_titles()
        return True

    def restore_conversation(self, cid):
        if not self._change_entry(cid, deleted=False):
            return False
        self.sync_titles()
        return True

    def reset_chat(self):
        if self.worker and self.worker.isRunning():
            return self.warn("请等本轮请求结束。")
        self.error_guide.invalidate()
        self.previous_workflow = None
        self.forget_team_continuation()
        self.toggle_library(False)
        self.team_reviews.clear()
        self.stop_desktop()
        self.history.clear()
        self.chat.clear()
        self.entries.clear()
        self.chat_changed()
        self.review_links.clear()
        self.chat.hide()
        self.welcome.show()
        self.close_inspector()
        self.trace.clear()
        self.clear_refs()
        self.edit.clear()
        self.proposals.clear()
        self.pending.clear()
        self.preview(-1)

    def new_conversation(self):
        if self.worker and self.worker.isRunning():
            return self.warn("当前对话仍在执行，结束后可新建对话。")
        if not self.flush_conversation():
            return
        current = self.catalog[self.session_id]
        if not current["revision"] and not self.entries and not self.edit.toPlainText() and not self.refs:
            self.show_conversation()
            self.edit.setFocus()
            return
        cid = self._blank_entry()
        self.threads.addItem("新对话", cid)
        self.threads.setCurrentIndex(self.threads.findData(cid))

    def switch_conversation(self, index):
        if index < 0 or self.session_id == self.threads.itemData(index):
            return
        if self.worker and self.worker.isRunning():
            with QSignalBlocker(self.threads):
                self.threads.setCurrentIndex(self.threads.findData(self.session_id))
            return self.warn("当前对话仍在执行，结束后可切换。")
        if not self.flush_conversation():
            with QSignalBlocker(self.threads):
                self.threads.setCurrentIndex(self.threads.findData(self.session_id))
            return
        self.loading_chat = True
        self.stop_desktop()
        self.forget_team_continuation()
        self.close_inspector()
        fields = ("chat", "entries", "event_refs", "record_sources", "refs", "files", "ica_dirs", "history", "trace", "proposals", "team_reviews",
                  "review_links", "previous_workflow", "undo")
        archive = {name: getattr(self, name) for name in fields}
        archive.update(draft=self.edit.toPlainText(), visible=not self.chat.isHidden(),
                       checked=[self.pending.item(i).checkState() for i in range(self.pending.count())])
        self.sessions[self.session_id] = archive
        self.error_guide.invalidate()
        self.session_id = self.threads.itemData(index)
        self.message_layout.removeWidget(self.chat)
        self.chat.hide()
        self.chat.setParent(self)
        old = self.sessions.get(self.session_id)
        if old:
            for name in fields:
                setattr(self, name, old[name])
        else:
            self.chat = ChatTranscript()
            self.chat.viewport().setAcceptDrops(True)
            self.chat.viewport().installEventFilter(self)
            self.refs, self.ica_dirs, self.history, self.trace = [], [], [], []
            self.files, self.proposals, self.review_links, self.undo = {}, [], [], []
            self.team_reviews = {}
            self.entries, self.event_refs, self.record_sources = [], {}, {}
            self.previous_workflow = None
        self.message_layout.insertWidget(self.message_layout.indexOf(self.welcome)+1, self.chat, 3)
        self.chat.setVisible(bool(old and old["visible"]))
        self.welcome.setVisible(self.chat.isHidden())
        self.edit.setPlainText(old["draft"] if old else "")
        with QSignalBlocker(self.pending):
            self.pending.clear()
            for i, p in enumerate(self.proposals):
                item = QListWidgetItem(p["title"])
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(old["checked"][i])
                self.pending.addItem(item)
        self.pending.setCurrentRow(0 if self.proposals else -1)
        self.preview(self.pending.currentRow())
        self.sync_refs()
        if not old:
            self._restore_saved()
        self.update_thread_heading()
        self.show_conversation()
        self.loading_chat = False
        if self.store:
            try:
                self.store.select(self.session_id)
            except (sqlite3.Error, OSError) as exc:
                self.warn(f"下次打开时可能无法恢复当前选项：{exc}")

    def choose_files(self):
        paths,_=QFileDialog.getOpenFileNames(self,"添加聊天附件","","所有文件 (*)")
        for path in paths:
            self.add_file(path)

    def add_file(self, path):
        if Path(path).suffix.lower() in bridge.TABULAR:
            self.import_table(path=path)
            return
        self.add_attachment(path)

    def add_attachment(self,path):
        try:
            info=attachments.inspect_file(path)
            name=info["name"]
            n=1
            while name in self.files and self.files[name]["path"]!=info["path"]:
                n+=1
                name=f"{info['name']} ({n})"
            self.files[name]=info
            self.attach(("attachment",name))
            self.sync_refs()
            return name
        except (OSError,ValueError) as exc:
            self.warn(exc)

    def show_images(self):
        images = {name: item for name, item in self.files.items() if item["kind"] == "图片预览"}
        if not images:
            return
        project = self.bound
        page = self.host.pages["预处理"] if self.host and project else None
        original, draft = {}, {}
        can_confirm = False
        dlg = QDialog(self)
        dlg.setWindowTitle("本轮图片")
        layout = QVBoxLayout(dlg)
        picker = QComboBox()
        picker.addItems(images.keys())
        label = ReviewImage()
        label.setObjectName("icaImage")
        label.setAlignment(Qt.AlignCenter)
        check = QCheckBox()
        check.setObjectName("icaExclude")
        status = QLabel()
        status.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        save = buttons.addButton("保存 ICA 标记", QDialogButtonBox.AcceptRole)
        save.setObjectName("saveIcaMarks")
        save.setVisible(any("ica" in image for image in images.values()))
        buttons.rejected.connect(dlg.reject)

        def marks(item):
            if not page or self.bound is not project or self.host.project is not project:
                raise ValueError("项目已切换，请在当前记录重新生成成分图。")
            _, rec = page.check_fit(item["fit"])
            if rec.id != item["record"]:
                raise ValueError("图片与当前记录不匹配，请重新生成成分图。")
            return page.marked_components()

        def update_save():
            modified = draft != original
            save.setEnabled(modified or can_confirm)
            save.setText("确认当前 ICA 清单" if can_confirm and not modified else "保存 ICA 标记")

        def edited(value):
            name = picker.currentText()
            if name in original:
                draft[name] = value
            update_save()

        def show(name):
            nonlocal can_confirm
            can_confirm = False
            info = images[name]
            pix = QPixmap(info["path"])
            if pix.isNull():
                label.setText("图片预览不可用")
            else:
                screen = dlg.screen().availableGeometry()
                label.setPixmap(pix.scaled(int(screen.width()*.72), int(screen.height()*.62),
                                           Qt.KeepAspectRatio, Qt.SmoothTransformation))
            item = info.get("ica")
            check.setVisible(bool(item))
            status.setVisible(bool(item))
            check.setEnabled(False)
            label.unsetCursor()
            if item:
                check.setText(f"标记排除 IC-{item['component']:03d}")
                try:
                    current = marks(item)
                    original.setdefault(name, item["component"] in current)
                    draft.setdefault(name, original[name])
                    check.setChecked(draft[name])
                    check.setEnabled(not pix.isNull())
                    if not pix.isNull():
                        label.setCursor(Qt.PointingHandCursor)
                    status.setText(f"{item['record']} · 点击图片可切换标记。保存后，重新处理这条记录即可应用。")
                    record = project.get_rec(item["record"])[1]
                    can_confirm = not pix.isNull() and (not record.ica_manual or record.reviewed_ica != page.fit_identity)
                    if can_confirm:
                        listing = "、".join(f"IC-{idx:03d}" for idx in sorted(current)) or "无"
                        status.setText(status.text() + f" 当前整条记录的排除清单：{listing}。")
                except ValueError as exc:
                    check.setChecked(False)
                    status.setText(str(exc))
            update_save()

        def commit():
            changed = [name for name in draft if draft[name] != original[name]]
            if not changed:
                if not can_confirm:
                    return
                changed = [picker.currentText()]
            try:
                first = images[changed[0]]["ica"]
                current = marks(first)
                wanted = current.copy()
                for name in changed:
                    item = images[name]["ica"]
                    idx = item["component"]
                    if (item["fit"], item["record"]) != (first["fit"], first["record"]):
                        raise ValueError("图片来自不同的分解，请在当前记录重新生成成分图。")
                    if (idx in current) != original[name]:
                        raise ValueError(f"IC-{idx:03d} 的标记已经变化，请重新打开图片核对。")
                    if draft[name]:
                        wanted.add(idx)
                    else:
                        wanted.discard(idx)
                page.set_component_marks(first["fit"], wanted)
                stored = bridge.saved_record_ica(project.json_path, first["record"])
            except (ValueError, RuntimeError, KeyError, OSError) as exc:
                status.show()
                status.setText(str(exc))
                return
            ids = "、".join(f"IC-{idx:03d}" for idx in stored["排除成分"]) or "无"
            next_step = "重新处理这条记录后生效" if stored["启用ICA"] else "启用 ICA 并重新处理这条记录后生效"
            message = f"{first['record']} · 已保存的 ICA 排除清单：{ids}。{next_step}。"
            self.say("当前项目", message)
            self.history.append({"role":"user", "content":message})
            dlg.accept()

        layout.addWidget(picker)
        layout.addWidget(label, 1)
        layout.addWidget(check)
        layout.addWidget(status)
        layout.addWidget(buttons)
        label.clicked.connect(lambda: check.click() if not check.isHidden() and check.isEnabled() else None)
        check.clicked.connect(edited)
        save.clicked.connect(commit)
        picker.currentTextChanged.connect(show)
        show(picker.currentText())
        dlg.exec()

    def add_ica_images(self, record, token, picks, paths, folder, marked):
        # Keep the temporary images alive while the composer or a sending worker references them.
        self.ica_dirs.append(folder)
        for name, info in list(self.files.items()):
            old = info.get("ica")
            if old and (old["fit"] != token or old["component"] in picks):
                if ("attachment", name) in self.refs:
                    self.refs.remove(("attachment", name))
                del self.files[name]
        for i, path in zip(picks, paths):
            name = self.add_attachment(path)
            if name:
                self.files[name]["ica"] = dict(record=record, fit=token, component=i, excluded=i in marked)
        if not self.edit.toPlainText().strip():
            self.edit.setPlainText("看看这些 ICA 成分。请按编号结合地形、波形和频谱说明可能的伪迹和依据。拿不准的留给我复核，有充分依据且需要更改标记的建议放进预览。")
        self.sync_refs()

    def import_table(self, checked=False, path=None):
        if not path:
            path = QFileDialog.getOpenFileName(self, "选择工作表", "", "表格及文档 (*.csv *.tsv *.xlsx *.xls *.txt *.md *.json *.docx *.pdf)")[0]
        if not path:
            return
        try:
            from itertools import islice
            from datetime import date, time
            path = Path(path)
            if path.suffix.lower() == ".xlsx":
                from openpyxl import load_workbook
                book = load_workbook(path, read_only=True, data_only=True)
                try:
                    sheet, ok = QInputDialog.getItem(self, "选择工作表", "工作表", book.sheetnames, 0, False)
                    if not ok:
                        return
                    values = book[sheet].values
                    cols = [str(v) if v is not None else "" for v in next(values)]
                    rows = [[v.isoformat() if isinstance(v,(date,time)) else v for v in row]
                            for row in islice(values,engine.MAX_ROWS+1)]
                finally:
                    book.close()
                name = path.stem+" · "+sheet
            elif path.suffix.lower() == ".xls":
                import xlrd
                book = xlrd.open_workbook(path, on_demand=True)
                try:
                    sheet, ok = QInputDialog.getItem(self, "选择工作表", "工作表", book.sheet_names(), 0, False)
                    if not ok:
                        return
                    tab = book.sheet_by_name(sheet)
                    cols = list(map(str,tab.row_values(0)))
                    rows = [tab.row_values(i) for i in range(1,min(tab.nrows, engine.MAX_ROWS+2))]
                finally:
                    book.release_resources()
                name = path.stem+" · "+sheet
            elif path.suffix.lower() in (".csv",".tsv"):
                for enc in ("utf-8-sig","gb18030"):
                    try:
                        with path.open(encoding=enc,newline="") as f:
                            reader=csv.reader(f,delimiter="\t" if path.suffix.lower()==".tsv" else ",")
                            cols=next(reader)
                            rows=list(islice(reader,engine.MAX_ROWS+1))
                        break
                    except UnicodeDecodeError:
                        if enc=="gb18030": raise
                if any(len(row)!=len(cols) for row in rows):
                    raise ValueError("列数不一致，请检查文件的分隔符")
                name=path.stem
            else:
                self.add_attachment(path)
                return
            base=name
            i=1
            while name in self.state["tables"] or (self.bound and any(name==bridge.event_name(r) for _,r in self.bound.recordings())):
                i+=1
                name=f"{base} ({i})"
            table=engine.valid_table(cols,rows)
            self.commit(dict(self.state,tables={**self.state["tables"], name:table}))
            self.attach(("table",name))
            self.tables.setCurrentRow(list(self.state["tables"]).index(name))
        except Exception as e:
            if QMessageBox.question(self,"表格无法导入",f"{e}。仍作为普通附件加入吗？")==QMessageBox.Yes:
                self.add_attachment(path)

    def export_table(self):
        it=self.tables.currentItem()
        if not it: return
        path=QFileDialog.getSaveFileName(self,"导出工作副本",it.text()+"-副本.csv","CSV (*.csv)")[0]
        if path:
            try:
                import io
                t=self.state["tables"][it.text()]
                stream=io.StringIO(newline="")
                writer=csv.writer(stream)
                writer.writerow(t["columns"])
                writer.writerows(t["rows"])
                data=stream.getvalue().encode("utf-8-sig")
                f=QSaveFile(path)
                if not f.open(QIODevice.WriteOnly) or f.write(data)!=len(data) or not f.commit():
                    raise OSError(f.errorString())
            except Exception as e: self.warn(e)

    @staticmethod
    def text_view(text):
        w=QPlainTextEdit(text)
        w.setReadOnly(True)
        return w

    def inspect(self,title,obj,table=False):
        self.inspector.show_content(title, table_view(obj) if table else self.text_view(display(obj)))

    def say(self,who,text):
        self.welcome.hide()
        self.chat.show()
        self.chat.message(who, text, markdown=who in engine.PROVIDERS or who == "协作助手")
        self.entries.append(dict(kind="message", who=who, text=text))
        if who == "你":
            index = self.threads.currentIndex()
            if self.threads.itemText(index) == "新对话":
                title = safe_text(" ".join(text.split()), self.keys.values())[:20] or "对话"
                self.threads.setItemText(index, title)
                self.catalog[self.session_id]["title"] = title
                self.update_thread_heading()
        self.chat_changed()

    def submit(self, checked=False, *, continuation=None):
        q = continuation["question"] if continuation else self.edit.toPlainText().strip()
        if not q or not self.send.isEnabled(): return
        if continuation is None and self.team_continuation and engine.requested_workflow_resume(q):
            pending = self.team_continuation
            if pending.get("epoch_action"):
                self.warn("请先选择本次要使用的分段来源。可以打开预处理，也可以在有分段时点击「使用已有分段继续」。")
                return
            if self.continue_team(pending):
                self.edit.clear()
            return
        team_mode = bool(self.host and self.team_mode.currentData() == "team")
        if team_mode and not self.bound:
            return self.warn("请先打开项目并选中一条记录，再启动多智能体协作。")
        checkpoint = None
        if self.previous_workflow and q.rstrip("。！!") in ("停止任务", "停止工作流", "取消任务", "不继续了"):
            self.previous_workflow.cancel()
            self.edit.clear()
            self.say("你", q)
            self.say("工作窗口", "已停止上次任务。")
            return
        if self.bound and self.previous_workflow and engine.requested_workflow_resume(q):
            try:
                checkpoint = self.previous_workflow.continuation()
            except (KeyError, ValueError, OSError) as exc:
                self.edit.clear()
                self.say("你", q)
                self.say("工作窗口", str(exc))
                return
        try:
            connection = self.connection()
            if team_mode or continuation:
                from . import agent_team_models
                team_connections = agent_team_models.connections(self, connection)
                connection = team_connections["team_coordinator"]
            else:
                key_optional = (self.provider == "自定义兼容服务"
                                and ((self.provider, connection[3]) in self.keys
                                     or self.prefs.contains(self.provider+"/model")))
                if not connection[0] and not key_optional:
                    if not self.configure():
                        return
                    connection = self.connection()
        except (credentials.VaultError, ValueError) as exc:
            return self.warn(f"{exc} 请在「模型连接」中检查这个服务。")
        if not connection[0] and connection[1] != "自定义兼容服务":
            return self.warn("请在模型连接里填写该服务的 API Key。")
        bound = self.bound
        if bound:
            try: self.current_snapshot()
            except Exception as exc: return self.warn(exc)
        provider = connection[1]
        state=deepcopy(self.state)
        if self.desktop and not (team_mode or continuation):
            if self.desktop.connection != connection[1:]:
                self.stop_desktop()
                return self.warn("模型连接已更改，请重新选择要授权的窗口。")
            state["desktop"] = self.desktop
        state["attachments"]=deepcopy(self.files)
        if bound:
            state["read_saved"] = partial(bridge.saved_parameters, bound.json_path)
            state["read_record_ica"] = partial(bridge.saved_record_ica, bound.json_path)
            state["local_records"] = deepcopy({rec.id: (subject, rec) for subject, rec in bound.recordings()})
            state["local_pipeline"] = deepcopy(bound.pipeline)
            state["quality_threshold"] = self.host.pages["预处理"].segment_limit.value()
        for info in state["attachments"].values():
            item = info.get("ica")
            if item and bound:
                try:
                    page = self.host.pages["预处理"]
                    page.check_fit(item["fit"])
                    item["excluded"] = item["component"] in page.marked_components()
                except ValueError as exc:
                    self.edit.setPlainText(q)
                    return self.warn(exc)
        args=(state,list(self.refs),list(self.history),q,*connection)
        worker=Worker(args)
        if self.host is not None:
            from .workspace_controls import WorkWindow
            from .main_window import NAV_TEXT
            worker.workspace = WorkWindow(self)
            page, rid, scope = worker.workspace.location()
            state["window_context"] = {"页面":page, "当前记录":rid, "分析范围":scope,
                                       "可打开页面":{key:NAV_TEXT.get(key, key) for key in self.host.pages}}
            state["work_window"] = worker.work_window
            worker.workspace_requested.connect(self.dispatch_workspace)
        if team_mode or continuation:
            from . import agent_team_bridge, agent_team_panel
            try:
                if continuation:
                    gate = continuation["gate"]
                    gate.validate(self)
                    worker.team_resume_summary = continuation["summary"]
                else:
                    gate = agent_team_bridge.capture(self, state, list(self.refs), q)
                    worker.team_connections = team_connections
                worker.team_capture = gate
                worker.team_execution = agent_team_panel.execution_requested(q, self.refs)
                worker.team_validating.connect(self.validate_team)
            except (ValueError, KeyError, OSError, credentials.VaultError) as exc:
                return self.warn(str(exc))
        self.forget_team_continuation()
        self.toggle_library(False)
        if not continuation:
            self.edit.clear()
        self.say("你", "按当前已保存的选择继续原任务" if continuation else q)
        if continuation and continuation.get("epoch_action"):
            self.say("工作窗口", "已选择使用已有分段。本次分析使用这份分段创建时的 ICA 标记。")
        self.turn_cards()
        if bound:
            records = state["local_records"]
            state["read_events"] = lambda rid: bridge.event_table(bound, records[rid][1])
            state["show_parameters"] = worker.request_view
            from .record_workflow import RecordWorkflow, current_record
            if checkpoint:
                self.workflow = self.previous_workflow
                state["workflow_resume"] = checkpoint
                self.workflow_bar.show()
                self.say("工作窗口", f"继续 {self.workflow.rid} · 下一步是{checkpoint['下一步']}。")
            else:
                self.workflow = RecordWorkflow(self, current_record(self.host), q)
                if continuation and continuation.get("epoch_action"):
                    self.workflow.use_reviewed_epochs(continuation["gate"])
                if engine.requested_record_run(q) or engine.requested_single_step(q, self.refs):
                    self.previous_workflow = None
            if self.workflow.ref_records:
                state["window_context"]["任务引用记录"] = sorted(self.workflow.ref_records)
            state["workflow_call"] = worker.workflow_call
            worker.workflow_requested.connect(self.dispatch_workflow)
            worker.view_requested.connect(self.open_parameter_view)
        worker.image_dirs = list(self.ica_dirs)
        self.worker=worker
        self.send.setEnabled(False)
        if self.host:
            self.team_mode.setEnabled(False)
            self.cancel_team.setEnabled(True)
            self.cancel_team.setVisible(worker.team_capture is not None)
        worker.bound = bound
        worker.question = q
        worker.provider = provider
        worker.activity = self.chat.add_activity()
        worker.progress.connect(self.on_tool_progress)
        worker.result.connect(self.on_answer)
        worker.error.connect(self.on_request_error)
        worker.finished.connect(self.finished)
        worker.start()

    def stop_team(self):
        worker = self.worker
        if worker and worker.isRunning() and worker.team_capture is not None:
            worker.requestInterruption()
            if self.workflow:
                self.workflow.cancel()
            self.cancel_team.setEnabled(False)

    def validate_team(self, request):
        reply, = request
        worker = self.sender()
        try:
            if worker is not self.worker or worker.bound is not self.bound or worker.isInterruptionRequested():
                raise ValueError("协作已停止或项目已切换。")
            worker.team_capture.validate(self)
            reply.put(True)
        except Exception as exc:
            reply.put(exc)

    def forget_team_continuation(self):
        if self.team_continuation is not None:
            self.team_continuation["button"].setEnabled(False)
            if self.team_continuation.get("epoch_action"):
                self.team_continuation["epoch_action"].setEnabled(False)
            self.team_continuation = None
            self.apply_team_continue.hide()

    def continue_team(self, pending):
        if self.team_continuation is not pending or not self.send.isEnabled():
            return False
        if pending.get("missing_epochs"):
            self.warn("当前记录尚无可用分段。请先完成预处理和分段，再发起分析。")
            return False
        if list(self.refs) != pending["refs"]:
            self.warn("引用已变化，请按新的引用重新发起协作。")
            return False
        if any(p.get("_team_review") == pending["id"] and self.pending.item(i).checkState() != Qt.Unchecked
               for i, p in enumerate(self.proposals)):
            self.open_review()
            self.warn("有已勾选但尚未采用的建议。请在预览中点击「确认本轮选择并继续原任务」。")
            return False
        self.submit(continuation=pending)
        return self.team_continuation is not pending

    def confirm_team(self):
        pending = self.team_continuation
        if pending is None or not self.send.isEnabled():
            return
        picked = any(p.get("_team_review") == pending["id"] and self.pending.item(i).checkState() != Qt.Unchecked
                     for i, p in enumerate(self.proposals))
        if picked and not self.accept(only_team=pending["id"]):
            return
        if picked and pending.get("epoch_action"):
            return
        self.continue_team(pending)

    def offer_existing_epochs(self, pending):
        from .agent_team_panel import execution_plan
        steps = [step for step, _ in execution_plan(pending["question"], pending["refs"])]
        if (pending.get("epoch_action") or "分段" in steps or
                not any(step in bridge.ANALYSIS for step in steps)):
            return
        epoch_path = pending["gate"].epoch_path
        pending["missing_epochs"] = not (epoch_path and Path(epoch_path).is_file())
        if pending["missing_epochs"]:
            self.say("工作窗口", "新的 ICA 排除标记已保存。当前记录尚无可用分段，请先重新预处理并分段，再发起分析。")
            pending["button"].setEnabled(False)
            self.apply_team_continue.hide()
        else:
            self.say("工作窗口", "新的 ICA 排除标记已保存。已有分段保留创建时的信号。要让新标记体现在分析结果中，请重新预处理并分段。")
            label = "使用已有分段继续（不含新标记）"
            pending["button"].setText(label)
            self.apply_team_continue.setText(label)
        def open_preprocessing():
            if self.team_continuation is pending and self.host.project is self.bound:
                self.host.work_action.setChecked(True)
                self.host.goto("预处理", pending["gate"].rid)
        pending["epoch_action"] = self.chat.action_button("打开这条记录的预处理", open_preprocessing)

    def check_team_execution(self, worker):
        capture = worker.team_capture
        if capture is None:
            return
        if worker.isInterruptionRequested():
            raise ValueError("协作已停止。")
        if not worker.team_window_started:
            capture.validate(self)
            worker.team_window_started = True
        else:
            from .record_workflow import current_record
            active = current_record(self.host)
            if active is not None and active != capture.rid:
                raise ValueError("工作窗口已切换记录，请回到原记录并重新发起协作。")

    def dispatch_workspace(self, request):
        args, reply = request
        worker = self.sender()
        try:
            if worker is not self.worker or worker.bound is not self.host.project or worker.isInterruptionRequested():
                raise ValueError("任务已停止或项目已切换。")
            self.check_team_execution(worker)
            workflow = self.workflow
            if workflow and workflow.analysis and workflow.index < len(workflow.stages):
                workflow.operate_window(worker.workspace, args, reply)
            else:
                worker.workspace.perform(args, reply)
        except Exception as exc:
            reply.put(exc)

    def dispatch_workflow(self, request):
        if self.sender() is not self.worker or not self.workflow or self.worker.bound is not self.bound:
            request[2].put(ValueError("该任务已结束或项目已切换。"))
            return
        try:
            self.check_team_execution(self.worker)
        except (ValueError, KeyError, OSError) as exc:
            request[2].put(exc)
            return
        self.workflow.dispatch(*request)

    def draft_record_workflow(self):
        if not self.bound:
            return self.warn("请先打开有连续记录的项目。")
        if self.worker and self.worker.isRunning():
            return self.warn("当前请求仍在进行。")
        self.toggle_library(False)
        self.edit.insertPlainText("请把当前记录从预处理做到分析并导出报告。")
        self.edit.setFocus()

    def toggle_workflow_pause(self, paused):
        self.workflow_pause.setText("继续运行" if paused else "暂停在下一步")
        if self.workflow and not paused:
            self.workflow.resume()

    def stop_workflow(self):
        if self.workflow:
            self.workflow.cancel()
            if self.worker and self.worker.isRunning():
                self.worker.requestInterruption()

    def open_parameter_view(self, request):
        target, reply = request
        try:
            if self.sender() is not self.worker or self.worker.bound is not self.host.project:
                raise ValueError("项目已切换。")
            if target in bridge.PRE:
                page_name = "事件" if target == "事件分段" else "预处理"
                fields = {label: widget for label, _, widget in bridge.PRE[target]}
            elif target in bridge.ANALYSIS:
                page_name, fields = target, bridge.ANALYSIS[target]
            else:
                raise ValueError("该步骤没有可打开的参数页。")
            page = self.host.pages[page_name]
            self.host.work_action.setChecked(True)
            workflow = self.workflow
            if workflow and workflow.analysis and workflow.index < len(workflow.stages) and page_name in ("预处理","事件"):
                workflow.navigate(page_name)
            elif workflow and workflow.record_analysis() and page_name == workflow.analysis:
                workflow.show_record_analysis()
            elif self.host.stack.currentWidget() is not page:
                self.host.goto(page_name)
            page.show_settings(True)
            control = getattr(page, next(iter(fields.values())))
            for index in range(page.groups.count()):
                tab = page.groups.widget(index)
                if tab.isAncestorOf(control):
                    page.group_picker.setCurrentIndex(index)
                    tab.ensureWidgetVisible(control)
                    break
            reply.put({"已打开工作窗口": page.title, "设置类别": page.group_picker.currentText(),
                       "界面参数": {label: bridge.read_control(getattr(page, field)) for label, field in fields.items()}})
        except Exception as exc:
            reply.put(exc)

    def on_tool_progress(self, event):
        worker = self.sender()
        if worker is self.worker and worker.bound is self.bound:
            if event["phase"] == "retry":
                worker.activity.action = event["label"]
                worker.activity.tick()
                if worker.retry_cancel is None:
                    worker.retry_cancel = self.chat.action_button("停止本次请求", worker.requestInterruption)
                    worker.finished.connect(worker.retry_cancel.hide)
                worker.retry_cancel.show()
                return
            if worker.retry_cancel is not None:
                worker.retry_cancel.hide()
            worker.activity.record(event)
            if event["phase"] in ("done", "error") and worker.activity.entries:
                if not self.entries or self.entries[-1]["kind"] != "tools":
                    self.entries.append({"kind": "tools", "lines": []})
                self.entries[-1]["lines"].append(worker.activity.entries[-1])
                self.chat_changed()
            if event["phase"] == "done" and event.get("tool") == "inspect_project":
                args = event["args"]
                kind, name = args.get("kind"), args.get("target")
                snapshot = worker.args[0]
                if kind == "events":
                    kind, name = "table", "事件表 · " + name
                if kind == "flow":
                    name = "全部步骤"
                if (kind, name) not in worker.reported_objects:
                    if kind == "table":
                        content = snapshot["tables"].get(name)
                    elif kind == "step":
                        content = event["result"].get("steps", {}).get(name)
                    else:
                        content = [s["name"] for s in event["result"].get("flow", [])]
                    if content is not None:
                        self.chat.action_button("已读取　"+name,
                            lambda _=False, k=kind, n=name, d=content: self.open_reference(k,n,d))
                        worker.reported_objects.add((kind,name))

    def on_answer(self, out):
        worker = self.sender()
        if worker is not self.worker or worker.bound is not self.bound:
            return
        worker.activity.finish()
        answer, proposals, trace = out
        team = worker.team_result
        if worker.team_capture is not None and worker.isInterruptionRequested() and not worker.team_executing:
            self.say("协作已停止", "本轮没有写入修改。")
            return
        if team is not None and not worker.team_executing:
            capture = worker.team_capture
            try:
                capture.validate(self)
            except (ValueError, KeyError, OSError) as exc:
                self.say("需要重新复核", str(exc))
                return
            review_id = new_id()
            if proposals:
                self.team_reviews[review_id] = capture
                for p in proposals:
                    p["_team_review"] = review_id
        failed = trace[-1][1] if trace and trace[-1][0] == "执行提示" else None
        if failed:
            if team is not None:
                self.say("协作助手", team.answer)
            self.error_guide.report(failed["步骤"], failed["原始提示"])
        else:
            self.say("协作助手" if worker.team_capture is not None else worker.provider, answer)
            if team is not None:
                self.entries[-1].update(review_record=worker.team_capture.rid, review_fit=worker.team_capture.fit)
        self.history.extend([{"role":"user","content":worker.question},{"role":"assistant","content":answer}])
        self.trace.extend(trace)
        self.add_proposals(proposals)
        if team is not None:
            capture = worker.team_capture
            if capture.images:
                from .agent_team_panel import show_evidence
                self.chat.action_button("查看本轮 ICA 原图", lambda: show_evidence(self, capture))
            if (worker.team_execution and not worker.team_executing and not team.needs_input
                    and (proposals or team.disagreements)):
                pending = dict(id=review_id, gate=capture, question=worker.question, summary=team.answer,
                               refs=list(worker.args[1]))
                pending["button"] = self.chat.action_button("按当前已保存的选择继续原任务", lambda: self.continue_team(pending))
                self.team_continuation = pending
                self.apply_team_continue.setText("确认本轮选择并继续原任务")
                self.apply_team_continue.setVisible(bool(proposals))

    def on_request_error(self, msg):
        worker = self.sender()
        if worker is self.worker and worker.bound is self.bound:
            stopped = worker.isInterruptionRequested() or msg == "已停止等待模型回复。"
            worker.activity.finish(error=not stopped)
            if worker.started_tools:
                proposals, trace = worker.partial_result
                self.trace.extend(trace)
                msg += " 本轮操作记录已保留，请查看执行记录，再决定从哪一步继续。"
                self.history.extend([{"role":"user","content":worker.question},
                                     {"role":"assistant","content":msg}])
                self.add_proposals(proposals)
            elif not self.edit.toPlainText().strip():
                self.edit.setPlainText(worker.question)
            if stopped:
                self.say("已停止", "本次任务已停止。")
            else:
                self.error_guide.report("模型请求", msg, remote=False)

    def finished(self):
        if self.sender() is not self.worker:
            return
        if self.workflow and self.workflow.analysis and self.worker.bound is self.bound:
            if self.worker.isInterruptionRequested():
                self.workflow.cancel()
            self.previous_workflow = self.workflow
        self.workflow = None
        self.workflow_bar.hide()
        self.workflow_pause.setChecked(False)
        self.stop_desktop()
        self.send.setEnabled(True)
        if self.host:
            self.team_mode.setEnabled(True)
            self.cancel_team.hide()
        self.flush_conversation()

    def demo(self):
        """完全本地的交互示例，清楚区分远端模型回复。"""
        if not self.refs:
            if not self.bound: self.attach(("table","EEGLAB 示例事件"))
            self.attach(("step","事件分段"))
        props=[]
        for kind,name in self.refs:
            try:
                if kind=="table":
                    cols=self.state["tables"][name]["columns"]
                    field="事件" if "事件" in cols else cols[0]
                    ident='"'+field.replace('"','""')+'"'
                    new="分析条件"
                    while new in cols: new+="副本"
                    sql=f'SELECT *, {ident} AS "{new}" FROM data'
                    _,p=engine.run_tool(self.state,self.refs,"transform_table",dict(target=name,sql=sql,title=f"从「{field}」复制分析条件列"))
                elif kind=="flow":
                    order=[s["name"] for s in self.state["flow"]]
                    a,b=(order.index("陷波"),order.index("高低通")) if self.bound else (order.index("检测坏道"),order.index("标记坏段"))
                    order[a],order[b]=order[b],order[a]
                    _,p=engine.run_tool(self.state,self.refs,"reorder_flow",dict(order=order,title="交换陷波和高低通" if self.bound else "交换坏段标记和坏道检测"))
                elif kind=="attachment":
                    info=self.files[name]
                    self.say("离线附件预览",f"{name} · {info['kind']} · {info['size']} 字节")
                    continue
                else:
                    params=self.step(name)["params"]
                    self.say("离线步骤预览",name+"\n"+display(params))
                    examples={"事件分段":{"结束秒":1.0}, "陷波":{"频率Hz":50}, "高低通":{"低通Hz":40},
                              "ERP":{"通道":"Cz"}, "ICA":{"算法":"infomax"}, "标记坏段":{"检测窗秒":2}}
                    if name not in examples:
                        continue
                    _,p=engine.run_tool(self.state,self.refs,"edit_step",dict(target=name,params=examples[name],title=f"示例：调整{name}参数"))
                props.append(p)
            except Exception as e: self.warn(e)
        self.say("离线示例","我们可以先看看改完是什么样，再决定用不用。")
        self.add_proposals(props)

    def add_proposals(self,props):
        if props:
            self.chat_changed()
        incoming = {(p["fit"], p["component"]) for p in props if p["kind"] == "ica"}
        for i in reversed(range(len(self.proposals))):
            old = self.proposals[i]
            if old["kind"] == "ica" and (old["fit"], old["component"]) in incoming:
                self.proposals.pop(i)
                self.pending.takeItem(i)
        if incoming:
            self.update_review_links()
        first_new=len(self.proposals)
        for p in props:
            if self.bound:
                p["project_folder"]=self.bound.folder
                if p.get("event_record"):
                    self.event_refs[p["name"]] = p["event_record"]
                if p["kind"]=="table" and p["name"] in self.event_refs:
                    try: df=bridge.normalized_events(p["after"])
                    except ValueError as exc:
                        self.say("项目校验",f"{p['title']}：{exc}")
                        continue
                    p["after"]={"columns":list(df.columns),"rows":df.values.tolist()}
            self.proposals.append(p)
            it=QListWidgetItem(p["title"])
            it.setFlags(it.flags()|Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.pending.addItem(it)
        if first_new<len(self.proposals):
            self.pending.setCurrentRow(first_new)
            group = len(self.review_links)
            for prop in self.proposals[first_new:]:
                prop["_review_group"] = group
            titles = [p["title"] for p in self.proposals[first_new:]]
            link = self.chat.review_button(len(titles), lambda: self.review_group(group), titles)
            self.review_links.append((link, group))

    def select_proposal(self, item):
        idx = self.pending.row(item)
        if not 0 <= idx < len(self.proposals):
            return
        prop = self.proposals[idx]
        if prop["kind"] == "step":
            prop["_picked"] = bridge.requested_fields(prop) if item.checkState() == Qt.Checked else []
            if idx == self.pending.currentRow():
                self.preview(idx)

    def review_group(self, group):
        for i, prop in enumerate(self.proposals):
            if prop.get("_review_group") == group:
                self.pending.setCurrentRow(i)
                self.open_review()
                return

    def update_review_links(self):
        for link, group in self.review_links:
            count = sum(p.get("_review_group") == group for p in self.proposals)
            link.setEnabled(bool(count))
            link.setText(f"预览修改（{count} 项）" if count else "已处理")

    def preview(self,index):
        while self.tabs.count():
            w=self.tabs.widget(0)
            self.tabs.removeTab(0)
            w.deleteLater()
        if not 0<=index<len(self.proposals):
            self.review_title.setText("本轮还没有待采用的建议")
            return
        p=self.proposals[index]
        self.review_title.setText(p["title"])
        if self.bound:
            dest = self.bound.name+" · "+p["name"]
            if p["name"] in self.event_refs: dest+="（采用后需重新分段）"
            elif p["kind"]=="table": dest+="（项目工作表副本）"
            elif p["kind"]=="order" or p["name"] in bridge.PRE:
                dest+="（需重新分段）" if p["name"]=="事件分段" else "（需重新预处理、分段）"
            self.review_title.setText("采用到 "+dest)
        if p["kind"] == "step":
            fields = bridge.requested_fields(p)
            options = QListWidget()
            picked = p.get("_picked", fields if self.pending.item(index).checkState()==Qt.Checked else [])
            for key in fields:
                before = parameter_text(p["before"]["params"][key])
                after = parameter_text(p["after"]["params"][key])
                row = QListWidgetItem(f"{key}　{before}  →  {after}")
                row.setData(USER, key)
                row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
                row.setCheckState(Qt.Checked if key in picked else Qt.Unchecked)
                options.addItem(row)
            def choose_fields(_):
                p["_picked"] = [options.item(i).data(USER) for i in range(options.count())
                                if options.item(i).checkState() == Qt.Checked]
                check = Qt.Unchecked if not p["_picked"] else Qt.Checked if len(p["_picked"]) == len(fields) else Qt.PartiallyChecked
                with QSignalBlocker(self.pending):
                    self.pending.item(index).setCheckState(check)
            options.itemChanged.connect(choose_fields)
            self.tabs.addTab(options, "选择改动 · 当前 → 建议")
            return
        if p["kind"] == "ica":
            change = "保留 → 标记排除" if p["after"] else "标记排除 → 保留"
            self.tabs.addTab(self.text_view(f"{p['name']}\n{change}\n\n{p['reason']}\n\n采用后更新去除成分列表。运行预处理时使用选定的排除列表。"), "排除建议")
            gate = self.team_reviews.get(p.get("_team_review"))
            if gate and p.get("image_ref") in gate.images:
                from .agent_team_panel import evidence_page
                self.tabs.addTab(evidence_page(gate.images, p["image_ref"]), "成分原图")
            return
        if p["kind"] == "table":
            before, after = p["before"], p["after"]
            added = [c for c in after["columns"] if c not in before["columns"]]
            removed = [c for c in before["columns"] if c not in after["columns"]]
            common = [(i,after["columns"].index(c)) for i,c in enumerate(before["columns"]) if c in after["columns"]]
            changed = []
            for i,(a,b) in enumerate(zip(before["rows"],after["rows"]),1):
                if any(a[x]!=b[y] for x,y in common):
                    changed.append(i)
            details = {"行数变化":[len(before["rows"]),len(after["rows"])],"新增列":added,
                       "移除列":removed,"共有列按位置比较发生变化的行数":len(changed),
                       "前20个变化行的位置":changed[:20]}
            self.tabs.addTab(self.text_view(display(details)),"差异")
        for title,key in [("当前","before"),("建议","after")]:
            obj=p[key]
            if p["kind"]=="table":
                self.tabs.addTab(table_view(obj),f"{title} · {len(obj['rows'])}行/{len(obj['columns'])}列")
            else:
                self.tabs.addTab(self.text_view(display(obj)),title)
        if p["code"]: self.tabs.addTab(self.text_view(p["code"]), "事件说明" if p.get("event_record") else "SQL 程序")
        self.tabs.setCurrentIndex(0 if p["kind"]=="table" else 1)

    def dismiss(self):
        self.chat_changed()
        i = self.pending.currentRow()
        if i >= 0:
            self.proposals.pop(i)
            self.pending.takeItem(i)
            self.update_review_links()
            self.preview(self.pending.currentRow())

    def accept(self, checked=False, *, only_team=None):
        indexes=[i for i, p in enumerate(self.proposals) if self.pending.item(i).checkState()!=Qt.Unchecked
                 and (only_team is None or p.get("_team_review") == only_team)]
        if not indexes: return self.warn("请先勾选需要采用的建议。")
        try:
            chosen = []
            remainders = {}
            for i in indexes:
                prop = self.proposals[i]
                if prop["kind"] == "step" and self.pending.item(i).checkState() == Qt.PartiallyChecked:
                    picked = prop["_picked"]
                    full = bridge.requested_fields(prop)
                    part = step_subset(prop, picked)
                    rest = step_subset(prop, [key for key in full if key not in picked], part["after"])
                    rest["_picked"] = []
                    remainders[i] = rest
                    chosen.append(part)
                else:
                    chosen.append(prop)
            if self.bound:
                if self.host.project is not self.bound or any(p.get("project_folder")!=self.bound.folder for p in chosen):
                    raise ValueError("项目已切换，请重新生成建议")
                review_ids = {p["_team_review"] for p in chosen if "_team_review" in p}
                for review_id in review_ids:
                    self.team_reviews[review_id].validate(self)
                correction = next((p for p in chosen if p["kind"] == "ica"), None)
                restore = None
                if correction:
                    page = self.host.pages["预处理"]
                    _, rec = page.check_fit(correction["fit"])
                    restore = dict(auto=not page.excl.text().strip(), marks=sorted(page.marked_components()),
                                   identity=rec.reviewed_ica)
                self.write_project(chosen)
                for review_id in review_ids:
                    try:
                        self.team_reviews[review_id].after_apply(self)
                    except (KeyError, ValueError, OSError) as exc:
                        self.forget_team_continuation()
                        self.say("需要重新复核", f"选中的修改已保存。{exc}")
                if self.team_continuation and any(p["kind"] == "ica" and
                        p.get("_team_review") == self.team_continuation["id"] for p in chosen):
                    self.offer_existing_epochs(self.team_continuation)
                inverse=[dict(p,before=p["after"],after=p["before"],base=engine.stamp(p["after"])) for p in reversed(chosen)]
                for change in inverse:
                    change.pop("event_source", None)
                    change.pop("source_base", None)
                if restore:
                    next(p for p in inverse if p["kind"] == "ica")["restore_marks"] = restore
                self.undo=(self.undo+[inverse])[-8:]
            else:
                state=deepcopy(self.state)
                for p in chosen: engine.apply_proposal(state,p)
                self.commit(state)
        except Exception as e:
            return self.warn(e)
        titles=[self.proposals[i]["title"] for i in indexes]
        with QSignalBlocker(self.pending):
            for i in reversed(indexes):
                if i in remainders:
                    self.proposals[i] = remainders[i]
                    self.pending.item(i).setCheckState(Qt.Unchecked)
                else:
                    self.proposals.pop(i)
                    self.pending.takeItem(i)
        self.preview(self.pending.currentRow())
        self.open_inspector(1 if self.bound else 2)
        msg=("已写回「"+self.bound.name+"」：" if self.bound else "已采用：")+"、".join(titles)
        if self.bound:
            try:
                receipt = bridge.parameter_receipt(self.bound.json_path, chosen)
            except (OSError, ValueError, KeyError) as exc:
                receipt = f"保存后重新读取失败：{exc}"
            if receipt:
                msg += "\n" + receipt
        elif remainders:
            msg += "\n" + "\n".join(f"{p['name']} · {key}：{parameter_text(p['after']['params'][key])}"
                                     for p in chosen if p["kind"]=="step" for key in bridge.requested_fields(p))
        self.update_review_links()
        self.say("当前项目" if self.bound else "工作副本",msg)
        self.chat.action_button("撤销上一次修改", self.revert)
        self.history.append({"role":"user","content":msg})
        return True

    def write_project(self, chosen, *, record_analysis=None):
        bridge.apply_selected(self.host,chosen,self.state["tables"], record_analysis=record_analysis)
        for prop in chosen:
            if prop["kind"]=="table": self.state["tables"][prop["name"]]=prop["after"]
        self.current_snapshot()
        self.refresh()
        page=self.host.stack.currentWidget()
        if page is self.host.pages["预处理"] or page is self.host.pages["事件"]:
            controls=[getattr(page,widget) for name,fields in bridge.PRE.items()
                      if (name=="事件分段")== (page is self.host.pages["事件"]) for _,_,widget in fields]
            values=[bridge.read_control(w) for w in controls]
            self.host.refresh()
            for w,value in zip(controls,values): bridge.put_control(w,value)
        else:
            self.host.refresh()
        if self.host.project_sources: self.host.project_sources.fill()

    def revert(self):
        if not self.undo: return self.warn("本次会话没有可撤销的修改。")
        if self.bound:
            try: self.write_project(self.undo[-1])
            except Exception as exc: return self.warn(exc)
            self.undo.pop()
            self.say("当前项目","已撤销上次采用的修改。")
            self.open_inspector(1)
            return
        state=self.undo[-1]
        try: self.save(state)
        except Exception as e: return self.warn(e)
        self.state=self.undo.pop()
        self.refresh()
        self.refs=[r for r in self.refs if r[0]!="table" or r[1] in state["tables"]]
        self.sync_refs()
        self.say("工作副本","已撤销上一次修改。")
        self.history.append({"role":"user","content":"已撤销上一次工作副本修改，以最新引用为准。"})

    def closeEvent(self,event):
        if self.worker and self.worker.isRunning():
            self.warn("本轮请求正在执行，请在结束后关闭窗口。")
            event.ignore()
        elif self.finish_conversation():
            self.error_guide.invalidate()
            event.accept()
        else:
            event.ignore()
