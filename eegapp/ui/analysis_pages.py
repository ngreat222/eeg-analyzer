"""面向当前记录、单个被试或全组的脑电分析页面。"""
import json
import os
from copy import copy, deepcopy

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QFileDialog, QCheckBox, QComboBox, QDoubleSpinBox, QLineEdit, QMessageBox, QSizePolicy, QSpinBox

from ..core import advanced, analysis, project as pj, stats
from ..core.analysis import GROUP
from ..core.single import parse_floats, channel_tokens, format_channels
from .base import BasePage, label_values, refresh_scope, scope_combo
from .channel_selection import ChannelPicker, channel_field
from .common import combo, fspin, ispin, line, log
from .network_results import NetworkResultView
from .widgets import CheckList, EmptyState, ResultView, btn, checkbox, hbox, label


def _pair(a, b):
    from PySide6.QtWidgets import QWidget
    w = QWidget()
    w.setLayout(hbox(a, label("到", "Muted"), b, spacing=6))
    return w


class _AnalysisPage(BasePage):
    record_scope = None
    result_view_type = ResultView

    @property
    def project(self):
        project = super().project
        if self.record_scope or not project:
            return self.record_scope or project
        rid = self.selected_record_id()
        if not rid:
            return project
        try:
            _, rec = project.get_rec(rid)
        except KeyError:
            return project
        key = (project, rid, rec.record_epochs_file)
        if key != getattr(self, "_record_key", None):
            self._selected_project = pj.record_epoch_scope(project, rec)[0]
            self._record_key = key
        return self._selected_project

    def selected_record_id(self):
        if self.record_scope or not hasattr(self, "scope"):
            return None
        return self.scope.currentData(Qt.UserRole + 1)

    def select_record_scope(self, rid):
        subject, _ = self.ctx.project.get_rec(rid)
        index = (self.scope.findData(rid, Qt.UserRole + 1) if len(subject.recordings) > 1
                 else self.scope.findData(subject.name))
        if index >= 0:
            self.scope.setCurrentIndex(index)
        return index >= 0

    def request_scope(self, subject, record_id):
        self._scope_project = self.ctx.project
        self._requested_scope = (subject, record_id)

    def navigation_scope(self):
        if self._scope_project is self.ctx.project and self._requested_scope and self.scope.currentIndex() < 0:
            return self._requested_scope
        return self.scope.currentData(), self.selected_record_id()

    def _requested_index(self, subject, rid):
        if rid:
            owner, record = next(((s, r) for s, r in self.ctx.project.recordings() if r.id == rid), (None, None))
            if owner is None:
                return -1
            if len(owner.recordings) > 1:
                return self.scope.findData(record.id, Qt.UserRole + 1)
            subject = owner.name
        return next((i for i in range(self.scope.count())
                     if self.scope.itemData(i) == subject and self.scope.itemData(i, Qt.UserRole + 1) is None), -1)

    def _prepare_record(self):
        if not self.ctx.project:
            return None
        subject, rid = self.navigation_scope()
        return next((r.id for s, r in self.ctx.project.recordings()
                     if (rid is None or rid == r.id) and (subject is None or subject == s.name)), None)

    icon_name = "mdi6.chart-line"
    empty_title = ""
    empty_body = ""

    def __init__(self, ctx):
        super().__init__(ctx)
        self.scope = scope_combo()
        self.scope.setAccessibleName("分析范围")
        self.scope.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.scope.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.scope.setPlaceholderText("暂无可用分段")
        self._scope_project = self._requested_scope = None
        self.scope.currentIndexChanged.connect(self._scope_selected)
        self.scope.currentTextChanged.connect(self.scope.setToolTip)
        self.context_row.insertWidget(0, label("分析范围", "Sub"))
        self.context_row.insertWidget(1, self.scope, 1)
        self.prompt_button = btn("", self._choose_input)
        self._failed_inputs = None
        self.run_notice = label("", "Muted", wrap=True)
        self.run_notice.hide()
        self.body.addWidget(self.run_notice)
        self.view = self.result_view_type(EmptyState(self.icon_name, self.empty_title, self.empty_body, [self.prompt_button]))
        self.body.addWidget(self.view, 1)
        self.export_result = btn("导出本次结果", self._export_result, None, "mdi6.file-export-outline")
        self.export_result.hide()
        self._result_entry = self._result_inputs = None
        self._bound_project = None
        self._loading_settings = False

    def _scope_selected(self):
        if not self._loading_settings:
            self._requested_scope = None

    def _choose_input(self):
        p = self.ctx.project
        if self.scope.currentIndex() >= 0:
            index = self.group_picker.findText("模型与参数") if getattr(self, "_needs_model", False) else 0
            self.group_picker.setCurrentIndex(index)
            self.show_settings(True)
        elif (rid := self._prepare_record()) is not None:
            self.ctx.goto("事件", rid)
        else:
            self.ctx.goto("项目")

    def _inputs(self):
        from .project_bridge import read_control
        choices = self.conds if hasattr(self, "conds") else self.classes
        return (self.ctx.project, self.scope.currentData(), self.selected_record_id(), choices.checked(),
                tuple(read_control(getattr(self, name)) for name in self._defaults))

    def _update_workspace(self):
        if not self._result_entry or self._loading_settings:
            current = False
        else:
            current = self._result_inputs == self._inputs() and any(
                res is self._result_entry[1] for _, res in self.ctx.reports)
        failed = self._failed_inputs is not None and self._failed_inputs == self._inputs()
        self.run_notice.setVisible(failed)
        if failed:
            self.run_notice.setText("这次分析未完成。下方是上一次成功的结果。" if current else "这次分析未完成，没有生成新的图表。")
        self.export_result.setText("导出上次成功的结果" if failed and current else "导出本次结果")
        self.export_result.setVisible(current)
        if current and self.view.widget() is self.view.empty:
            from .report_page import method_summary
            result = self._result_entry[1]
            self.view.show_result(result)
            summary = method_summary(result)
            if summary:
                self.view.widget().layout().insertWidget(1, label(summary, "Sub", wrap=True))
        elif not current and self.view.widget() is not self.view.empty:
            self.view.reset()
        empty = self.view.empty
        p = self.ctx.project
        if self.scope.currentIndex() < 0:
            if (rid := self._prepare_record()) is not None:
                title, text, button = ("先为这条记录生成分段", f"「{rid}」还没有可用分段。要分析刺激后的反应，请按刺激标记分段；研究静息态时可以按固定时长切段。", "为这条记录分段")
            else:
                title, text, button = ("先准备分析数据", "在项目中导入已有的分段数据，或导入连续脑电后生成分段。", "去项目导入数据")
        else:
            is_condition = hasattr(self, "conds")
            names = (self.conds if is_condition else self.classes).checked()
            what = "条件" if is_condition else f"「{self.label.currentText()}」的类别"
            summary = "、".join(names[:4]) + ("等" if len(names) > 4 else "")
            title = f"将分析 {len(names)} 个{what}" if names else f"请先勾选{what}"
            text = self.run_btn.toolTip() if not self.run_btn.isEnabled() else self.result_guide()
            if summary:
                text = f"{summary}\n{text}"
            button = "选择条件" if is_condition else "选择标签和类别"
            if getattr(self, "_needs_model", False):
                button = "选择假设模型"
        empty.heading.setText(title)
        empty.description.setText(text)
        self.prompt_button.setText(button)

    def result_guide(self):
        return self.empty_body

    def _export_result(self):
        if self._result_entry and self._result_inputs == self._inputs():
            self.ctx.pages["报告"].export_items([self._result_entry], self.ctx.project.name)

    def end_side(self):
        from .project_bridge import ANALYSIS, analysis_key, read_control
        self._keys = {attr: analysis_key(self.page_key, title) for title, attr in ANALYSIS[self.page_key].items()}
        self._defaults = {}
        for name, widget in vars(self).copy().items():
            if not isinstance(widget, (CheckList, QCheckBox, QComboBox, QLineEdit, QDoubleSpinBox, QSpinBox)):
                continue
            if widget is not self.scope and not self.groups.isAncestorOf(widget):
                continue
            if isinstance(widget, CheckList):
                signal = widget.itemChanged   # rebuilding the available choices blocks this signal
            else:
                self._defaults[name] = read_control(widget)
                if isinstance(widget, QComboBox):
                    signal = widget.currentTextChanged
                elif isinstance(widget, QCheckBox):
                    signal = widget.toggled
                elif isinstance(widget, QLineEdit):
                    signal = widget.textChanged
                else:
                    signal = widget.valueChanged
            signal.connect(lambda *_, key=name: self._save_control(key))

    def _preferences(self):
        project = self.ctx.project
        return project.assistant_data.get("analysis", {}).get(self.page_key, {}) if project else {}

    def _selection_key(self, name):
        scope = self.selected_record_id() or self.scope.currentData()
        return json.dumps([scope, self.label.currentText()]) if name == "classes" else scope

    def _save_control(self, name):
        from .project_bridge import read_control
        project = self.ctx.project
        if (not project or self._bound_project is not project or self._loading_settings or self.record_scope
                or self.ctx.stack.currentWidget() is not self):
            return
        widget = getattr(self, name)
        value = widget.checked() if isinstance(widget, CheckList) else read_control(widget)
        if name == "scope":
            value = {"record":self.selected_record_id()} if self.selected_record_id() else widget.currentData()
        if name == "do_stat":
            self._cluster_requested = value
        key = self._keys.get(name, name)
        scoped = name in ("conds", "label", "classes")
        staged = copy(project)
        staged.assistant_data = deepcopy(project.assistant_data)
        prefs = staged.assistant_data.setdefault("analysis", {}).setdefault(self.page_key, {})
        if scoped:
            if name == "conds" and self.selected_record_id():
                key = "record_conditions"
            elif name == "label" and self.selected_record_id():
                key = "record_labels"
            prefs = prefs.setdefault(key, {})
            key = self._selection_key(name)
        if key is None or prefs.get(key) == value:
            return
        prefs[key] = value
        try:
            staged.save()
        except (OSError, ValueError) as exc:
            self._bound_project = None
            self.on_show()
            QMessageBox.warning(self, "分析参数未保存", str(exc))
            return
        project.assistant_data, project._saved_bytes = staged.assistant_data, staged._saved_bytes
        self._update_workspace()
        self.ctx.statusBar().showMessage(f"已保存{self.page_key}分析设置。", 3500)

    def on_show(self):
        from .project_bridge import put_control
        super().on_show()
        self._loading_settings = True
        try:
            preferences = self._preferences()
            if self._bound_project is not self.ctx.project:
                self._bound_project = self.ctx.project
                for name, default in self._defaults.items():
                    if name in ("scope", "test", "label"):
                        continue
                    value = preferences.get(self._keys.get(name, name), default)
                    put_control(getattr(self, name), value)
                    if name == "do_stat":
                        self._cluster_requested = value
                for name in ("conds", "classes", "label", "test", "scope"):
                    widget = getattr(self, name, None)
                    if widget is not None:
                        with QSignalBlocker(widget):
                            widget.clear()
            refresh_scope(self.scope, self.record_scope or self.ctx.project, include_records=not self.record_scope)
            if self._scope_project is not self.ctx.project:
                self._requested_scope = None
            if self._requested_scope and self.ctx.project and not self.record_scope:
                with QSignalBlocker(self.scope):
                    self.scope.setCurrentIndex(self._requested_index(*self._requested_scope))
            elif not self.record_scope and "scope" in preferences:
                saved = preferences["scope"]
                index = (self.scope.findData(saved.get("record"), Qt.UserRole+1) if isinstance(saved, dict)
                         else self.scope.findData(saved))
                if index >= 0:
                    with QSignalBlocker(self.scope):
                        self.scope.setCurrentIndex(index)
            self.scope.setToolTip(self.scope.currentText())
        finally:
            self._loading_settings = False

    def run_analysis(self, title, project, settings, work):
        scope = settings["scope"]
        subjects = [s for s in project.done_subjects() if scope == GROUP or s.name == scope]
        sources = tuple((s.name, s.epochs_file, tuple(r.id for r in s.recordings)) for s in subjects)
        key = (title, sources, json.dumps(settings, ensure_ascii=False, sort_keys=True))
        inputs = self._inputs()

        def show_result(res):
            res.report_key = key
            res.params.setdefault("范围", scope)
            if scope != GROUP and len(sources) == 1 and sources[0][2]:
                res.params.setdefault("记录", "、".join(sources[0][2]))
            self.ctx.add_report(res)
            self._result_entry = self.ctx.reports[-1]
            self._result_inputs = inputs
            self._failed_inputs = None
            self.view.reset()
            self._update_workspace()

        def failed(_):
            self._failed_inputs = inputs
            self._update_workspace()

        return self.run(title, work, show_result, on_error=failed)


