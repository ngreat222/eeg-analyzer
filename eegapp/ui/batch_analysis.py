"""Select epoched inputs, run independent analyses and keep each report on disk."""
import csv
from dataclasses import asdict
from datetime import datetime
from html import escape
import io
import json
from pathlib import Path
from threading import Event
from urllib.parse import quote
from uuid import uuid4

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView,
    QProgressBar, QScrollArea, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import APP_FULL_NAME, APP_NAME, __version__
from ..core.batch_analysis import BatchSettings, analyze_input, batch_inputs, input_options
from ..core.single import format_channels, channel_names
from .base import BasePage
from .channel_selection import ChannelPicker
from .common import fspin, line, log
from .report_page import export_new_report
from .widgets import Card, CheckList, btn, checkbox, hbox, label


def batch_root(project):
    return Path(project.folder) / "报告" / "批量分析"


def _write(path, data, encoding="utf-8"):
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_text(data, encoding=encoding)
    pending.replace(path)


def _save_summary(folder, state, metrics):
    data = io.StringIO(newline="")
    writer = csv.writer(data)
    writer.writerow(["被试", "记录或分段", "分析", "条件", "通道", "指标", "值", "说明"])
    writer.writerows(metrics)
    _write(folder / "指标汇总.csv", data.getvalue(), "utf-8-sig")
    body = []
    for row in state["jobs"]:
        report = row["report"]
        action = f'<a href="{quote(report)}">打开报告</a>' if report else escape(row["error"])
        cells = [escape(row[k]) for k in ("label", "description", "method", "status")] + [action]
        body.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    project_name = escape(state["project"])
    status = "已按要求停止" if state.get("stopped") else ("已结束" if state["finished"] else "结果随各项计算写入")
    index = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{project_name} · 批量分析 · {APP_NAME}</title>
