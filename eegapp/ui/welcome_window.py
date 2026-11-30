"""Lightweight project launcher. The scientific workbench is created on demand."""
import json
import os
from pathlib import Path
import shutil

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox

from .. import APP_NAME, __version__, compat, theme
from .popup_appearance import popup_appearance
from .project_dialogs import PROJECTS_ROOT, choose_existing_folder, choose_new_folder
from .update_dialog import UpdateController
from .welcome_page import WelcomePage


def recent_summary(folder):
    data = json.loads((Path(folder) / "project.json").read_bytes())
    if not isinstance(data, dict) or not isinstance(data.get("subjects"), list):
        raise ValueError("这个文件夹中的项目清单无法识别。")
    records = sum(len(subject.get("recordings") or []) or int(bool(subject.get("source")))
                  for subject in data["subjects"])
    return str(data.get("name") or Path(folder).name), len(data["subjects"]), records


def example_project(settings, root, current):
    from ..core import project as pj
    files = ("eeglab_data.set", "eeglab_data.fdt", "eeglab_chan32.locs")
    saved = settings.value("welcome/sample_project", "")
    if saved and (Path(saved) / "project.json").is_file():
        try:
            project = current if current and Path(current.folder) == Path(saved) else pj.Project.load(saved)
            source = Path(saved) / "原始数据"
            for _, record in project.recordings():
                if Path(record.source) == source / files[0] and all((source / name).is_file() for name in files):
                    return project, record
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            # Preserve an unreadable project and use a new, independently writable sample below.
            pass

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    number = 1
    while True:
        folder = root / ("EEGLAB 示例项目" if number == 1 else f"EEGLAB 示例项目 {number}")
        try:
            folder.mkdir()
            break
        except FileExistsError:
            number += 1
    source = folder / "原始数据"
    try:
        source.mkdir()
        for name in files:
            shutil.copyfile(compat.resource_path("sample_data", name), source / name)
        project = pj.Project(folder)
        project.pipeline.notch = 60.0
        record = pj.add_sample_record(project, source / files[0], source / files[2])
        project.save()
    except Exception:
        # Only clean up the files this operation owns in its exclusively created folder.
        for name in files:
            (source / name).unlink(missing_ok=True)
        for directory in (source, folder / "epochs", folder):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        raise
    settings.setValue("welcome/sample_project", str(folder))
    return project, record


class WelcomeWindow(QMainWindow):
    visible_window_changed = Signal(object)

    def __init__(self, settings=None):
        super().__init__()
        self.production = settings is None
        self.settings = settings if settings is not None else QSettings("EEGAnalyzer", "EEGAnalyzer")
        theme.use(str(os.environ.get("EEG_THEME") or self.settings.value("theme", "light")))
        popup_appearance().refresh()
        self.workspace = None
        self.opening = False
        self.setWindowTitle(f"欢迎使用 BIAP — {APP_NAME} {__version__}")
        screen = self.screen().availableGeometry()
        self.resize(min(1280, screen.width()), min(800, screen.height()))
        self.welcome = WelcomePage(self)
        self.setCentralWidget(self.welcome)
        self.updates = UpdateController(self, self.welcome.update_button, schedule=self.production)
        self.welcome.resume_requested.connect(self.resume)
        self.welcome.new_requested.connect(self.new_project)
        self.welcome.open_requested.connect(self.open_project)
        self.welcome.sample_requested.connect(lambda: self.enter("sample"))
        self._refresh_recent()
        self.welcome.show_home()

    def _refresh_recent(self):
        self.recent = self.settings.value("last_project", "")
        details = (None,)
        if self.workspace and self.workspace.project:
            project = self.workspace.project
            self.recent = project.folder
            details = (project.name, len(project.subjects), len(project.recordings()))
        elif self.recent:
            try:
                details = recent_summary(self.recent)
            except (OSError, ValueError, TypeError, AttributeError):
                self.recent = ""
        self.welcome.set_recent(*details)

    def resume(self):
        if self.recent:
            self.enter("open", Path(self.recent))

    def new_project(self):
        try:
            folder = choose_new_folder(self, PROJECTS_ROOT)
        except OSError as exc:
            QMessageBox.warning(self, "无法新建项目", str(exc))
            return
        if folder:
            self.enter("new", folder)

    def open_project(self):
        folder = choose_existing_folder(self, self.recent or PROJECTS_ROOT)
        if folder:
            self.enter("open", folder)

    def _load_workspace(self):
        if self.workspace is None:
            compat.setup()
            if self.production:
                from .common import install_log_capture
                install_log_capture()
            from .main_window import MainWindow
            self.workspace = MainWindow(settings=self.settings, on_home=self.show_home, updates=self.updates)
        return self.workspace

    def enter(self, mode, folder=None):
        if self.opening:
            return
        self.opening = True
        splash = None
        try:
            current = self.workspace.project if self.workspace else None
            if mode == "open" and current and Path(current.folder) == folder:
                self._switch(self, self.workspace)
                return
            if mode == "open":
                recent_summary(folder)
            if self.workspace is None and self.production:
                from .startup import LaunchSplash
                splash = LaunchSplash(QApplication.windowIcon())
                splash.show()
                splash.stage("正在加载分析工作台", 2)
            window = self._load_workspace()
            from ..core import project as pj
            record = None
            if mode == "sample":
                from .main_window import PROJECTS_ROOT as root
                project, record = example_project(self.settings, root, current)
            elif mode == "new":
                project = pj.Project(folder)
                project.save()
            else:
                project = pj.Project.load(folder)
            if project is not current:
                window.set_project(project)
                if window.project is not project:
                    return
            window.show_work()
            window.goto("预处理" if record else "项目", record.id if record else None)
            self._switch(self, window)
        except Exception as exc:
            if splash:
                splash.close()
            self._refresh_recent()
            QMessageBox.warning(self, "无法打开项目", str(exc) or type(exc).__name__)
        finally:
            if splash:
                splash.close()
            self.opening = False

    def show_home(self):
        window = self.workspace
        if self.updates.is_busy():
            window.statusBar().showMessage("当前任务结束后可以返回欢迎页。", 4000)
            return
        if not window.commit_focused_input() or not window.finish_mark_editors():
            return
        self._refresh_recent()
        self.welcome.refresh_theme()
        self.welcome.show_home()
        self._switch(window, self)

    def _switch(self, old, new):
        if old.normalGeometry().isValid():
            new.setGeometry(old.normalGeometry())
        new.setWindowState(old.windowState() & ~Qt.WindowMinimized)
        self.updates.set_host(new, self.welcome.update_button if new is self else new.update_button)
        new.show()
        old.hide()
        new.raise_()
        new.activateWindow()
        self.visible_window_changed.emit(new)

    def closeEvent(self, event):
        if self.opening or (self.workspace and not self.workspace._closing and not self.workspace.close()):
            event.ignore()
            return
        self.updates.shutdown()
        event.accept()