class _ConditionPage(_AnalysisPage):
    max_conditions = None
    all_channels_by_default = False

    def select_channels(self):
        import mne
        if not self.need_project():
            return
        project, scope, conditions = self.project, self.scope.currentData(), self.conds.checked()
        before = self.ch.text()
        def read():
            subjects = analysis._subjects(project, scope, conditions, log=log)
            groups = [[epochs.ch_names[i] for i in mne.pick_types(epochs.info, meg=False, eeg=True)]
                      for _, epochs in subjects]
            shared = set.intersection(*({name.casefold() for name in group} for group in groups))
            return groups[0], [name for name in groups[0] if name.casefold() in shared]
        def show(result):
            def current():
                return (self.ctx.stack.currentWidget() is self and self.project is project and
                        self.scope.currentData() == scope and self.conds.checked() == conditions and self.ch.text() == before)
            if not current():
                return
            first, shared = result
            exact = {name.casefold():name for name in shared}
            selected = []
            for name, literal in channel_tokens(before):
                if not literal and name.isdigit() and 0 < int(name) <= len(first):
                    name = first[int(name)-1]
                if name.casefold() in exact:
                    selected.append(exact[name.casefold()])
            if self.all_channels_by_default:
                if not before.strip():
                    selected = shared
                description = self.scope.currentText() + " · 选择要计算连接的 EEG 通道，至少选两个。"
                hint = "通道栏留空时，使用全部可用 EEG 通道。"
            else:
                description = self.scope.currentText() + " · 勾选参与平均的 EEG 通道。"
                hint = "留空将由分析程序自动选择一个通道。"
            if scope == GROUP:
                description += "这里只显示参与分析的被试共有的通道。"
            dialog = ChannelPicker(self, "选择分析通道", description + hint, shared, ["eeg"] * len(shared), selected)
            if dialog.exec() and current():
                chosen = dialog.selected_names()
                use_default = self.all_channels_by_default and chosen == shared
                self.ch.setText("" if use_default else format_channels(chosen))
        return self.ctx.runner.run("读取分析范围内的 EEG 通道", read, show)

    def _add_condition_picker(self, section, caption, height):
        self.conds = section.row(caption, CheckList(height))
        self.selection_status = section.widget(label("", "Sub"))
        self.selection_status.setWordWrap(True)
        self.conds.changed.connect(self._selection_changed)

    def on_show(self):
        super().on_show()
        self._fill_conds()

    def _fill_conds(self):
        scope = self.scope.currentData()
        project = self.project
        counts = project.condition_counts(scope) if project and scope is not None else {}
        previous = self.conds.checked()
        keep_empty = (not previous and self.conds.count() > 0
                      and getattr(self, "_condition_scope", None) == (project, scope))
        self._condition_scope = (project, scope)
        record_id = self.selected_record_id()
        if self.record_scope and scope not in (None, GROUP):
            records = project.get(scope).recordings
            if len(records) == 1:
                record_id = records[0].id
        items, selected = self.condition_menu(counts, scope, record_id, previous, keep_empty)
        self._condition_counts = counts
        self.conds.set_items(items, checked=selected, default_all=False)

    def condition_menu(self, counts, scope, record_id=None, previous=(), keep_empty=False):
        """Use the same available checks in the window and in assistant workflow previews."""
        coverage, trials = {}, {}
        for row in counts.values():
            for name, n in row.items():
                coverage[name] = coverage.get(name, 0) + 1
                trials[name] = trials.get(name, 0) + n
        names = sorted(coverage, key=coverage.get, reverse=True)
        items = [(name, (f"{coverage[name]}/{len(counts)} 人 · " if scope == GROUP else "")
                  + f"{trials[name]} 个试次") for name in names]
        saved = self._preferences().get("conds", {}).get(scope)
        if record_id:
            subject = self.ctx.project.get_rec(record_id)[0]
            if len(subject.recordings) > 1:
                by_record = self._preferences().get("record_conditions", {})
                if record_id in by_record:
                    saved = by_record[record_id]
                elif saved and not any(name in coverage for name in saved):
                    saved = None
            # Selections left in another record's controls must not seed this run.
            previous, keep_empty = (), False
        selected = [name for name in (previous if saved is None else saved) if name in coverage]
        if names and not selected and not keep_empty and saved is None and self.page_key != "时频":
            first = names[0]
            selected = [first]
            # 第二个默认条件需在同一批被试中出现，且不能重复选入第一个条件下的试次。
            shared = set.intersection(*(set(row) for row in counts.values() if first in row))
            first_tags = set(first.split("/"))
            matching = [set(name.split("/")) for name in names if first_tags.issubset(name.split("/"))]
            for name in names[1:]:
                tags = set(name.split("/"))
                if name in shared and not any(tags <= event for event in matching):
                    selected.append(name)
                    break
        return items, selected

    def _participating_rows(self):
        selected = self.conds.checked()
        return [row for row in self._condition_counts.values() if all(c in row for c in selected)] if selected else []

    def _channel_problem(self):
        return ""

    def _selection_changed(self):
        n = len(self.conds.checked())
        count = f"已选 {n} 个条件" if self.max_conditions is None else f"已选 {n} 个条件，最多 {self.max_conditions} 个"
        if not self.conds.count():
            reason = "当前范围没有保留下来的试次，请检查分段结果。"
        elif not n:
            reason = "请勾选至少 1 个条件。"
        elif self.max_conditions and n > self.max_conditions:
            reason = f"请取消勾选 {n - self.max_conditions} 个条件。"
        elif not self._participating_rows():
            reason = "没有被试同时保留这些条件，请调整范围或勾选项。"
        else:
            reason = self._channel_problem()
        self.selection_status.setText(f"{count}。{reason}" if reason else count)
        self.run_btn.setEnabled(not reason)
        self.run_btn.setToolTip(reason)
        self._update_workspace()

    def _stat_level(self):
        rows = self._participating_rows()
        if len(rows) >= 2:
            return "group"
        if rows and all(rows[0][c] >= 2 for c in self.conds.checked()):
            return "trial"
        return None


