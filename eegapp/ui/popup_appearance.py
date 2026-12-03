"""Apply the current BIAP appearance to application, Qt and browser dialogs."""
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMenu

from .. import compat, theme


def check_qss():
    path = Path(compat.resource_path("assets", "check-white.png"))
    return (f"\nQCheckBox::indicator:checked, QTableView::indicator:checked, QListView::indicator:checked "
            f"{{ image: url({path.as_posix()}); }}\n")


def popup_appearance():
    app = QApplication.instance()
    manager = getattr(app, "_biap_popup_appearance", None)
    if manager is None:
        manager = app._biap_popup_appearance = PopupAppearance(app)
        app.installEventFilter(manager)
    return manager


class PopupAppearance(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.logo = QIcon(compat.resource_path("assets", "icon.png"))
        self.mode = None
        self.refresh()

    def refresh(self):
        if self.mode == theme.MODE:
            return
        c = theme.C
        self.mode = theme.MODE
        self.sheet = theme.QSS + check_qss() + f"""
            QDialog, QMessageBox {{background: {c['bg']};}}
            QDialogButtonBox QPushButton:default {{background: {c['accent']}; color: {c['on_accent']};
                border: 1px solid {c['accent']}; font-weight: 600;}}
            QDialogButtonBox QPushButton:default:disabled {{background: {c['panel']}; color: {c['muted']};
                border-color: {c['line']};}}
            QDialogButtonBox QPushButton:default:focus {{border: 2px solid {theme.P['focus']};}}
            QDialog QGroupBox {{border: 1px solid {c['line']}; border-radius: 8px;
                margin-top: 10px; padding-top: 9px;}}
            QDialog QGroupBox::title {{subcontrol-origin: margin; left: 8px; padding: 0 4px;}}
            QDialog QTableView, QDialog QTreeView, QDialog QListView {{background: {c['field']};
                alternate-background-color: {theme.P['alt']}; border: 1px solid {c['line']};
                border-radius: 6px; selection-color: {c['on_soft']}; selection-background-color: {c['soft']};}}
            QFileDialog QToolButton:hover {{background: {theme.P['hover']}; border-radius: 4px;}}
            QDialog QProgressBar {{min-height: 6px; max-height: 20px;}}
        """
        self.palette = QPalette(self.app.palette())
        for role, color in ((QPalette.Window, "bg"), (QPalette.WindowText, "text"),
                            (QPalette.Base, "field"), (QPalette.Text, "text"),
                            (QPalette.Button, "card"), (QPalette.ButtonText, "text"),
                            (QPalette.Highlight, "accent"), (QPalette.HighlightedText, "on_accent"),
                            (QPalette.PlaceholderText, "muted"), (QPalette.Link, "accent")):
            self.palette.setColor(role, QColor(c[color]))
        for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
            self.palette.setColor(QPalette.Disabled, role, QColor(c["muted"]))
        for widget in self.app.topLevelWidgets():
            if isinstance(widget, (QDialog, QMenu)):
                self.apply(widget)

    def apply(self, widget):
        if isinstance(widget, QFileDialog):
            if not (widget.testOption(QFileDialog.DontUseNativeDialog) or
                    self.app.testAttribute(Qt.AA_DontUseNativeDialogs)):
                return
            if not widget.property("biapSidebarReady"):
                from .file_locations import add_sidebar_locations
                widget.setProperty("biapSidebarReady", True)
                add_sidebar_locations(widget)
        if widget.property("biapTheme") == self.mode:
            return
        widget.setProperty("biapTheme", self.mode)
        widget.setPalette(self.palette)
        widget.setStyleSheet(self.sheet)
        if isinstance(widget, QDialog):
            widget.setWindowIcon(self.logo)
            if widget.isVisible():
                self.title_bar(widget)

    def title_bar(self, dialog):
        if sys.platform == "win32" and self.app.platformName() == "windows":
            from ctypes import byref, c_int, c_void_p, sizeof, windll
            dark = c_int(self.mode == "dark")
            # DWMWA_USE_IMMERSIVE_DARK_MODE. Older Windows versions ignore this attribute.
            windll.dwmapi.DwmSetWindowAttribute(c_void_p(int(dialog.winId())), 20, byref(dark), sizeof(dark))

    def eventFilter(self, widget, event):
        if event.type() in (QEvent.Polish, QEvent.Show) and isinstance(widget, (QDialog, QMenu)):
            self.apply(widget)
            if event.type() == QEvent.Show and isinstance(widget, QDialog) and widget.property("biapTheme"):
                self.title_bar(widget)
        return False
