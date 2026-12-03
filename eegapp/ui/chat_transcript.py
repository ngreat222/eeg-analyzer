"""Native assistant messages and a collapsible timeline of observed BIAP actions."""
import json
import math
from time import monotonic

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QTextDocument, QTextOption
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                               QStyle, QStyleOptionButton, QStylePainter, QTextBrowser, QVBoxLayout, QWidget)

from .. import theme
from .widgets import WrappedLabel, icon


class ElidedButton(QPushButton):
    """Keep the full name for assistive technology while fitting the available width."""
    def __init__(self, text=""):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        area = self.style().subElementRect(QStyle.SE_PushButtonContents, opt, self)
        space = area.width() - (opt.iconSize.width() + 6 if not opt.icon.isNull() else 0)
        opt.text = self.fontMetrics().elidedText(opt.text, Qt.ElideRight, max(0, space-2))
        QStylePainter(self).drawControl(QStyle.CE_PushButton, opt)


class MessageBody(QTextBrowser):
    def __init__(self, text, markdown):
        super().__init__()
        self.setObjectName("MessageBody")
        self.setFrameShape(QFrame.NoFrame)
        self.setOpenLinks(False)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(0)
        if markdown:
            self.textCursor().insertMarkdown(text, QTextDocument.MarkdownFeature.MarkdownNoHTML)
        else:
            self.setPlainText(text)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.fit()

    def loadResource(self, resource_type, url):
        return None

    def fit(self, *_):
        self.document().setTextWidth(max(1, self.viewport().width()))
        height = math.ceil(self.document().size().height()) + self.fontMetrics().lineSpacing()//3 + 3
        if self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class Activity(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("Activity")
        self.started = monotonic()
        self.action = "等待模型回复"
        self.entries = []
        self.team_running = {}
        self.team_reports = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 5, 9, 6)
        layout.setSpacing(1)
        self.header = ElidedButton()
        self.header.setObjectName("ActivityHeading")
        self.header.setCheckable(True)
        self.header.setChecked(True)
        self.header.setAccessibleName("展开或收起操作记录")
        layout.addWidget(self.header)
        self.details = QWidget()
        self.rows = QVBoxLayout(self.details)
        self.rows.setContentsMargins(6, 0, 1, 2)
        self.rows.setSpacing(2)
        self.header.toggled.connect(self.details.setVisible)
        self.header.toggled.connect(self.refresh_heading)
        layout.addWidget(self.details)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        self.tick()

    def tick(self):
        elapsed = monotonic() - self.started
        dots = "·" * (1 + int(elapsed*2) % 3)
        self.header.setText(f"{self.action} {dots}   {int(elapsed)} 秒")
        if self.header.toolTip() != self.action:
            self.header.setToolTip(self.action)

    def add_entry(self, title, payload=None, error=False):
        toggle = ElidedButton(title)
        toggle.setObjectName("ToolResult")
        toggle.setToolTip(title)
        toggle.setIcon(icon("mdi6.alert-circle-outline" if error else "mdi6.check-circle-outline",
                            theme.C["danger" if error else "ok"]))
        toggle.setIconSize(QSize(14, 14))
        self.rows.addWidget(toggle)
        if payload is not None:
            toggle.setCheckable(True)
            detail = WrappedLabel()
            detail.setObjectName("ToolDetail")
            detail.setWordWrap(True)
            detail.setTextFormat(Qt.PlainText)
            detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
            # Serialize potentially large results only when someone asks to inspect them.
            def show(opened):
                if opened and not detail.text():
                    detail.setText(json.dumps(payload, ensure_ascii=False, indent=2))
                detail.setVisible(opened)
            detail.hide()
            self.rows.addWidget(detail)
            toggle.toggled.connect(show)
        else:
            toggle.setFlat(True)
            toggle.setFocusPolicy(Qt.NoFocus)
            toggle.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.entries.append(title)

    def record(self, event):
        phase = event["phase"]
        if event.get("tool", "").startswith("team_") and phase in ("start", "done", "error"):
            role = event["tool"]
            if phase == "start":
                self.team_running[role] = event["label"]
            else:
                self.team_running.pop(role, None)
                self.team_reports += 1
                result = event["result"]
                state = "未完成" if phase == "error" else "已返回意见"
                self.add_entry(f"{event['label']} · {state}", result, error=phase == "error")
            self.action = "、".join(self.team_running.values()) or "正在汇总审阅意见"
            self.tick()
            return
        target = str(event.get("target_label", event.get("args", {}).get("target", "")))
        if phase == "waiting":
            self.action = "等待模型回复" if not self.entries else "正在整理工具结果"
        elif phase == "start":
            self.action = (event["label"] + " " + target).strip()
        else:
            result = event["result"]
            outcome = "失败" if phase == "error" else result.get("状态", result.get("status", "完成"))
            title = f"{event['label']}  {target}  ·  {outcome}"
            self.add_entry(title, {"参数":event.get("args", {}), "结果":result}, error=phase=="error")
        self.tick()

    def finish(self, error=False):
        self.timer.stop()
        status = "请求失败" if error else "执行记录"
        count = f"{len(self.entries)} 次操作"
        if self.team_reports:
            actions = len(self.entries) - self.team_reports
            count = f"{self.team_reports} 份审阅记录" + (f"、{actions} 次操作" if actions else "")
        self.summary = f"{status}  ·  {count}  ·  {int(monotonic()-self.started)} 秒"
        self.header.setChecked(False)
        self.refresh_heading()
        if not self.entries:
            self.hide()

    def refresh_heading(self):
        if hasattr(self, "summary"):
            self.header.setText(("▾  " if self.header.isChecked() else "▸  ") + self.summary)
            self.header.setToolTip(self.summary)