class ConnectivityPage(_ConditionPage):
    page_key = "功能连接"
    all_channels_by_default = True
    result_view_type = NetworkResultView
    title = "电极连接图谱"
    subtitle = "在标准大脑上比较不同实验条件下的头皮电极连接。"
    icon_name = "mdi6.graph-outline"
    empty_title = "绘制电极之间的连接"
    empty_body = "选择分段和条件后绘图。可以旋转大脑、调节脑表面的透明度，或导出各条件的平面图和连接矩阵。"

    def __init__(self, ctx):
        super().__init__(ctx)
        section = self.section("绘图设置")
        self._add_condition_picker(section, "实验条件", 120)
        self.ch = channel_field(section, "EEG 通道", line("", "全部可用 EEG 通道"),
                                "选择通道…", self.select_channels)
        self.max_edges = section.row("图中最多连线数", ispin(60, 1, 65536))
        self.max_edges.setAccessibleName("图中最多连线数")
        section.widget(label("图中优先显示连接强度最高的电极对。调整连线数只改变绘图，完整矩阵仍可导出。",
                             "Sub", wrap=True))
        self.end_side()
        self.run_btn = btn("绘制连接图", self.go, "primary", "mdi6.play")
        self.action_row(self.export_result, self.run_btn)
        self.scope.currentIndexChanged.connect(self._fill_conds)
        self.ch.textChanged.connect(self._selection_changed)

    def _channel_problem(self):
        channels = {name.casefold() for name, _ in channel_tokens(self.ch.text())}
        if self.ch.text().strip() and len(channels) < 2:
            return "请至少选两个 EEG 通道，或清空通道栏以使用全部可用通道。"
        return ""

    def go(self):
        if not self.need_project() or not self.run_btn.isEnabled():
            return
        from ..core.connectivity import functional_connectivity
        project = self.project
        settings = dict(scope=self.scope.currentData(), conditions=self.conds.checked(),
                        channels=self.ch.text().strip(), max_edges=self.max_edges.value())
        return self.run_analysis("功能连接", project, settings,
                                 lambda: functional_connectivity(project, log=log, **settings))