<meta name="generator" content="{APP_NAME} {__version__}">
<style>body{{max-width:980px;margin:40px auto;padding:0 18px;font:16px/1.65 system-ui,sans-serif;color:#263528;background:#fafbf7}}
h1{{font-weight:600;margin-bottom:0}}table{{width:100%;border-collapse:collapse}}th,td{{padding:9px 6px;text-align:left;border-bottom:1px solid #d9dfd3;overflow-wrap:anywhere}}a{{color:#375e27}}</style>
<h1>{project_name} · 批量分析</h1><p>{escape(state['started'])} · {status}</p>
<p><a href="{quote('指标汇总.csv')}">下载各项指标汇总 CSV</a></p>
<table><thead><tr><th>记录或分段</th><th>来源</th><th>分析</th><th>状态</th><th>结果</th></tr></thead>
<tbody>{''.join(body)}</tbody></table>
<footer><small>{APP_NAME} · {APP_FULL_NAME}</small></footer></html>"""
    _write(folder / "index.html", index)
    _write(folder / "批次.json", json.dumps(state, ensure_ascii=False, indent=2))


def run_batch(project, inputs, methods, settings, progress, log_message=log, stop=None):
    """Publish each completed report atomically, keeping failures local to their own job."""
    from matplotlib import pyplot as plt

    if not inputs:
        raise ValueError("请先勾选一条已分段的数据。")
    settings.validate(methods)
    now = datetime.now()
    folder = batch_root(project) / f"批次_{now:%Y%m%d_%H%M%S}_{uuid4().hex[:8]}"
    folder.mkdir(parents=True)
    tasks = [(item, method) for item in inputs for method in methods]
    state = dict(project=project.name, started=now.isoformat(sep=" ", timespec="seconds"), finished=False, stopped=False,
                 settings=asdict(settings), jobs=[
                     dict(label=i.label, description=i.description, method=m, subject=i.subject,
                          record=i.record, input=i.path, status="等待", error="", report="") for i, m in tasks])
    metrics = []
    _save_summary(folder, state, metrics)
    for index, (item, method) in enumerate(tasks):
        if stop is not None and stop.is_set():
            state["stopped"] = True
            for skipped in state["jobs"][index:]:
                skipped.update(status="已跳过", error="用户已停止该批次")
            break
        row = state["jobs"][index]
        row["status"] = "运行中"
        progress(index, "运行中", "")
        log_message(f"批量分析 {index+1}/{len(tasks)} · {item.label} · {method}")
        results = []
        try:
            for result in analyze_input(item, method, settings, log_message):
                results.append(result)
            report = export_new_report(folder, item.label + " · " + method,
                                       [(datetime.now(), r) for r in results], prefix=f"{index+1:03d}_")
            row.update(status="完成", report=Path(report).relative_to(folder).as_posix())
            for result in results:
                metrics.extend([item.subject, item.record or item.subject, method, result.params.get("条件", ""),
                                result.params.get("通道", ""), *metric] for metric in result.metrics)
        except Exception as exc:
            row.update(status="失败", error=str(exc) or type(exc).__name__)
            log_message(f"⚠ {item.label} · {method}：{row['error']}")
        finally:
            for result in results:
                for _, figure in result.figures:
                    plt.close(figure)
            results.clear()
        _save_summary(folder, state, metrics)
        progress(index, row["status"], row["error"] or str(folder / row["report"]))
    state["finished"] = True
    _save_summary(folder, state, metrics)
    return folder


def _range_row(form, caption, limits, suffix):
    row = QWidget()
    fields = [fspin(value, -600 if suffix == " s" else 0.1, 1000, 0.05 if suffix == " s" else 1,
                    3 if suffix == " s" else 1, suffix) for value in limits]
    for field, side in zip(fields, ("起点", "终点")):
        field.setAccessibleName(caption + side)
    row.setLayout(hbox(fields[0], label("至", "Muted"), fields[1]))
    form.addRow(caption, row)
    return fields


class BatchParameters(QDialog):
    def __init__(self, parent, settings, options, methods, total):
        super().__init__(parent)
        self.setWindowTitle("批量分析 · 共用参数")
        self.resize(540, min(670, self.screen().availableGeometry().height()-70))
        conditions, self.names, errors = options
        self.methods = methods
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        form = QFormLayout(content)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        self.auto = checkbox("采用各条数据实际保留的全部条件", not settings.conditions)
        form.addRow("条件", self.auto)
        self.conditions = CheckList(140)
        self.conditions.set_items([(k, f"{v}/{total} 条数据") for k, v in conditions.items()],
                                  checked=settings.conditions, default_all=False)
        self.conditions.setVisible(not self.auto.isChecked())
        self.auto.toggled.connect(self.conditions.setHidden)
        form.addRow(self.conditions)
        self.pool_tfr = checkbox("合并本条数据的全部保留分段，生成一张时频图", settings.pool_tfr)
        if "时频" in methods:
            form.addRow("时频输入", self.pool_tfr)
        else:
            self.pool_tfr.hide()
        self.channels = line(settings.channels, "自动选择通道，也可输入通道名")
        choose = btn("选通道", self.select_channels)
        choose.setEnabled(bool(self.names))
        row = QWidget()
        row.setLayout(hbox(self.channels, choose))
        form.addRow("通道", row)
        self.metric = _range_row(form, "指标时间窗", settings.metric_win, " s")
        self.baseline = _range_row(form, "时频基线", settings.baseline, " s")
        self.freq = _range_row(form, "时频范围", settings.frequencies, " Hz")
        self.band = _range_row(form, "指标频段", settings.band, " Hz")
        for pair in (self.baseline, self.freq, self.band):
            form.setRowVisible(pair[0].parentWidget(), "时频" in methods)
        if errors:
            warning = label(f"{len(errors)} 条分段的条件和通道未能读取。", "Sub", wrap=True)
            warning.setToolTip("\n".join(errors))
            form.addRow(warning)
        self.error = label("", "Sub", wrap=True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("使用这些参数")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def select_channels(self):
        selected = channel_names(self.channels.text())
        dlg = ChannelPicker(self, "选择共用通道", "勾选各条可读分段中名称相同的通道。多个通道将取平均。",
                            self.names, ["eeg"] * len(self.names), selected)
        if dlg.exec():
            self.channels.setText(format_channels(dlg.selected_names()))

    def accept(self):
        conditions = () if self.auto.isChecked() else tuple(self.conditions.checked())
        if not self.auto.isChecked() and not conditions and ("ERP" in self.methods or not self.pool_tfr.isChecked()):
            self.error.setText("请勾选条件，或使用各条数据的全部条件。")
            return
        ends = [tuple(x.value() for x in pair) for pair in (self.metric, self.baseline, self.freq, self.band)]
        self.settings = BatchSettings(self.channels.text().strip(), conditions, *ends, pool_tfr=self.pool_tfr.isChecked())
        try:
            self.settings.validate(self.methods)
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        super().accept()


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
    return table


class BatchAnalysisPage(BasePage):
    title = "批量分析"
    subtitle = "给勾选的分段使用同一组设置。每条数据各自计算，并保存报告、图和数值。"
    advanced = Signal(int, str, str)

    def __init__(self, ctx):
        super().__init__(ctx, with_side=False)
        self.sources = []
        self.bound = None
        self.settings = BatchSettings()
        self.active = False
        self.stop = Event()
        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs)
        setup, results = QWidget(), QWidget()
        self.tabs.addTab(setup, "选择数据")
        self.tabs.addTab(results, "批次结果")
        left, right = QVBoxLayout(setup), QVBoxLayout(results)
        self.select_info = label("", "Sub", wrap=True)
        left.addLayout(hbox(self.select_info, "stretch", btn("全选", lambda: self.check_all(True)),
                            btn("清除选择", lambda: self.check_all(False))))
        self.input_table = _table(["记录或分段", "来源"])
        self.input_table.setAccessibleName("勾选批量分析数据")
        self.input_table.itemChanged.connect(self.selection_changed)
        left.addWidget(self.input_table, 1)
        options = Card("分析方法")
        self.erp_box = checkbox("ERP 事件相关电位", True)
        self.tfr_box = checkbox("时频分析")
        self.erp_box.toggled.connect(self.selection_changed)
        self.tfr_box.toggled.connect(self.selection_changed)
        self.parameter_button = btn("共用参数", self.edit_settings, None, "mdi6.tune-variant")
        options.add(hbox(self.erp_box, self.tfr_box, "stretch", self.parameter_button))
        self.parameters_text = options.add(label("", "Sub", wrap=True))
        left.addWidget(options)
        self.run_button = btn("开始批量分析", self.start_batch, "primary", "mdi6.play")
        left.addLayout(hbox("stretch", self.run_button))

        self.history = QComboBox()
        self.history.setAccessibleName("已保存的批次")
        self.history.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.history.setMinimumContentsLength(16)
        self.history.currentIndexChanged.connect(self.read_history)
        self.open_index = btn("打开整批报告", self.open_index_file)
        right.addLayout(hbox(label("批次", "Sub"), self.history, "stretch", self.open_index))
        self.status_text = label("", "Sub", wrap=True)
        right.addWidget(self.status_text)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        right.addWidget(self.progress)
        self.output_table = _table(["记录或分段", "分析", "状态", "结果"])
        self.output_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.output_table.setAccessibleName("各项分析结果")
        self.output_table.cellDoubleClicked.connect(lambda row, _col: self.open_row(row))
        self.output_table.itemSelectionChanged.connect(self.update_report_button)
        right.addWidget(self.output_table, 1)
        self.open_result = btn("打开选中报告", lambda: self.open_row(self.output_table.currentRow()))
        self.stop_button = btn("当前项完成后停止", self.request_stop)
        self.stop_button.hide()
        right.addLayout(hbox(self.stop_button, "stretch", self.open_result))
        self.advanced.connect(self.show_progress, Qt.QueuedConnection)
        self.history_folder = None
        self.on_show()

    def methods(self):
        return [name for name, control in (("ERP", self.erp_box), ("时频", self.tfr_box)) if control.isChecked()]

    def assistant_summary(self):
        return "\n\n".join(filter(None, [self.select_info.text(),
            "分析方法　" + ("、".join(self.methods()) or "尚未选择"),
            self.parameters_text.text(), self.status_text.text()]))

    def selected(self):
        return [source for i, source in enumerate(self.sources)
                if self.input_table.item(i, 0).checkState() == Qt.Checked]

    def check_all(self, checked):
        self.input_table.blockSignals(True)
        for i in range(self.input_table.rowCount()):
            self.input_table.item(i, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.input_table.blockSignals(False)
        self.selection_changed()

    def selection_changed(self, *_):
        count = len(self.selected())
        methods = self.methods()
        self.select_info.setText(f"已选 {count} / {len(self.sources)} 条数据" if self.sources
                                 else "先在「事件与分段」生成分段，或在「项目与数据」导入已有分段。")
        self.run_button.setEnabled(bool(count and methods))
        self.parameter_button.setEnabled(bool(count and methods))
        s = self.settings
        details = ["、".join(s.conditions) or "各条数据的全部条件", s.channels or "自动选通道",
                   f"指标时间窗 {s.metric_win[0]:g} 至 {s.metric_win[1]:g} s"]
        if "时频" in methods:
            if s.pool_tfr:
                details.append("时频合并全部保留分段")
            details.append(f"基线 {s.baseline[0]:g} 至 {s.baseline[1]:g} s")
        self.parameters_text.setText("　·　".join(details))

    def on_show(self):
        super().on_show()
        if self.active:
            return
        current = batch_inputs(self.project)
        changed_project = self.bound is not self.project
        if changed_project or self.sources != current:
            old = set(self.selected()) if not changed_project else set()
            if changed_project:
                self.settings = BatchSettings()
                self.tabs.setCurrentIndex(0)
            new_project_or_empty = changed_project or not self.sources
            self.bound, self.sources = self.project, current
            self.input_table.blockSignals(True)
            self.input_table.setRowCount(len(current))
            for i, item in enumerate(current):
                name = QTableWidgetItem(item.label)
                name.setToolTip(item.path)
                name.setFlags(name.flags() | Qt.ItemIsUserCheckable)
                checked = item.preferred if new_project_or_empty else item in old
                name.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                self.input_table.setItem(i, 0, name)
                self.input_table.setItem(i, 1, QTableWidgetItem(item.description))
            self.input_table.blockSignals(False)
        self.selection_changed()
        self.refresh_history()

    def edit_settings(self):
        sources, methods = self.selected(), self.methods()
        if not sources or not methods:
            return
        project = self.project

        def show(options):
            if self.project is not project:
                return
            dlg = BatchParameters(self, self.settings, options, methods, len(sources))
            if dlg.exec():
                self.settings = dlg.settings
                self.selection_changed()
        self.run("读取批量分析的条件与通道", lambda: input_options(sources), show)

    def start_batch(self):
        project, sources, methods, settings = self.project, self.selected(), self.methods(), self.settings
        if not project or not sources or not methods or self.active or self.ctx.runner.busy:
            return
        self.active = True
        self.stop.clear()
        self.tabs.setCurrentIndex(1)
        self.tabs.setTabEnabled(0, False)
        self.stop_button.setText("当前项完成后停止")
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.history.setEnabled(False)
        self.history.setCurrentIndex(-1)
        self.history.setPlaceholderText("本次运行")
        self.history_folder = None
        self.open_index.setEnabled(False)
        jobs = [(s.label, m) for s in sources for m in methods]
        self.output_table.setRowCount(len(jobs))
        for i, (source, method) in enumerate(jobs):
            for j, text in enumerate([source, method, "等待", ""]):
                self.output_table.setItem(i, j, QTableWidgetItem(text))
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self.progress.show()
        self.status_text.setText(f"正在运行 {len(jobs)} 项分析")
        self.update_report_button()

        def finish(folder=None):
            self.active = False
            self.stop_button.hide()
            self.tabs.setTabEnabled(0, True)
            self.history.setEnabled(True)
            self.progress.hide()
            self.refresh_history(folder)
            if folder is not None and self.project is project:
                self.ctx.pages["报告"].remember_export(project, folder / "index.html")
        return self.ctx.runner.run("批量分析", lambda: run_batch(project, sources, methods, settings,
                                                               self.advanced.emit, stop=self.stop),
                                   finish, lambda _: finish())

    def request_stop(self):
        if self.active:
            self.stop.set()
            self.stop_button.setText("已请求停止")
            self.stop_button.setEnabled(False)
            self.status_text.setText("正在完成当前项，后续尚未开始的项将跳过。")

    def show_progress(self, index, status, detail):
        if not self.active:
            return
        if status == "失败":
            self.ctx.runner.report_partial_error("批量分析", detail)
        self.output_table.item(index, 2).setText(status)
        cell = self.output_table.item(index, 3)
        cell.setText("打开报告" if status == "完成" else detail)
        cell.setToolTip(detail)
        if status == "完成":
            cell.setData(Qt.UserRole, detail)
            self.update_report_button()
        if status != "运行中":
            self.progress.setValue(index + 1)
        if not self.stop.is_set():
            self.status_text.setText(f"{self.output_table.item(index, 0).text()} · "
                                     f"{self.output_table.item(index, 1).text()} · {status}")

    def refresh_history(self, preferred=None):
        previous = preferred or self.history.currentData()
        root = batch_root(self.project) if self.project else None
        folders = sorted((root.glob("批次_*/批次.json") if root else []),
                         key=lambda path: path.stat().st_mtime, reverse=True)
        self.history.blockSignals(True)
        self.history.clear()
        for entry in folders:
            self.history.addItem(entry.parent.name.removeprefix("批次_"), str(entry.parent))
        index = self.history.findData(str(previous)) if previous else -1
        self.history.setCurrentIndex(max(index, 0))
        self.history.blockSignals(False)
        self.read_history()

    def read_history(self, *_):
        if self.active:
            return
        path = self.history.currentData()
        folder = Path(path) if path else None
        self.history_folder = folder
        self.open_index.setEnabled(bool(folder and (folder / "index.html").is_file()))
        self.output_table.setRowCount(0)
        self.update_report_button()
        if not folder:
            self.status_text.setText("运行批量分析后，可在这里重新打开各条报告。")
            return
        try:
            state = json.loads((folder / "批次.json").read_text(encoding="utf-8"))
            jobs = state["jobs"]
            self.output_table.setRowCount(len(jobs))
            completed = 0
            failed = 0
            skipped = 0
            for i, row in enumerate(jobs):
                status = row["status"]
                completed += status == "完成"
                failed += status == "失败"
                skipped += status == "已跳过"
                if status in ("等待", "运行中"):
                    status = "未完成"
                report_path = None
                if row["report"]:
                    candidate = (folder / row["report"]).resolve()
                    if candidate.is_relative_to(folder.resolve()) and candidate.suffix == ".html" and candidate.is_file():
                        report_path = str(candidate)
                text = "打开报告" if report_path else (row["error"] or ("文件已移动" if row["report"] else ""))
                for j, value in enumerate((row["label"], row["method"], status, text)):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.output_table.setItem(i, j, item)
                self.output_table.item(i, 3).setData(Qt.UserRole, report_path)
            remaining = len(jobs) - completed - failed - skipped
            summary = f"{state['started']}　·　完成 {completed} 项　·　失败 {failed} 项"
            if state.get("stopped"):
                summary += f"　·　已停止，跳过 {skipped} 项"
            if remaining:
                summary += f"　·　未完成 {remaining} 项"
            self.status_text.setText(summary)
            if jobs:
                self.output_table.selectRow(0)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.status_text.setText(f"此批次的清单无法读取：{exc}")

    def update_report_button(self):
        item = self.output_table.item(self.output_table.currentRow(), 3)
        self.open_result.setEnabled(bool(item and item.data(Qt.UserRole)))

    def open_row(self, row):
        item = self.output_table.item(row, 3) if row >= 0 else None
        if item and item.data(Qt.UserRole):
            self.open_file(item.data(Qt.UserRole))

    def open_index_file(self):
        if self.history_folder:
            self.open_file(self.history_folder / "index.html")

    def open_file(self, path):
        if not Path(path).is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.status_text.setText(f"无法打开报告，请检查路径：{path}")
