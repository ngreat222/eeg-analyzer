"""Project conversation history and recoverable deletion."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QToolButton, QVBoxLayout, QWidget)


class ConversationLibrary(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.trash = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 8, 4, 8)
        top = QHBoxLayout()
        back = QPushButton("返回对话")
        back.clicked.connect(studio.show_conversation)
        top.addWidget(back)
        top.addStretch()
        self.folder = QPushButton("最近删除")
        self.folder.clicked.connect(self.toggle_trash)
        top.addWidget(self.folder)
        outer.addLayout(top)
        self.heading = QLabel()
        self.heading.setObjectName("heading")
        outer.addWidget(self.heading)
        self.list = QListWidget()
        self.list.setAccessibleName("对话列表")
        self.list.itemActivated.connect(self.open_item)
        outer.addWidget(self.list, 1)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.PlainText)
        footer = QHBoxLayout()
        footer.addWidget(self.feedback, 1)
        self.undo = QPushButton("撤销删除")
        self.undo.clicked.connect(self.undo_remove)
        self.undo.hide()
        footer.addWidget(self.undo)
        outer.addLayout(footer)
        self.removed = None

    def open_item(self, item):
        if not self.trash:
            self.studio.open_conversation(item.data(Qt.UserRole))

    def reset(self):
        self.trash = False
        self.removed = None
        self.feedback.clear()
        self.undo.hide()
        self.refresh()

    def toggle_trash(self):
        self.trash = not self.trash
        self.refresh()

    def refresh(self):
        self.folder.setText("所有对话" if self.trash else "最近删除")
        self.heading.setText("最近删除" if self.trash else "历史对话")
        self.list.clear()
        for entry in reversed(list(self.studio.catalog.values())):
            if bool(entry["deleted"]) != self.trash:
                continue
            cid = entry["id"]
            if (cid == self.studio.session_id and not entry["revision"] and entry["title"] == "新对话"
                    and not self.studio.entries and not self.studio.edit.toPlainText()):
                continue
            item = QListWidgetItem()
            item.setData(Qt.UserRole, cid)
            item.setData(Qt.AccessibleTextRole, entry["title"])
            self.list.addItem(item)
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(4, 4, 4, 4)
            if self.trash:
                title = QLabel(entry["title"])
                title.setTextFormat(Qt.PlainText)
                title.setWordWrap(True)
            else:
                title = QPushButton()
                title.setFlat(True)
                title.setStyleSheet("text-align:left;")
                title.clicked.connect(lambda checked=False, value=cid: self.studio.open_conversation(value))
                title.setText(entry["title"].replace("&", "&&"))
            title.setMinimumWidth(0)
            title.setToolTip(entry["title"])
            layout.addWidget(title, 1)
            menu = QToolButton()
            menu.setText("···")
            menu.setAccessibleName(f"管理对话 {entry['title']}")
            menu.setToolTip("管理对话")
            options = QMenu(menu)
            if self.trash:
                restore = QPushButton("恢复")
                restore.clicked.connect(lambda checked=False, value=cid: self.restore(value))
                layout.addWidget(restore)
                options.addAction("永久删除", lambda checked=False, value=cid: self.remove(value, permanent=True))
            else:
                options.addAction("重命名", lambda checked=False, value=cid: self.rename(value))
                options.addAction("删除对话", lambda checked=False, value=cid: self.remove(value))
            menu.setPopupMode(QToolButton.InstantPopup)
            menu.setMenu(options)
            layout.addWidget(menu)
            item.setSizeHint(row.sizeHint())
            self.list.setItemWidget(item, row)
        if not self.list.count():
            empty = QListWidgetItem("没有已删除的对话" if self.trash else "还没有对话")
            empty.setFlags(Qt.NoItemFlags)
            self.list.addItem(empty)

    def rename(self, cid):
        title = self.studio.catalog[cid]["title"]
        value, ok = QInputDialog.getText(self, "重命名对话", "对话名称", text=title)
        if ok and value.strip():
            self.studio.rename_conversation(cid, value)
            self.refresh()

    def remove(self, cid, permanent=False):
        title = self.studio.catalog[cid]["title"]
        msg = ("对话和草稿将永久删除，无法恢复。" if permanent else "可以在「最近删除」中恢复。")
        # A plain text dialog also displays literal angle brackets in user-provided titles.
        prompt = QMessageBox(self)
        prompt.setWindowTitle("永久删除" if permanent else "删除对话")
        prompt.setTextFormat(Qt.PlainText)
        prompt.setText(f"删除「{title}」？\n{msg} 已采用的项目修改会保留。")
        prompt.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        prompt.setDefaultButton(QMessageBox.No)
        if prompt.exec() != QMessageBox.Yes:
            return
        if self.studio.delete_conversation(cid, permanent=permanent):
            self.studio.chat_views.setCurrentWidget(self)
            self.removed = None if permanent else cid
            self.feedback.setText("对话已永久删除" if permanent else "对话已移至最近删除")
            self.undo.setVisible(not permanent)
            self.refresh()

    def restore(self, cid):
        if self.studio.restore_conversation(cid):
            self.removed = None
            self.undo.hide()
            self.feedback.setText("已恢复到历史对话")
            self.refresh()

    def undo_remove(self):
        if self.removed:
            self.restore(self.removed)