# ====================================================================== ERP
class ERPPage(_ConditionPage):
    page_key = "ERP"
    title = "ERP 事件相关电位"
    subtitle = "观察事件发生前后的平均脑电反应，也可以比较不同实验条件。"
    icon_name = "mdi6.sine-wave"
    empty_title = "看看大脑对刺激的反应"
    empty_body = "运行后可查看各条件的平均波形，以及所选时间窗内的平均振幅。"

    def __init__(self, ctx):
        super().__init__(ctx)
        s = self.section("数据")
        self._add_condition_picker(s, "条件", 120)
        s = self.section("通道与时间")
        self.ch = channel_field(s, "通道", line("Pz, Cz", "名字或序号，多个取平均"), "选择通道…", self.select_channels)
        self.w0, self.w1 = fspin(-0.2, -60, 60, 0.1, 3, " s"), fspin(0.8, -60, 60, 0.1, 3, " s")
        s.row("显示", _pair(self.w0, self.w1))
        self.m0, self.m1 = fspin(0.3, -60, 60, 0.05, 3, " s"), fspin(0.5, -60, 60, 0.05, 3, " s")
        s.row("指标时间窗", _pair(self.m0, self.m1))
        self.topo = s.row("地形图时刻", line("auto", "auto = 自动找峰值；或 0.1, 0.4"))
        s = self.section("统计检验")
        self.test = s.row("方法", combo([]))
        self.corr = s.row("多重比较", combo(stats.CORRECTIONS, "FDR"))
        self.alpha = s.row("p 阈值", fspin(0.05, 0.0001, 0.5, 0.01, 3))
        self.niter = s.row("置换次数", ispin(1000, 50, 100000, 100))
        self.levels = s.row("两因素水平", line("2, 2", "条件按 A1B1、A1B2、A2B1、A2B2 排"))
        self.end_side()
        self.run_btn = btn("运行 ERP 分析", self.go, "primary", "mdi6.play")
        self.action_row(self.export_result, self.run_btn)
        self.scope.currentIndexChanged.connect(self._fill_conds)
        self.conds.changed.connect(self._tests)

    def _tests(self):
        with QSignalBlocker(self.test):
            self._fill_tests()
        self._update_workspace()

    def _fill_tests(self):
        k = len(self.conds.checked())
        level = self._stat_level()
        cur = self._preferences().get("test", self.test.currentText())
        keep_none = cur == "不做检验" and ("test" in self._preferences() or self.test.count() > 1)
        self.test.clear()
        self.test.addItem("不做检验")
        items = stats.tests_for(k, level) if level else []
        self.test.addItems(items)
        self.test.setEnabled(bool(items))
        self.test.setToolTip("" if items else "所选条件的有效样本不足，仅展示描述性结果。")
        if cur in items or keep_none:
            self.test.setCurrentText(cur)
        elif items:
            pref = [x for x in items if x.startswith("cluster")]
            self.test.setCurrentText(pref[0] if pref else items[0])

    def go(self):
        if not self.need_project() or not self.run_btn.isEnabled():
            return
        args = dict(scope=self.scope.currentData(), conditions=self.conds.checked(), channels=self.ch.text(),
                    win=(self.w0.value(), self.w1.value()), metric_win=(self.m0.value(), self.m1.value()),
                    test=self.test.currentText(), correction=self.corr.currentText(), alpha=self.alpha.value(),
                    n_iter=self.niter.value(), cluster_p=self.alpha.value(),
                    factor_levels=[int(x) for x in parse_floats(self.levels.text())] or None,
                    topo_times=self.topo.text().strip())
        p = self.project
        return self.run_analysis("ERP 分析", p, args, lambda: analysis.erp(p, log=log, **args))


