"""Transcript colors and the assistant's native empty state."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .. import theme
from .widgets import icon


def quick_start(studio):
    frame = QFrame()
    frame.setObjectName("ChatStart")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(15, 8, 15, 8)
    layout.setSpacing(9)
    layout.addStretch(2)
    mark = QLabel()
    mark.setPixmap(icon("mdi6.creation", theme.C["accent"]).pixmap(24, 24))
    mark.setProperty("themeGlyph", ("mdi6.creation", "accent", 24))
    layout.addWidget(mark)
    heading = QLabel("分析这条记录")
    heading.setObjectName("StartHeading")
    layout.addWidget(heading)
    note = QLabel("输入问题，也可以拖入脑电记录、步骤或文件。")
    note.setObjectName("StartNote")
    note.setWordWrap(True)
    layout.addWidget(note)
    for text, question in (("查看当前记录", "读取工作窗口里当前记录的基本信息，告诉我它到了哪一步。"),
                           ("核对预处理参数", "读取当前项目的预处理参数，列出需要我复核的地方。")):
        row = QHBoxLayout()
        link = QPushButton(text)
        link.setObjectName("PromptSuggestion")
        link.setCursor(Qt.PointingHandCursor)
        def fill(_, q=question):
            studio.edit.setPlainText(q)
            studio.edit.setFocus()
        link.clicked.connect(fill)
        row.addWidget(link)
        row.addStretch()
        layout.addLayout(row)
    layout.addStretch(3)
    return frame


def stylesheet():
    c = theme.C
    return theme.QSS + f"""
        QWidget#ChatPane, QWidget#Transcript {{ background:{c['card']}; }}
        QWidget#left {{background:{c['rail']};}}
        QLabel#heading {{font-size:14px;font-weight:600;}}
        QLabel#StartHeading {{color:{c['text']};font-size:21px;font-weight:650;}}
        QLabel#StartNote {{color:{c['muted']};font-size:13px;}}
        QPushButton#PromptSuggestion {{background:{c['field']};color:{c['text2']};border:1px solid {c['line']};border-radius:8px;text-align:left;padding:5px 11px;}}
        QPushButton#PromptSuggestion:hover {{background:{c['soft']};color:{c['on_soft']};}}
        QTextBrowser {{border:0;border-radius:6px;background:{c['card']};font-size:14px;padding:8px;}}
        QFrame#UserBubble {{background:{c['soft']};border:1px solid {c['line']};border-radius:13px;}}
        QFrame#ReplyBubble {{background:transparent;border:none;}}
        QLabel#MessageAuthor {{color:{c['on_soft']};font-size:12px;font-weight:650;background:transparent;}}
        QTextBrowser#MessageBody {{background:transparent;color:{c['text']};border:0;padding:0;font-size:14px;}}
        QFrame#Activity {{background:{c['panel']};border-left:2px solid {c['line']};border-radius:4px;}}
        QPushButton#ActivityHeading, QPushButton#ToolResult, QPushButton#ChatLink {{text-align:left;background:transparent;border:0;color:{c['text2']};padding:3px 2px;min-height:17px;font-size:12px;}}
        QPushButton#ActivityHeading {{font-weight:600;}}
        QPushButton#ChatLink:hover, QPushButton#ToolResult:hover {{color:{c['accent']};background:{c['soft']};}}
        QLabel#ToolDetail {{background:{c['field']};color:{c['text2']};padding:5px;font-size:12px;}}
        QFrame#ProposalCard {{background:{c['soft']};border:1px solid {c['line']};border-radius:10px;}}
        QFrame#ProposalCard QLabel {{color:{c['on_soft']};font-weight:600;background:transparent;}}
        QFrame#AssistantInspector {{background:{c['panel']};border:1px solid {c['line']};border-radius:10px;}}
        QFrame#AssistantInspector QTabWidget::pane {{border:0;}}
        QFrame#ChatReferences {{background:{c['panel']};border:1px solid {c['line']};border-radius:10px;}}
        QLabel#ReferencesCaption {{background:transparent;color:{c['muted']};font-size:11px;}}
        QFrame#ChatReferences QPushButton {{text-align:left;background:transparent;border:0;padding:3px 2px;color:{c['text']};}}
        QFrame#ChatReferences QPushButton:hover {{color:{c['accent']};}}
        QFrame#composer {{border:1px solid {c['line']};border-radius:13px;background:{c['field']};}}
        QFrame#composer QPlainTextEdit {{border:0;padding:0;background:transparent;font-size:14px;selection-background-color:{c['soft']};selection-color:{c['on_soft']};}}
        QPushButton#ComposeAction {{background:transparent;color:{c['text2']};border:0;border-radius:6px;padding:3px 5px;font-size:12px;}}
        QPushButton#ComposeAction:hover, QPushButton#ComposeAction:checked {{background:{c['soft']};color:{c['on_soft']};}}
    """
