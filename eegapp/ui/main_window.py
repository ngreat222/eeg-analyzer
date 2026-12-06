"""The desktop's preparation, research analysis, and assistant workspaces."""
import os
from datetime import datetime

from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtGui import QAction, QTextCursor
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QProgressBar, QStackedWidget,
                               QVBoxLayout, QWidget, QSizePolicy, QScrollArea, QSplitter, QToolBar)

from .. import APP_FULL_NAME, APP_NAME, __version__
from ..core import project as pj
from .. import theme
from ..theme import C
from .analysis_pages import ConnectivityPage, DecodePage, ERPPage, RSAPage, TFRPage
from .batch_analysis import BatchAnalysisPage
from .batch_preprocess import BatchPreprocessPage
from .cnn_page import CNNPage
from .common import LOG, TaskRunner, log
from .events_page import EventsPage
from .preprocess_page import PreprocessPage
from .project_page import ProjectPage
from .project_dialogs import PROJECTS_ROOT, choose_existing_folder, choose_new_folder
from .popup_appearance import check_qss, popup_appearance
from .report_page import ReportPage
from .widgets import ToolbarMenuButton, btn, icon, label
from .workspace_surface import WorkspaceCanvas

NAV = [("项目", "mdi6.folder-multiple-outline", ProjectPage),
       ("预处理", "mdi6.tune-variant", PreprocessPage),
       ("批量预处理", "mdi6.playlist-check", BatchPreprocessPage),
       ("事件", "mdi6.map-marker-path", EventsPage),
       ("ERP", "mdi6.sine-wave", ERPPage),
       ("时频", "mdi6.chart-bell-curve-cumulative", TFRPage),
       ("解码", "mdi6.brain", DecodePage),
       ("RSA", "mdi6.dots-grid", RSAPage),
       ("批量分析", "mdi6.playlist-play", BatchAnalysisPage),
       ("功能连接", "mdi6.graph-outline", ConnectivityPage),
       ("CNN", "mdi6.brain", CNNPage),
       ("报告", "mdi6.file-chart-outline", ReportPage)]
NAV_TEXT = {"项目":"项目与数据", "预处理":"处理当前记录", "事件":"事件与分段", "ERP":"事件相关电位（ERP）", "时频":"时频与频谱", "RSA":"表征相似性（RSA）", "报告":"结果与导出", "逐时间点解码":"逐时间点分类", "跨时间泛化":"跨时间泛化", "反向编码模型 IEM":"反向编码（IEM）"}
AREA_TITLES = {"prepare": "数据预处理区", "analysis": "数据分析区",
               "network": "功能连接与网络图谱区", "ai": "人工智能算法区"}
NAV_TEXT["功能连接"] = "电极连接图谱"
NAV_TEXT.update({"批量预处理":"批量预处理", "批量分析":"批量分析", "CNN":"卷积神经网络（CNN）"})
PREP_PAGES = ("项目", "预处理", "批量预处理", "事件")
ANALYSIS_METHODS = ("ERP", "时频", "RSA", *DecodePage.METHODS)
BATCH_PAGES = ("批量分析", "批量预处理")