# ====================================================================== 时频
class TFRPage(_ConditionPage):
    page_key = "时频"
    max_conditions = 2
    title = "时频与频谱"
    subtitle = "查看全部分段的平均变化、比较实验条件，或沿整条连续记录查看频谱。"
    icon_name = "mdi6.chart-bell-curve-cumulative"
    empty_title = "节律的起伏，一目了然"
    empty_body = "运行后可查看时间与频率上的功率变化。比较两个条件时，会另外生成差异图。"

    def __init__(self, ctx):
        super().__init__(ctx)
        s = self.section("数据")
        self.source_mode = combo(["分段数据", "整条连续记录"])
        self.source_mode.setAccessibleName("时频输入")
        self.raw_records = QComboBox()
        self.raw_records.setAccessibleName("连续记录")
        self.scope_caption = self.context_row.itemAt(0).widget()
        self.context_row.insertWidget(0, self.source_mode)
        self.context_row.insertWidget(3, self.raw_records, 1)
        self._add_condition_picker(s, "按条件查看（可选 1–2 个）", 110)
        self.pool_btn = s.widget(btn("合并全部分段", self.pool_epochs))
        self.data_form = s.form
        self.ch = channel_field(s, "通道", line("", "自动选择一个 EEG 通道，多个取平均"), "选择通道…", self.select_channels)
        s = self.section("频率与时间")
        self.f0, self.f1 = fspin(4, 0.5, 500, 1, 1, " Hz"), fspin(30, 1, 1000, 1, 1, " Hz")
        s.row("频率", _pair(self.f0, self.f1))
        self.fs = s.row("频率步长", fspin(2, 0.1, 50, 0.5, 1, " Hz"))
        self.div = s.row("n_cycles = 频率 /", fspin(2, 0.1, 50, 0.5, 1))
        self.normalization = s.row("功率表示", combo(["自动", "相对基线", "绝对功率"]))
        self.normalization.setToolTip("自动模式在分段完整覆盖所设基线时做基线校正，否则显示绝对功率。")
        self.b0, self.b1 = fspin(-0.4, -60, 60, 0.05, 3, " s"), fspin(-0.1, -60, 60, 0.05, 3, " s")
        s.row("基线", _pair(self.b0, self.b1))
        self.w0, self.w1 = fspin(-0.2, -60, 60, 0.1, 3, " s"), fspin(0.8, -60, 60, 0.1, 3, " s")
        s.row("显示", _pair(self.w0, self.w1))
        self.decim = s.row("降采样倍数", ispin(2, 1, 20))
        self.epoch_rows = [(s.form, w) for w in (self.div, self.normalization, self.b0.parentWidget(), self.w0.parentWidget(), self.decim)]
        s = self.section("指标与统计")
        self.mb0, self.mb1 = fspin(8, 0.5, 500, 1, 1, " Hz"), fspin(12, 0.5, 500, 1, 1, " Hz")
        s.row("指标频段", _pair(self.mb0, self.mb1))
        self.mt0, self.mt1 = fspin(0.2, -60, 60, 0.05, 3, " s"), fspin(0.6, -60, 60, 0.05, 3, " s")
        s.row("指标时间窗", _pair(self.mt0, self.mt1))
        self.do_stat = s.widget(checkbox("cluster 置换检验", True))
        self._cluster_requested = True
        self.do_stat.clicked.connect(self._remember_cluster)
        self.p = s.row("p 阈值", fspin(0.05, 0.0001, 0.5, 0.01, 3))
        self.niter = s.row("置换次数", ispin(500, 50, 100000, 100))
        self.end_side()
        self.run_btn = btn("运行时频分析", self.go, "primary", "mdi6.play")
        self.action_row(self.export_result, self.run_btn)
        self.scope.currentIndexChanged.connect(self._fill_conds)
        self.conds.changed.connect(self._stats_changed)
        self.source_mode.currentIndexChanged.connect(self._source_changed)
        self.raw_records.currentIndexChanged.connect(self._source_changed)
        self.raw_records.hide()

    def is_continuous(self):
        return not self.record_scope and self.source_mode.currentIndex() == 1

    def pool_epochs(self):
        with QSignalBlocker(self.conds):
            for i in range(self.conds.count()):
                self.conds.item(i).setCheckState(Qt.Unchecked)
        self._save_control("conds")
        self.conds.changed.emit()

    def navigation_scope(self):
        if self.is_continuous() and self.raw_records.currentData():
            rid = self.raw_records.currentData()
            if self.ctx.project and any(r.id == rid for _, r in self.ctx.project.recordings()):
                return self.ctx.project.get_rec(rid)[0].name, rid
        return super().navigation_scope()

    def on_show(self):
        project = self.ctx.project
        preferred = (self._requested_scope[1] if self._requested_scope and self._scope_project is project
                     else self.raw_records.currentData())
        if not preferred and hasattr(self.ctx, "pages") and "预处理" in self.ctx.pages:
            preferred = self.ctx.pages["预处理"].recs.currentData()
        with QSignalBlocker(self.raw_records):
            self.raw_records.clear()
            for subject, rec in project.recordings() if project else []:
                self.raw_records.addItem(f"{subject.name} · {rec.id}", rec.id)
            idx = self.raw_records.findData(preferred)
            self.raw_records.setCurrentIndex(idx if idx >= 0 else 0)
        if self.record_scope and self.source_mode.currentIndex():
            with QSignalBlocker(self.source_mode):
                self.source_mode.setCurrentIndex(0)
        super().on_show()
        self._source_changed()

    def _source_changed(self):
        raw = self.is_continuous()
        self.raw_records.setVisible(raw)
        self.scope.setVisible(not raw)
        self.scope_caption.setText("连续记录" if raw else "分析范围")
        for w in (self.conds, self.selection_status, self.pool_btn):
            self.data_form.setRowVisible(w, not raw)
        for form, w in self.epoch_rows:
            form.setRowVisible(w, not raw)
        self.group_picker.model().item(2).setEnabled(not raw)
        if raw and self.group_picker.currentIndex() == 2:
            self.group_picker.setCurrentIndex(0)
        self.run_btn.setText("运行整条记录时频" if raw else "运行时频分析")
        self._selection_changed()

    def _choose_input(self):
        if self.is_continuous() and self.raw_records.count():
            self.show_settings(True)
        else:
            super()._choose_input()

    def _inputs(self):
        if self.is_continuous() and self.raw_records.currentData():
            from ..core.continuous_tfr import source_signature
            rid = self.raw_records.currentData()
            return (self.ctx.project, rid, source_signature(self.ctx.project, rid),
                    self.ch.text(), self.f0.value(), self.f1.value(), self.fs.value())
        return super()._inputs()

    def _update_workspace(self):
        super()._update_workspace()
        empty = self.view.empty
        if self.is_continuous():
            empty.heading.setText("整条连续记录的时频图" if self.raw_records.count() else "先导入连续记录")
            empty.description.setText("按记录开始后的秒数显示功率谱密度。保留原时间轴，已标记坏段涉及的时间窗会跳过。")
            self.prompt_button.setText("选择通道与频率" if self.raw_records.count() else "去项目导入数据")
        elif self.scope.currentIndex() >= 0 and not self.conds.checked():
            empty.heading.setText("将合并全部保留分段")
            empty.description.setText("每个试次计入一次，查看平均功率随分段内时间的变化。也可以勾选条件生成单独的图。")
            self.prompt_button.setText("选择条件或通道")

    def _selection_changed(self):
        if self.is_continuous() or (self.scope.currentIndex() >= 0 and not self.conds.checked() and self.conds.count()):
            ready = self.raw_records.currentData() is not None if self.is_continuous() else True
            self.run_btn.setEnabled(ready)
            self.run_btn.setToolTip("" if ready else "请先导入连续记录。")
            self.selection_status.setText("合并全部保留分段，每个试次只计一次。")
            self.pool_btn.setEnabled(False)
            self._update_workspace()
        else:
            self.pool_btn.setEnabled(bool(self.conds.checked()))
            super()._selection_changed()

    def _stat_level(self):
        if self.conds.checked():
            return super()._stat_level()
        counts = list(self._condition_counts.values())
        if len(counts) >= 2:
            return "group"
        if counts:
            ep = self.project.epoch_header(next(iter(self._condition_counts)))
            return "trial" if len(ep.events) >= 2 else None
        return None

    def select_channels(self):
        if not self.is_continuous():
            return super().select_channels()
        from ..core.continuous_tfr import record_channels
        project, rid = self.ctx.project, self.raw_records.currentData()
        if not rid:
            return
        def show(names):
            if self.ctx.project is project and self.is_continuous() and self.raw_records.currentData() == rid:
                selected = [n for n, _ in channel_tokens(self.ch.text())]
                dialog = ChannelPicker(self, "选择分析通道", rid, names, ["eeg"] * len(names), selected)
                if dialog.exec():
                    self.ch.setText(format_channels(dialog.selected_names()))
        return self.ctx.runner.run("读取连续记录的通道", lambda: record_channels(project, rid, log), show)

    def _remember_cluster(self, checked):
        self._cluster_requested = checked

    def _stats_changed(self):
        available = self._stat_level() is not None
        with QSignalBlocker(self.do_stat):
            self.do_stat.setChecked(available and self._cluster_requested)
        self.do_stat.setEnabled(available)
        self.do_stat.setToolTip("" if available else "所选条件的有效样本不足，仅展示描述性结果。")
        self._update_workspace()

    def go(self):
        if not self.need_project(need_done=not self.is_continuous()) or not self.run_btn.isEnabled():
            return
        if self.is_continuous():
            from ..core.continuous_tfr import continuous_tfr
            project, rid = self.ctx.project, self.raw_records.currentData()
            settings = dict(scope=rid, channels=self.ch.text(), fmin=self.f0.value(), fmax=self.f1.value(), fstep=self.fs.value())
            return self.run_analysis("整条连续记录时频", project, settings,
                                     lambda: continuous_tfr(project, log=log, **settings))
        p = self.project
        a = dict(scope=self.scope.currentData(), conditions=self.conds.checked(), channels=self.ch.text(),
                 fmin=self.f0.value(), fmax=self.f1.value(), fstep=self.fs.value(), cycles_div=self.div.value(),
                 baseline=(self.b0.value(), self.b1.value()), win=(self.w0.value(), self.w1.value()),
                 metric_band=(self.mb0.value(), self.mb1.value()), metric_win=(self.mt0.value(), self.mt1.value()),
                 do_stats=self.do_stat.isChecked(), p=self.p.value(), cluster_p=self.p.value(),
                 n_iter=self.niter.value(), decim=self.decim.value(), normalization=self.normalization.currentText())
        return self.run_analysis("时频分析", p, a, lambda: analysis.tfr(p, log=log, **a))


