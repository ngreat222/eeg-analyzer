"""Select continuous recordings and follow their preprocessing results."""
import json
from collections import Counter
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QHeaderView, QProgressBar, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from ..core import batch_preprocess as batch
from ..core import project as pj
from .base import BasePage
from .batch_analysis import _table
from .common import log
from .widgets import Card, btn, hbox, label


class BatchPreprocessPage(BasePage):
    title = "批量预处理"
    subtitle = "从原始记录生成干净的连续脑电。每条记录沿用自己的通道、坏段、坏导和 ICA 标记。"
    advanced = Signal(int, str, str)

    def __init__(self, ctx):
        super().__init__(ctx, with_side=False)
        self.bound = None
        self.active = False
        self.stop = Event()
        self.jobs = []
        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs)
        setup, results = QWidget(), QWidget()
        self.tabs.addTab(setup, "选择记录")
        self.tabs.addTab(results, "处理结果")
        left, right = QVBoxLayout(setup), QVBoxLayout(results)
        self.select_info = label("", "Sub", wrap=True)
        left.addLayout(hbox(self.select_info, "stretch",
                            btn("只选待处理", lambda: self.check_all(None)),
                            btn("全选", lambda: self.check_all(True)),
                            btn("清除选择", lambda: self.check_all(False))))
        self.input_table = _table(["记录", "被试", "状态", "已标记"])
        self.input_table.setAccessibleName("勾选批量预处理记录")
        self.input_table.itemChanged.connect(self.selection_changed)
        left.addWidget(self.input_table, 1)
        settings = Card("项目预处理设置")
        self.parameters_text = settings.add(label("", "Sub", wrap=True))
        self.settings_btn = btn("调整处理参数", self.edit_settings, None, "mdi6.tune-variant")
        settings.add(hbox(label("重新处理会生成新的连续数据，已有分段需要重新生成。", "Sub", wrap=True),
                          "stretch", self.settings_btn))
        left.addWidget(settings)
        self.run_button = btn("开始批量预处理", self.start_batch, "primary", "mdi6.play")
        left.addLayout(hbox("stretch", self.run_button))

        self.history = QComboBox()
        self.history.setAccessibleName("预处理批次")
        self.history.setMinimumContentsLength(18)
        self.history.currentIndexChanged.connect(self.read_history)
        self.status_text = label("", "Sub", wrap=True)
        right.addLayout(hbox(label("批次", "Sub"), self.history, "stretch"))
        right.addWidget(self.status_text)
        self.progress = QProgressBar()
        self.progress.hide()
        right.addWidget(self.progress)
        self.result_table = _table(["记录", "被试", "状态", "详情"])
        self.result_table.setAccessibleName("逐条预处理结果")
        self.result_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.result_table.itemSelectionChanged.connect(self.update_result_buttons)
        self.result_table.cellDoubleClicked.connect(lambda *_: self.open_saved())
        right.addWidget(self.result_table, 1)
        self.open_record = btn("查看处理结果", self.open_saved)
        self.open_files = btn("打开输出目录", self.open_folder)
        self.stop_button = btn("当前记录完成后停止", self.request_stop)
        self.stop_button.hide()
        right.addLayout(hbox(self.stop_button, "stretch", self.open_files, self.open_record))
        self.advanced.connect(self.progress_changed, Qt.QueuedConnection)
        self.on_show()

    def selected_ids(self):
        return [self.input_table.item(i, 0).data(Qt.UserRole) for i in range(self.input_table.rowCount())
                if self.input_table.item(i, 0).checkState() == Qt.Checked]

    def select_records(self, record_ids):
        if self.active:
            return
        wanted = set(record_ids)
        self.tabs.setCurrentIndex(0)
        self.input_table.blockSignals(True)
        for i in range(self.input_table.rowCount()):
            item = self.input_table.item(i, 0)
            item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in wanted else Qt.Unchecked)
        self.input_table.blockSignals(False)
        self.selection_changed()

    def check_all(self, checked):
        if self.active:
            return
        self.input_table.blockSignals(True)
        for i in range(self.input_table.rowCount()):
            item = self.input_table.item(i, 0)
            use = item.data(Qt.UserRole + 1) if checked is None else checked
            item.setCheckState(Qt.Checked if use else Qt.Unchecked)
        self.input_table.blockSignals(False)
        self.selection_changed()

    def selection_changed(self, *_):
        count = len(self.selected_ids())
        total = self.input_table.rowCount()
        self.select_info.setText(f"已选 {count} / {total} 条连续记录" if total
                                 else "请先在「项目与数据」导入连续脑电记录。")
        self.run_button.setEnabled(bool(count) and not self.active)
        self.settings_btn.setEnabled(bool(total) and not self.active)

    def assistant_summary(self):
        return "\n".join(w.text() for w in (self.select_info, self.parameters_text, self.status_text) if w.text())

    def edit_settings(self):
        rid = next(iter(self.selected_ids()), None)
        if not rid and self.input_table.rowCount():
            rid = self.input_table.item(0, 0).data(Qt.UserRole)
        if rid and self.ctx.goto("预处理", subject=rid):
            self.ctx.pages["预处理"].show_settings(True)

    def on_show(self):
        super().on_show()
        if self.active:
            return
        switched = self.project is not self.bound
        previous = {} if switched else {self.input_table.item(i, 0).data(Qt.UserRole):
                                        self.input_table.item(i, 0).checkState() == Qt.Checked
                                        for i in range(self.input_table.rowCount())}
        if switched:
            self.tabs.setCurrentIndex(0)
        self.bound = self.project
        records = self.project.recordings() if self.project else []
        self.input_table.blockSignals(True)
        self.input_table.setRowCount(len(records))
        for i, (subject, rec) in enumerate(records):
            name = QTableWidgetItem(rec.id)
            name.setFlags(name.flags() | Qt.ItemIsUserCheckable)
            name.setToolTip(f"{rec.label}\n{rec.source}")
            name.setData(Qt.UserRole, rec.id)
            pending = rec.status != pj.REC_DONE or not pj.has_continuous_result(self.project, rec)
            name.setData(Qt.UserRole + 1, pending)
            name.setCheckState(Qt.Checked if previous.get(rec.id, pending) else Qt.Unchecked)
            self.input_table.setItem(i, 0, name)
            status = "输出已移动" if rec.status == pj.REC_DONE and pending else rec.status
            marks = f"{len(rec.bads)} 坏导 · {len(rec.bad_segments)} 坏段"
            for column, text in enumerate((subject.name, status, marks), 1):
                self.input_table.setItem(i, column, QTableWidgetItem(text))
        self.input_table.blockSignals(False)
        if self.project:
            p = self.project.pipeline
            settings = [" → ".join(["通道", *p.order, *(["ICA"] if p.ica else [])]),
                        f"陷波 {p.notch:g} Hz" if p.notch else "关闭陷波",
                        f"高通 {p.l_freq:g} Hz" if p.l_freq else "关闭高通",
                        f"低通 {p.h_freq:g} Hz" if p.h_freq else "关闭低通",
                        f"重采样 {p.resample:g} Hz" if p.resample else "保持原采样率"]
            self.parameters_text.setText("　·　".join(settings))
        else:
            self.parameters_text.clear()
        self.selection_changed()
        self.refresh_history()

    def start_batch(self):
        project, ids = self.project, self.selected_ids()
        if not ids or self.active or self.ctx.runner.busy or not self.ctx.finish_mark_editors(ids):
            return
        self.active = True
        self.stop.clear()
        self.tabs.setCurrentIndex(1)
        self.tabs.setTabEnabled(0, False)
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.history.setEnabled(False)
        self.history.setCurrentIndex(-1)
        self.history.setPlaceholderText("本次处理")
        self.progress.setRange(0, len(ids))
        self.progress.setValue(0)
        self.progress.show()
        self.jobs = []
        self.result_table.setRowCount(len(ids))
        for i, rid in enumerate(ids):
            for col, text in enumerate((rid, project.get_rec(rid)[0].name, "等待", "")):
                self.result_table.setItem(i, col, QTableWidgetItem(text))
        self.status_text.setText(f"即将处理 {len(ids)} 条记录")
        self.update_result_buttons()

        def finish(path=None):
            self.active = False
            self.progress.hide()
            self.stop_button.hide()
            self.history.setEnabled(True)
            self.tabs.setTabEnabled(0, True)
            self.ctx.pages["预处理"].result_view.reset()
            self.on_show()
            if path is not None:
                self.refresh_history(path)

        return self.ctx.runner.run("批量预处理", lambda: batch.run_batch(
            project, ids, self.advanced.emit, self.stop, log), finish, lambda _: finish())

    def progress_changed(self, index, status, detail):
        if self.active:
            if status == "失败":
                self.ctx.runner.report_partial_error("批量预处理", detail)
            self.result_table.item(index, 2).setText(status)
            self.result_table.item(index, 3).setText(detail)
            self.result_table.item(index, 3).setToolTip(detail)
            if status != "运行中":
                self.progress.setValue(index+1)
            if not self.stop.is_set():
                self.status_text.setText(f"{self.result_table.item(index, 0).text()} · {status}")

    def request_stop(self):
        self.stop.set()
        self.stop_button.setEnabled(False)
        self.status_text.setText("当前记录将处理并保存，后续记录跳过。")

    def refresh_history(self, preferred=None):
        previous = str(preferred or self.history.currentData() or "")
        self.history.blockSignals(True)
        self.history.clear()
        if self.project:
            for path in sorted(batch.history_dir(self.project).glob("*.json"), reverse=True):
                self.history.addItem(path.stem, str(path))
        self.history.setCurrentIndex(max(0, self.history.findData(previous)))
        self.history.blockSignals(False)
        self.read_history()

    def read_history(self, *_):
        if self.active:
            return
        self.jobs = []
        self.result_table.setRowCount(0)
        self.update_result_buttons()
        value = self.history.currentData()
        if not value:
            self.status_text.setText("批量预处理完成后可在这里查看各条结果。")
            return
        try:
            state = json.loads(Path(value).read_text(encoding="utf-8"))
            counts = Counter()
            self.result_table.setRowCount(len(state["jobs"]))
            for i, job in enumerate(state["jobs"]):
                status = job["status"] if job["status"] not in ("等待", "运行中") else "未完成"
                counts[status] += 1
                for col, text in enumerate((job["record"], job["subject"], status, job["detail"])):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    self.result_table.setItem(i, col, item)
            self.jobs = state["jobs"]
            self.status_text.setText("　·　".join(f"{key} {count} 条" for key, count in counts.items()))
        except (OSError, KeyError, ValueError, TypeError) as exc:
            self.result_table.setRowCount(0)
            self.status_text.setText(f"这次批次记录无法读取：{exc}")

    def selected_result(self):
        row = self.result_table.currentRow()
        if self.active or not self.project or not 0 <= row < len(self.jobs):
            return None, None
        job = self.jobs[row]
        if not job.get("output"):
            return None, None
        path = Path(self.project.path(job["output"])).resolve()
        if not path.is_relative_to((Path(self.project.folder) / "clean").resolve()) or not path.is_file():
            return None, None
        try:
            _, rec = self.project.get_rec(job["record"])
        except KeyError:
            return path, None
        return path, rec if rec.clean_file == job["output"] and pj.has_continuous_result(self.project, rec) else None

    def update_result_buttons(self):
        path, rec = self.selected_result()
        self.open_files.setEnabled(path is not None)
        self.open_record.setEnabled(rec is not None)

    def open_saved(self):
        _, rec = self.selected_result()
        if rec and self.ctx.goto("预处理", subject=rec.id):
            self.ctx.pages["预处理"].work_tabs.setCurrentIndex(2)

    def open_folder(self):
        path, _ = self.selected_result()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