class ChatTranscript(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.page = QWidget()
        self.page.setObjectName("Transcript")
        self.rows = QVBoxLayout(self.page)
        self.rows.setContentsMargins(4, 10, 8, 14)
        self.rows.setAlignment(Qt.AlignTop)
        self.rows.setSpacing(9)
        self.rows.addStretch(1)
        self.setWidget(self.page)
        self.follow = True
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(lambda value: setattr(self, "follow", value >= bar.maximum()-12))
        bar.rangeChanged.connect(lambda _, end: bar.setValue(end) if self.follow else None)

    def message(self, who, text, markdown=False):
        mine = who == "你"
        row = QHBoxLayout()
        row.setSpacing(0)
        card = QFrame()
        card.setObjectName("UserBubble" if mine else "ReplyBubble")
        box = QVBoxLayout(card)
        box.setContentsMargins(*((12, 7, 12, 5) if mine else (1, 5, 2, 0)))
        box.setSpacing(4)
        if not mine:
            author = QLabel(who)
            author.setTextFormat(Qt.PlainText)
            author.setObjectName("MessageAuthor")
            box.addWidget(author)
        body = MessageBody(text, markdown)
        body.setAccessibleName(f"{who}的消息")
        box.addWidget(body)
        if mine:
            row.addStretch(1)
            if "\n" not in text and len(text) < 80:
                card.setMaximumWidth(min(720, body.fontMetrics().horizontalAdvance(text)+32))
            row.addWidget(card, 5)
        else:
            row.addWidget(card, 1)
        self.rows.insertLayout(self.rows.count()-1, row)

    def diagnostic(self, event, technical=""):
        card = QFrame()
        card.setObjectName("ProposalCard")
        layout = QVBoxLayout(card)
        title = QLabel(event["stage"] + "未完成")
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("MessageAuthor")
        layout.addWidget(title)
        summary = WrappedLabel()
        summary.setTextFormat(Qt.PlainText)
        summary.setWordWrap(True)
        summary.setText(event["symptom"] + "\n" + event["action"])
        layout.addWidget(summary)
        toggle = QPushButton("查看详情")
        toggle.setCheckable(True)
        layout.addWidget(toggle, 0, Qt.AlignLeft)
        detail = WrappedLabel()
        detail.setTextFormat(Qt.PlainText)
        detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        detail.setWordWrap(True)
        detail.hide()
        layout.addWidget(detail)
        toggle.toggled.connect(detail.setVisible)
        toggle.toggled.connect(lambda opened: toggle.setText("收起详情" if opened else "查看详情"))
        def update_details(model_note):
            sections = []
            if model_note:
                sections.append("AI 排查建议\n" + model_note)
            if technical:
                sections.append("原始提示\n" + technical)
            detail.setText("\n\n".join(sections))
            toggle.setVisible(bool(sections))
        update_details(event.get("model_note", ""))
        self.rows.insertWidget(self.rows.count()-1, card)
        return update_details

    def add_activity(self):
        activity = Activity()
        self.rows.insertWidget(self.rows.count()-1, activity)
        return activity

    def restored_activity(self, entries):
        if not entries:
            return
        activity = self.add_activity()
        activity.timer.stop()
        for title in entries:
            activity.add_entry(str(title))
        activity.summary = f"执行记录  ·  {len(entries)} 次操作"
        activity.header.setChecked(False)
        activity.refresh_heading()

    def review_button(self, count, callback, titles=()):
        card = QFrame()
        card.setObjectName("ProposalCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(11, 8, 11, 9)
        layout.setSpacing(5)
        title = WrappedLabel()
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        title.setText("、".join(titles[:2]) + (" 等" if len(titles)>2 else "") if titles else "待确认的修改")
        layout.addWidget(title)
        button = QPushButton(f"预览修改（{count} 项）")
        button.setObjectName("ReviewChanges")
        button.setProperty("kind", "primary")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(callback)
        layout.addWidget(button, 0, Qt.AlignRight)
        self.rows.insertWidget(self.rows.count()-1, card)
        return button

    def action_button(self, text, callback):
        button = ElidedButton(text)
        button.setObjectName("ChatLink")
        button.setToolTip(text)
        button.clicked.connect(callback)
        self.rows.insertWidget(self.rows.count()-1, button)
        return button

    def clear(self):
        def empty(layout):
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
                elif item.layout() is not None:
                    empty(item.layout())
                    item.layout().deleteLater()
        empty(self.rows)
        self.rows.addStretch(1)
        self.follow = True

    def toPlainText(self):
        return "\n".join(w.toPlainText() for w in self.page.findChildren(MessageBody))