# ====================================================================== 解码 / RSA 共用的数据选择
class _LabelPage(_AnalysisPage):
    min_classes = 2

    def _data_section(self):
        s = self.section("数据与标签")
        self.label = s.row("标签", combo([]))
        self.classes = s.row("类别", CheckList(140))
        self.selection_status = s.widget(label("", "Sub", wrap=True))
        self.label.currentTextChanged.connect(self._classes)
        self.scope.currentIndexChanged.connect(self._scope_changed)

    def _stats_section(self, stats_t=(0.0, 1.0)):
        s = self.group_statistics = self.section("组水平统计检验")
        self.cluster = s.widget(checkbox("cluster 置换检验（否则逐点 t 检验）", True))
        self.p = s.row("p 阈值", fspin(0.05, 0.0001, 0.5, 0.01, 3))
        self.niter = s.row("置换次数", ispin(1000, 50, 100000, 100))
        self.s0, self.s1 = fspin(stats_t[0], -60, 60, 0.1, 3, " s"), fspin(stats_t[1], -60, 60, 0.1, 3, " s")
        s.row("检验时间段", _pair(self.s0, self.s1))

    def on_show(self):
        super().on_show()
        self._scope_changed()

    def _scope_changed(self):
        p = self.project
        scope = self.scope.currentData()
        self.group_statistics.setEnabled(scope == GROUP)
        if p and scope is not None and p.done_subjects():
            rid = self.selected_record_id()
            cur = self._preferences().get("record_labels" if rid else "label", {}).get(rid or scope, self.label.currentText())
            self.label.blockSignals(True)
            self.label.clear()
            cols = p.label_columns(scope)
            self.label.addItems(cols)
            if cur in cols:
                self.label.setCurrentText(cur)
            elif len(cols) > 1:
                self.label.setCurrentIndex(1)
            self.label.blockSignals(False)
            self._classes()
        else:
            with QSignalBlocker(self.label):
                self.label.clear()
            self.classes.set_items([])

    def _classes(self):
        p = self.project
        if p and self.scope.currentIndex() >= 0 and p.done_subjects() and self.label.currentText():
            names = label_values(p, self.label.currentText(), self.scope.currentData())
            selected = self._preferences().get("classes", {}).get(self._selection_key("classes"))
            self.classes.set_items(names, checked=names if selected is None else selected, default_all=False)

    def _data_settings(self):
        return dict(scope=self.scope.currentData(), label=self.label.currentText(), classes=self.classes.checked())

    def _check_input(self):
        n = len(self.classes.checked())
        model_problem = self._model_problem(n) if n >= self.min_classes else ""
        self._needs_model = bool(model_problem)
        reason = model_problem if n >= self.min_classes else f"请在同一标签下勾选至少 {self.min_classes} 个类别。"
        self.selection_status.setText(reason or f"已选 {n} 个类别。")
        self.run_btn.setEnabled(not reason)
        self.run_btn.setToolTip(reason)
        self._update_workspace()

    def _model_problem(self, n):
        return ""