class MainWindow(QMainWindow):
    def __init__(self, settings=None, *, on_home=None, updates=None):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1520, 940)
        popup_appearance().refresh()
        self.setStyleSheet(theme.QSS + check_qss())
        self.project = None
        self._closing = False
        self._diagnostic_generation = 0
        self.area = "prepare"
        self.last_method = "ERP"
        self.navigation_visit = 0
        self.reports = []
        self._project_reports = {}
        self.runner = TaskRunner(self)
        self._windows = []
        self._mark_editors = {}
        self.settings = settings if settings is not None else QSettings("EEGAnalyzer", "EEGAnalyzer")

        self.logw = QPlainTextEdit()
        self.logw.setReadOnly(True)
        self.logw.setMaximumBlockCount(5000)
        self.logw.setFixedHeight(170)
        self.logw.setStyleSheet(f"QPlainTextEdit{{background:{C['log_bg']};border:none;border-top:1px solid {C['line']};"
                                f"border-radius:0;font-family:{theme.MONO};font-size:12px;"
                                f"color:{C['text2']};padding:8px 14px;}}")
        self.logw.hide()
        central = WorkspaceCanvas()
        central.set_overview(False)
        self.canvas = central
        root = QHBoxLayout(central)
        root.setContentsMargins(10, 7, 10, 8)
        root.setSpacing(8)
        rail_scroll = QScrollArea()
        rail_scroll.setFrameShape(QScrollArea.NoFrame)
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        rail_scroll.setFixedWidth(217)
        rail_scroll.setWidget(self._rail())
        root.addWidget(rail_scroll)
        right = QWidget()
        right.setObjectName("Main")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.stack = QStackedWidget()
        rl.addWidget(self.stack, 1)
        rl.addWidget(self.logw)
        self.panels = QSplitter(Qt.Horizontal)
        self.panels.setChildrenCollapsible(False)
        self.work_area = QScrollArea()
        self.work_area.setFrameShape(QScrollArea.NoFrame)
        self.work_area.setWidgetResizable(True)
        self.work_area.setWidget(right)
        self.panels.addWidget(self.work_area)
        root.addWidget(self.panels, 1)
        self.setCentralWidget(central)
        self.assistant = None
        self.project_sources = None
        bar = QToolBar("视图",self)
        bar.setMovable(False)
        self.addToolBar(bar)
        bar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        bar.setIconSize(QSize(16,16))
        if on_home is not None:
            home = bar.addAction(icon("mdi6.home-outline", C["text2"]), "欢迎页")
            home.triggered.connect(on_home)
            bar.widgetForAction(home).setAccessibleName("欢迎页")
        self.location = label(f"{APP_NAME} 工作台", "Sub")
        bar.addWidget(self.location)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        bar.addWidget(spacer)
        views = ToolbarMenuButton("视图")
        views.setAccessibleName("工作窗口与 AI 助手视图")
        menu = QMenu(views)
        views.setMenu(menu)
        bar.addWidget(views)
        work_action = menu.addAction("显示工作窗口")
        self.work_action = work_action
        self.addAction(work_action)
        work_action.setCheckable(True)
        work_action.setChecked(True)
        work_action.setShortcut("Ctrl+1")
        work_action.setToolTip("显示或隐藏工作窗口（Ctrl+1）")
        work_action.toggled.connect(self.toggle_work)
        self.ai_action = QAction(icon("mdi6.message-text-outline", C["text2"]), "AI 助手", self)
        self.ai_action.setCheckable(True)
        self.ai_action.setShortcut("Ctrl+2")
        self.ai_action.setToolTip("显示或隐藏 AI 助手（Ctrl+2）")
        self.ai_action.toggled.connect(self.toggle_assistant)
        bar.addAction(self.ai_action)
        self.assistant_button = bar.widgetForAction(self.ai_action)
        self.assistant_button.setAccessibleName("AI 助手")
        self.sources_action = QAction("项目引用", self)
        self.sources_action.setShortcut("Ctrl+3")
        self.addAction(self.sources_action)
        self.sources_action.setCheckable(True)
        self.sources_action.toggled.connect(self.show_project_sources)
        self.pages = {}
        for name, _, cls in NAV:
            page = cls(self)
            self.pages[name] = page
            self.stack.addWidget(page)
        self.pages["解码"].method.currentTextChanged.connect(self._algorithm_changed)

        from .project_bridge import analysis_values
        self.analysis_defaults=analysis_values(self)
        self.status = QLabel("")
        self.status.setStyleSheet(f"color:{C['text2']};padding-left:8px;")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(160)
        self.progress.hide()
        self.statusBar().addWidget(self.status, 1)
        self.statusBar().messageChanged.connect(lambda message: self.status.setVisible(not message))
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().setSizeGripEnabled(False)
        from .update_dialog import UpdateController
        self.updates = updates or UpdateController(self, self.update_button, schedule=settings is None)
        if updates is not None:
            self.update_button.clicked.connect(updates.show)
        LOG.message.connect(self._append_log)
        self.runner.busy_changed.connect(self._busy)
        self.runner.issue_context = self.diagnostic_context
        self.runner.failure_reported.connect(self.explain_failure)
        from .error_assistant import WorkspaceWarnings
        self.warning_monitor = WorkspaceWarnings(self)
        QApplication.instance().installEventFilter(self.warning_monitor)
        self.goto("项目")
        log(f"{APP_NAME} {__version__} 已启动")
        last = self.settings.value("last_project", "")
        if on_home is None and last and os.path.exists(os.path.join(last, "project.json")):
            try:
                self.set_project(pj.Project.load(last), quiet=True)
                log(f"已打开上次的项目：{last}")
            except Exception as e:  # noqa: BLE001
                log(f"上次的项目打不开：{e}")

    # ------------------------------------------------------------ 导航
    def diagnostic_context(self):
        return self.project, self._diagnostic_generation

    def explain_failure(self, origin, title, message, details=""):
        if self._closing or origin is None or self.project is not origin[0]:
            return
        if origin[1] != self._diagnostic_generation:
            return
        if self._ensure_assistant():
            self.assistant.error_guide.report(title, message, details)

    def show_project_sources(self, visible):
        if visible:
            self.ai_action.setChecked(True)
        if self.assistant is not None:
            self.assistant.show_library(visible)

    def _ensure_assistant(self):
        if self.assistant is not None:
            return True
        try:
            from .assistant_panel import Studio
            self.assistant = Studio(host=self)
        except Exception as exc:
            if self.ai_action.isChecked():
                self.ai_action.setChecked(False)
                QMessageBox.warning(self, "打开 AI 助手", str(exc))
            else:
                log(f"助手提示未能加载：{exc}")
            return False
        self.panels.addWidget(self.assistant)
        width = self.panels.width()
        assistant_width = min(520, max(360, int(width * .35)))
        self.panels.setSizes([max(320, width - assistant_width), assistant_width])
        self.assistant.setVisible(self.ai_action.isChecked())
        return True

    def toggle_assistant(self, visible):
        if visible and not self._ensure_assistant():
            return
        if self.assistant is not None:
            if not visible:
                self.sources_action.setChecked(False)
            self.assistant.setVisible(visible)
            if visible:
                self.assistant.edit.setFocus()
        if not visible and not self.work_action.isChecked():
            self.work_action.setChecked(True)

    def toggle_work(self, visible):
        if not visible and not self.ai_action.isChecked():
            self.ai_action.setChecked(True)
            if not self.ai_action.isChecked():
                self.work_action.setChecked(True)
                return
        self.work_area.setVisible(visible)
        if self.pages:
            self.show_area(self.work_zone(), reveal=False)

    def discuss_quality(self, summary):
        self.ai_action.setChecked(True)
        if self.assistant is not None:
            import json
            self.assistant.edit.appendPlainText("帮我看看这条记录的质量摘要。\n"+json.dumps(summary,ensure_ascii=False,indent=2))

    def _rail(self):
        rail = QWidget()
        rail.setObjectName("Rail")
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(2)
        head = QHBoxLayout()
        head.setContentsMargins(6, 0, 0, 0)
        head.setSpacing(8)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(32, 32))
        head.addWidget(logo)
        identity = QVBoxLayout()
        identity.setSpacing(0)
        brand = label(APP_NAME, "Brand")
        brand.setToolTip(APP_FULL_NAME)
        identity.addWidget(brand)
        identity.addWidget(label("脑电分析工作台", "Caption"))
        head.addLayout(identity)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addSpacing(14)
        nb = self._rail_btn("新建项目", "mdi6.plus")
        nb.clicked.connect(self.new_project)
        nb.setIcon(icon("mdi6.plus", C["text2"]))
        nb.setObjectName("NewProject")
        ob = self._rail_btn("打开项目", "mdi6.folder-open-outline")
        ob.clicked.connect(self.open_project)

        lay.addSpacing(10)
        self.proj_name = label("未打开项目", "Sub", wrap=True)
        self.proj_name.setContentsMargins(10, 0, 0, 0)
        lay.addWidget(self.proj_name)
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.nav_btns = {}
        self.area_buttons, self.area_links = {}, {}
        areas = (("prepare", PREP_PAGES),
                 ("analysis", (*ANALYSIS_METHODS, "批量分析", "报告")),
                 ("network", ("功能连接",)),
                 ("ai", ("CNN",)))
        lay.addSpacing(8)
        for key, children in areas:
            switch = self._rail_btn(AREA_TITLES[key], "mdi6.chevron-right")
            switch.setObjectName("NavSection")
            switch.setCheckable(True)
            switch.setAccessibleDescription("展开子菜单")
            switch.toggled.connect(lambda opened, area=key: self._expand_section(area, opened))
            lay.addWidget(switch)
            self.area_buttons[key] = switch
            group = QWidget()
            group.hide()
            links = QVBoxLayout(group)
            links.setContentsMargins(13, 2, 0, 6)
            links.setSpacing(2)
            self.area_links[key] = group
            lay.addWidget(group)
            for name in children:
                b = btn(NAV_TEXT[name], lambda _=False, dest=name: self.open_work_page(dest), "nav")
                b.setObjectName("NavPage")
                b.setCheckable(True)
                self.nav.addButton(b)
                self.nav_btns[name] = b
                links.addWidget(b)
        lay.addStretch(1)
        lay.addWidget(nb)
        lay.addWidget(ob)
        self.log_btn = self._rail_btn("运行日志", "mdi6.console-line")
        self.log_btn.setCheckable(True)
        self.log_btn.toggled.connect(self.logw.setVisible)
        lay.addWidget(self.log_btn)
        light = theme.MODE == "light"
        tb = self._rail_btn("切换到深色" if light else "切换到亮色",
                            "mdi6.weather-night" if light else "mdi6.white-balance-sunny")
        self.theme_button = tb
        tb.setCheckable(False)
        tb.clicked.connect(self.toggle_theme)
        lay.addWidget(tb)
        self.project_buttons = (nb, ob)
        self.workspace_buttons = (*self.project_buttons, self.log_btn, tb)
        self.update_button = self._rail_btn(f"检查更新 · {__version__}", "mdi6.update")
        self.update_button.setToolTip("查看版本和软件更新")
        lay.addWidget(self.update_button)
        return rail

    @staticmethod
    def _rail_btn(text, ic):
        b = btn(text, None, "nav")
        b.setIcon(icon(ic, C["text2"], C["text"]))
        b.setIconSize(QSize(17, 17))
        return b

    def work_zone(self):
        if self.stack.currentWidget() is self.pages["功能连接"]:
            return "network"
        if self.stack.currentWidget() is self.pages["CNN"]:
            return "ai"
        return "prepare" if self.stack.currentWidget() in (self.pages[k] for k in PREP_PAGES) else "analysis"

    def _algorithm_changed(self, method):
        if method in DecodePage.METHODS and self.stack.currentWidget() is self.pages["解码"]:
            self.last_method = method
            self.show_area("analysis")

    def _expand_section(self, area, opened):
        button = self.area_buttons[area]
        button.setIcon(icon("mdi6.chevron-down" if opened else "mdi6.chevron-right", C["text2"]))
        button.setAccessibleDescription("收起子菜单" if opened else "展开子菜单")
        self.area_links[area].setVisible(opened)

    def show_area(self, area, *, reveal=True):
        self.area = area
        if reveal:
            self.area_buttons[area].setChecked(True)
        page = self.stack.currentWidget()
        name = next(k for k, p in self.pages.items() if p is page)
        if name == "解码":
            name = page.method.currentText()
        self.nav_btns[name].setChecked(True)
        self.location.setText(AREA_TITLES[area] + "    /    " + NAV_TEXT[name]
                              if self.work_action.isChecked() else "AI 助手")

    def show_work(self):
        if not self.work_action.isChecked():
            self.work_action.setChecked(True)
            self.ai_action.setChecked(False)

    def open_work_page(self, name):
        current = self.stack.currentWidget()
        if (current is self.pages.get(name)
                or (current is self.pages["解码"] and current.method.currentText() == name)):
            self.show_work()
            self.show_area(self.work_zone())
            return
        if name in ANALYSIS_METHODS or name in ("CNN", "功能连接"):
            self.open_analysis(name)
            return
        self.show_work()
        self.goto(name)

    def open_analysis(self, method=None, *, subject=None, record_id=None):
        self.show_work()
        current = self.stack.currentWidget()
        method = method or self.last_method
        key = "解码" if method in DecodePage.METHODS else method
        if subject is None and record_id is None:
            if current is self.pages["报告"]:
                previous = self.pages["解码" if self.last_method in DecodePage.METHODS else self.last_method]
                if getattr(previous, "_bound_project", None) is self.project:
                    current = previous
            if hasattr(current, "navigation_scope"):
                subject, record_id = current.navigation_scope()
            elif hasattr(current, "recs"):
                record_id = current.recs.currentData()
            elif current is self.pages["项目"]:
                rows = current._selected()
                if len(rows) == 1:
                    owner, rec = rows[0]
                    if rec is not None:
                        record_id = rec.id
                    else:
                        subject = owner.name
        page = self.pages[key]
        if subject is not None or record_id is not None:
            page.request_scope(subject, record_id)
        if not self.goto(key):
            return
        if key == "解码":
            page.select_method(method)
            self._algorithm_changed(method)

    def goto(self, name, subject=None):
        current = self.stack.currentWidget()
        if self.runner.busy and current is not self.pages[name] and getattr(current, "active", False) and current in (self.pages[k] for k in BATCH_PAGES):
            self.statusBar().showMessage("批次进行中，可以在当前页停止后续任务。", 4000)
            return False
        if not self.commit_focused_input():
            self.show_area(self.work_zone())
            return False
        self.navigation_visit += 1
        page = self.pages[name]
        if subject is None and name in ("预处理", "事件"):
            current = self.stack.currentWidget()
            if current is not page and current in (self.pages["事件"], self.pages["预处理"]):
                subject = current.recs.currentData()
            elif current is self.pages["项目"]:
                rows = current._selected()
                if len(rows) == 1 and rows[0][1]:
                    subject = rows[0][1].id
        if name in ANALYSIS_METHODS or name in ("CNN", "功能连接"):
            self.last_method = name
        elif name == "解码":
            self.last_method = page.method.currentText()
        self.stack.setCurrentWidget(page)
        self.show_area(self.work_zone())
        if subject is not None and hasattr(page, "on_show"):
            page.on_show(subject=subject)
        else:
            page.on_show()
        return True

    # ------------------------------------------------------------ 项目
    def commit_focused_input(self):
        page = self.stack.currentWidget()
        if isinstance(page, PreprocessPage) and not page.commit_inline():
            return False
        editor = QApplication.focusWidget()
        if isinstance(editor, (QLineEdit, QAbstractSpinBox)) and self.stack.isAncestorOf(editor):
            editor.clearFocus()
        return True

    def set_project(self, p, quiet=False):
        if self.runner.busy and p is not self.project:
            QMessageBox.information(self, "计算进行中", "当前步骤结束后可以切换项目。")
            return
        if p is not self.project:
            if not self.commit_focused_input() or not self.finish_mark_editors():
                return
            if self.assistant is not None and not self.assistant.finish_conversation():
                return
            self.last_method = "ERP"
            for viewer in list(self._windows):
                viewer.close()
            page = self.pages["预处理"]
            page.raw = page.ica = page.raw_ica = page._sig = page.fitted_ica = None
        self.project = p
        self.reports = self._project_reports.setdefault(os.path.normcase(p.folder), [])
        from .project_bridge import restore_analysis
        restore_analysis(self)
        if self.assistant is not None and self.assistant.bound is not p:
            self.assistant.bind_project()
        if self.project_sources is not None:
            self.project_sources.fill()
        self.pages["事件"]._headers.clear()
        self.settings.setValue("last_project", p.folder)
        self.setWindowTitle(f"{p.name} — {APP_NAME} {__version__}")
        if not quiet:
            log(f"项目：{p.folder}")
        self.refresh()

    def refresh(self):
        self.stack.currentWidget().on_show()
        p = self.project
        if p:
            self.proj_name.setText(p.name)
            self.proj_name.setToolTip(p.folder)
            self.status.setText(f"{p.name}　 ·　 {len(p.subjects)} 名被试")
            self.status.setToolTip(p.folder)
        if self.assistant is not None:
            self.assistant.queue_work_update()

    def project_changed(self, msg=""):
        if self.project:
            self.project.save()
        if self.project_sources is not None:
            self.project_sources.fill()
        if msg:
            log(msg)
            self.statusBar().showMessage(msg, 6000)
        self.refresh()

    def new_project(self):
        try:
            folder = choose_new_folder(self, PROJECTS_ROOT)
            if folder is None:
                return None
            p = pj.Project(folder)
            p.save()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法新建项目", str(exc))
            return None
        self.set_project(p)
        return p

    def ensure_project(self):
        if self.project is not None:
            return self.project
        path = os.path.join(PROJECTS_ROOT, f"项目_{datetime.now():%Y%m%d_%H%M%S}")
        os.makedirs(path, exist_ok=True)
        p = pj.Project(path)
        p.save()
        self.set_project(p)
        log(f"还没有项目，已自动新建：{path}")
        return p

    def open_project(self):
        folder = choose_existing_folder(self, self.project.folder if self.project else PROJECTS_ROOT)
        if not folder:
            return
        try:
            project = pj.Project.load(folder)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            QMessageBox.warning(self, "无法打开项目", str(exc))
            return
        self.set_project(project)
        if self.project is project:
            self.goto("项目")

    def save_project(self):
        if self.project:
            if not self.commit_focused_input():
                return
            if not self.finish_mark_editors():
                return
            try:
                self.project.save()
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "项目未保存", str(exc))
            else:
                self.statusBar().showMessage("项目已保存", 4000)

    def demo_project(self):
        path = os.path.join(PROJECTS_ROOT, "合成演示项目")
        if os.path.exists(os.path.join(path, "project.json")):
            self.set_project(pj.Project.load(path))
            self.goto("项目")
            return
        os.makedirs(path, exist_ok=True)
        self.runner.run("生成合成演示项目", lambda: pj.make_demo_project(path, log=log),
                        lambda p: (self.set_project(p), self.goto("项目"),
                                   QMessageBox.information(
                                       self, "演示项目", "已生成 10 名被试的合成数据（模拟信号，不是真实数据）。\n\n"
                                       "包含 First / Repetition 两个条件和 8 类“朝向”标签，"
                                       "打开「数据分析区」，从左侧选一种分析方法即可开始。")))

    def toggle_theme(self):
        new = "dark" if theme.MODE == "light" else "light"
        from .appearance import apply_window_theme
        apply_window_theme(self, new)
        self.settings.setValue("theme", new)

    def add_report(self, res):
        entry = (datetime.now(), res)
        if res.report_key is not None:
            for i, (_, previous) in enumerate(self.reports):
                if previous.report_key == res.report_key:
                    self.reports.pop(i)
                    break
        self.reports.append(entry)
        if self.stack.currentWidget() is self.pages["报告"]:
            self.pages["报告"].on_show()

    def keep_window(self, win, on_close=None, *, record_id=None, mark_mode=None):
        self._windows.append(win)
        sig = getattr(win, "gotClosed", None)
        commit = {"record": record_id, "saved": False, "mode": mark_mode}
        if record_id is not None:
            self._mark_editors[win] = commit

        def closed(*_):
            if win not in self._windows:
                return
            self._windows.remove(win)
            self._mark_editors.pop(win, None)
            try:
                commit["saved"] = not on_close or on_close() is not False
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                QMessageBox.warning(self, "标记未保存", str(exc))
        if sig is not None:
            sig.connect(closed)
        elif hasattr(win, "canvas"):
            win.canvas.mpl_connect("close_event", closed)

    def finish_mark_editors(self, record_ids=None):
        """Commit open waveform editors before a task snapshots its inputs."""
        for viewer, commit in list(self._mark_editors.items()):
            if record_ids is None or commit["record"] in record_ids:
                viewer.close()
                if not commit["saved"]:
                    return False
        return True

    # ------------------------------------------------------------ 内部
    def _append_log(self, msg):
        self.logw.appendPlainText(msg)
        self.logw.moveCursor(QTextCursor.End)
        if msg.startswith(("▶", "✓", "✗", "⚠")) or "：" in msg[:20]:
            self.status.setText(msg[:160])

    def _busy(self, busy, title):
        batch_running = title in BATCH_PAGES and self.stack.currentWidget() is self.pages[title]
        self.stack.setEnabled(not busy or batch_running)
        for b in (*self.nav_btns.values(), *self.area_buttons.values(), *self.project_buttons):
            b.setEnabled(not busy)
        self.progress.setVisible(busy)
        if busy:
            self.status.setText(f"正在{title}…　可以点左下角「日志」看进度")
            QApplication.setOverrideCursor(Qt.BusyCursor)
        else:
            QApplication.restoreOverrideCursor()
            self.refresh()

    def closeEvent(self, e):
        if self.assistant is not None and self.assistant.worker and self.assistant.worker.isRunning():
            QMessageBox.information(self, "AI 助手", "回复完成后即可退出。你也可以先隐藏助手。")
            e.ignore()
            return
        if self.runner.busy and QMessageBox.question(self, "还在计算", "还有计算没完成，确定退出吗？") != QMessageBox.Yes:
            e.ignore()
            return
        if not self.commit_focused_input() or not self.finish_mark_editors():
            e.ignore()
            return
        if self.assistant is not None and not self.assistant.finish_conversation():
            e.ignore()
            return
        if self.project:
            try:
                self.project.save()
            except (ValueError, OSError) as exc:
                if QMessageBox.question(self,"项目保存失败",str(exc)+"。放弃本窗口未保存的修改并关闭吗？",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    e.ignore()
                    return
        for w in list(self._windows):
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass
        self.updates.shutdown()
        self._closing = True
        if self.assistant is not None:
            self.assistant.error_guide.invalidate()
        e.accept()
        if self.runner.busy:
            os._exit(0)