class DecodePage(_LabelPage):
    METHODS = ("逐时间点解码", "跨时间泛化", "反向编码模型 IEM")
    EXPLANATIONS = {
        "逐时间点解码": "在每个时间窗训练和测试线性支持向量机（SVM），用未参与训练的试次估计分类正确率。",
        "跨时间泛化": "在一个时间窗训练线性支持向量机（SVM），再用其他时间窗的留出试次测试，比较脑电模式能维持多久。",
        "反向编码模型 IEM": "从脑电重建朝向等有序特征。按列表顺序将类别视为等间距的等级，用置换基准与实际预测误差的差值评估重建效果。",
    }
    page_key = "解码"
    title = "解码与反向编码"
    subtitle = "检验脑电模式能否区分刺激类别，或重建连续的刺激特征。"
    icon_name = "mdi6.brain"
    empty_title = "大脑在什么时候“知道”了答案"
    empty_body = "默认用交叉验证估计区分类别的正确率。训练与测试使用不同的试次。"

    def __init__(self, ctx):
        super().__init__(ctx)
        self._data_section()
        s = self.section("方法与参数")
        self.method_form = s.form
        self.method = s.row("算法", combo(list(self.METHODS)))
        self.navg = s.row("每组平均试次数", ispin(1, 1, 200))
        self.win = s.row("时间窗（采样点）", ispin(5, 1, 500))
        self.step = s.row("步长（采样点）", ispin(5, 1, 500))
        self.folds = s.row("交叉验证折数", ispin(3, 2, 20))
        self.reps = s.row("重复次数", ispin(5, 1, 100))
        self.circ = s.widget(checkbox("特征是环形的（如朝向或角度）", True))
        self.nperm = s.row("IEM 置换次数", ispin(2000, 100, 100000, 500))
        self.jobs = s.row("并行线程", ispin(1, 1, max(1, os.cpu_count() or 1)))
        self._stats_section()
        self.end_side()
        self.run_btn = btn("运行解码", self.go, "primary", "mdi6.play")
        self.action_row(self.export_result, self.run_btn)
        self.classes.changed.connect(self._check_input)
        self.method.currentTextChanged.connect(self._display_method)
        self._display_method()

    def select_method(self, method):
        """Open a local algorithm without running it or editing project preferences."""
        if method not in self.METHODS:
            raise ValueError(f"未知的分析算法：{method}")
        with QSignalBlocker(self.method):
            self.method.setCurrentText(method)
        self._display_method()

    def _display_method(self):
        method = self.method.currentText()
        iem = method == "反向编码模型 IEM"
        self.heading.setText(method)
        self.sub.setText(self.EXPLANATIONS[method])
        for field in (self.navg, self.step, self.reps, self.jobs):
            self.method_form.setRowVisible(field, not iem)
        for field in (self.circ, self.nperm):
            self.method_form.setRowVisible(field, iem)
        for field in (self.cluster, self.niter, self.s0.parentWidget()):
            self.group_statistics.form.setRowVisible(field, not iem)
        self.cluster.setText("检验跨时间泛化矩阵中的显著簇" if method == "跨时间泛化" else
                             "cluster 置换检验（否则逐点 t 检验）")
        self.run_btn.setText("运行" + method)
        self._check_input()

    def result_guide(self):
        return {"逐时间点解码": "运行后可查看正确率随时间变化的曲线，并与机会水平比较。",
                "跨时间泛化": "横轴与纵轴分别对应测试和训练时间，颜色表示分类正确率。",
                "反向编码模型 IEM": "请选择有自然顺序的标签。结果以类别步长为单位，正值表示实际重建优于置换基准。"}[self.method.currentText()]

    def go(self):
        if not self.need_project():
            return
        if not self.run_btn.isEnabled():
            return
        project, data = self.project, self._data_settings()
        a = dict(method=self.method.currentText(), navg=self.navg.value(), time_win=self.win.value(),
                 time_step=self.step.value(), nfolds=self.folds.value(), nrepeats=self.reps.value(),
                 use_cluster=self.cluster.isChecked(), p=self.p.value(), cluster_p=self.p.value(),
                 n_iter=self.niter.value(), stats_time=(self.s0.value(), self.s1.value()),
                 circular=self.circ.isChecked(), num_perm=self.nperm.value(), n_jobs=self.jobs.value())
        return self.run_analysis(a["method"], project, {**data, **a},
                                 lambda: analysis.decode(analysis.decoding_data(project, **data, log=log), log=log, **a))


class RSAPage(_LabelPage):
    min_classes = 3
    page_key = "RSA"
    title = "表征相似性分析"
    subtitle = "比较不同类别的脑电差异，检验这些差异与研究假设中的排列是否一致。"
    icon_name = "mdi6.dots-grid"
    empty_title = "大脑怎样组织这些类别"
    empty_body = "运行前请在「模型与参数」中确认类别顺序与假设模型一致。结果为脑电距离和模型距离的相关。"

    def __init__(self, ctx):
        super().__init__(ctx)
        self._data_section()
        s = self.section("模型与参数")
        self.kind = s.row("模型 RDM", combo(["环形距离（如朝向、位置）", "线性距离", "类别是否相同（0/1）", "从文件读取"]))
        self.mfile = s.row("模型文件", line("", "n×n 矩阵 .npy / .txt / .csv"))
        s.widget(btn("选择模型文件…", self._pick, "ghost", "mdi6.folder-open-outline"))
        self.win = s.row("时间窗（采样点）", ispin(5, 1, 500))
        self.step = s.row("步长（采样点）", ispin(5, 1, 500))
        self.dist = s.row("RDM 距离", combo(list(advanced.RDM_METHODS)))
        self._stats_section()
        self.end_side()
        self.run_btn = btn("运行 RSA", self.go, "primary", "mdi6.play")
        self.action_row(self.export_result, self.run_btn)
        self.classes.changed.connect(self._check_input)
        self.kind.currentIndexChanged.connect(self._check_input)
        self.mfile.textChanged.connect(self._check_input)

    def _pick(self):
        p, _ = QFileDialog.getOpenFileName(self, "模型 RDM", "", "矩阵 (*.npy *.txt *.csv);;所有文件 (*)")
        if p:
            self.mfile.setText(p)
            self.kind.setCurrentText("从文件读取")

    def _model_problem(self, n):
        name = self.kind.currentText()
        if name == "类别是否相同（0/1）" or (name.startswith("环形距离") and n == 3):
            return "该模型中每一对类别的距离都相同，无法计算相关。请在「模型与参数」选择符合研究假设的距离模型。"
        if name == "从文件读取" and not os.path.isfile(self.mfile.text().strip()):
            return "请在「模型与参数」选择已有的类别距离矩阵文件。"
        return ""

    def go(self):
        if not self.need_project() or not self.run_btn.isEnabled():
            return
        project, data = self.project, self._data_settings()
        a = dict(model_kind=self.kind.currentText(), model_file=self.mfile.text().strip(), time_win=self.win.value(),
                 time_step=self.step.value(), distance=self.dist.currentText(), use_cluster=self.cluster.isChecked(),
                 p=self.p.value(), cluster_p=self.p.value(), n_iter=self.niter.value(),
                 stats_time=(self.s0.value(), self.s1.value()))
        if a["model_kind"] == "从文件读取":
            import numpy as np
            try:
                model = advanced.model_rdm(a["model_kind"], len(data["classes"]), a["model_file"])
                distances = model[np.triu_indices(len(model), k=1)]
                if not np.all(np.isfinite(distances)) or np.unique(distances).size < 2:
                    raise ValueError("类别之间至少需要两种不同的有限距离才能计算相关。请核对矩阵。")
            except (OSError, ValueError) as exc:
                QMessageBox.information(self, "检查模型文件", str(exc))
                return
        return self.run_analysis("RSA", project, {**data, **a},
                                 lambda: analysis.rsa(analysis.decoding_data(project, **data, log=log), log=log, **a))
