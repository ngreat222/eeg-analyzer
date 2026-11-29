"""Local neural-network training and held-out evaluation for epoched EEG."""
from copy import copy, deepcopy
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QFormLayout, QMessageBox

from ..core import cnn
from ..core.analysis import GROUP
from .base import BasePage
from .common import ispin, log
from .widgets import Card, EmptyState, ResultView, btn, hbox, label


class CNNPage(BasePage):
    title = "卷积神经网络（CNN）"
    subtitle = "用分段脑电训练分类器，再用留出的数据检验它能否识别实验条件。"
    record_scope = None

    def __init__(self, ctx):
        super().__init__(ctx, with_side=False)
        config = Card()
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.scope = QComboBox()
        self.scope.setAccessibleName("训练数据范围")
        self.scope.setPlaceholderText("尚无分段")
        self.target = QComboBox()
        self.target.setAccessibleName("预测标签")
        self.architecture = QComboBox()
        self.architecture.setAccessibleName("Braindecode 模型")
        self.architecture.addItems(cnn.ARCHITECTURES)
        self.model_description = label("", "Sub", wrap=True)
        self.epochs = ispin(18, 1, 200)
        self.epochs.setAccessibleName("训练轮数")
        form.addRow("训练数据", self.scope)
        form.addRow("Braindecode 模型", self.architecture)
        form.addRow("", self.model_description)
        form.addRow("预测标签", self.target)
        form.addRow("训练轮数", self.epochs)
        config.add(form)
        self.hint = label("", "Sub", wrap=True)
        config.add(self.hint)
        self.run_btn = btn("训练并评估", self.start_training, "primary", "mdi6.brain")
        self.export_result = btn("导出本次结果", self.export, None, "mdi6.file-export-outline")
        self.export_result.hide()
        config.add(hbox("stretch", self.export_result, self.run_btn))
        self.body.addWidget(config)
        self.view = ResultView(EmptyState("mdi6.brain", "测试集分类结果",
            "训练完成后，可以查看准确率、各类别的试次数，以及容易混淆的类别。"))
        self.body.addWidget(self.view, 1)
        self._bound_project = None
        self._requested = None
        self._headers = None
        self._header_error = ""
        self._result = None
        self._result_inputs = None
        self._loading = True
        self.scope.currentIndexChanged.connect(self._options_changed)
        self.target.currentIndexChanged.connect(self._options_changed)
        self.architecture.currentIndexChanged.connect(self._options_changed)
        self.epochs.valueChanged.connect(self._options_changed)
        self._loading = False

    def selected_record_id(self):
        return self.scope.currentData(Qt.UserRole + 1)

    def request_scope(self, subject, record_id):
        if record_id and self.ctx.project:
            subject = self.ctx.project.get_rec(record_id)[0].name
        self._requested = (subject, record_id)

    def navigation_scope(self):
        return self.scope.currentData(), self.selected_record_id()

    def _inputs(self):
        scope, record = self.navigation_scope()
        return cnn.sources(self.project, scope, record) if scope else []

    def _signal_key(self, items):
        signature = []
        for item in items:
            try:
                stat = Path(item.path).stat()
                signature.append((item, stat.st_size, stat.st_mtime_ns))
            except OSError:
                signature.append((item, None, None))
        return tuple(signature)

    def _refresh_labels(self, preferred):
        items = self._inputs()
        sig = self._signal_key(items)
        if self._headers != sig:
            self._headers = sig
            self._header_error = ""
            try:
                names = cnn.label_columns(items) if items else []
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                names = []
                self._header_error = f"无法读取分段：{exc}"
            with QSignalBlocker(self.target):
                self.target.clear()
                self.target.addItems(names)
        if preferred and self.target.findText(preferred) >= 0:
            with QSignalBlocker(self.target):
                self.target.setCurrentText(preferred)
        return sig

    def on_show(self):
        project = self.project
        changed = self._bound_project is not project
        old_scope = self.navigation_scope()
        preferred = self.target.currentText()
        self._bound_project = project
        prefs = project.assistant_data.get("cnn", {}) if project else {}
        if changed:
            old_scope = (prefs.get("subject"), prefs.get("record"))
            preferred = prefs.get("label")
            self._result = self._result_inputs = self._headers = None
            with QSignalBlocker(self.epochs):
                self.epochs.setValue(prefs.get("epochs", 18))
            with QSignalBlocker(self.architecture):
                self.architecture.setCurrentText(prefs.get("architecture", "EEGNet"))
        selected = self._requested or old_scope
        self._requested = None
        with QSignalBlocker(self.scope):
            self.scope.clear()
            if project:
                owners = [s for s in project.subjects if cnn.sources(project, s.name)]
                if len(owners) > 1:
                    self.scope.addItem(f"全组 · {len(owners)} 名被试", GROUP)
                for owner in owners:
                    self.scope.addItem(f"单个被试 · {owner.name}", owner.name)
                    if len(owner.recordings) > 1:
                        for rec in owner.recordings:
                            if rec.record_epochs_file:
                                self.scope.addItem(f"单条记录 · {rec.id}", owner.name)
                                self.scope.setItemData(self.scope.count() - 1, rec.id, Qt.UserRole + 1)
                idx = self.scope.findData(selected[1], Qt.UserRole + 1) if selected[1] else -1
                if idx < 0 and selected[0]:
                    idx = self.scope.findData(selected[0])
                self.scope.setCurrentIndex(idx if idx >= 0 else 0)
        self._refresh_labels(preferred)
        self._update()

    def _options_changed(self, *_):
        if self._loading or self.project is None or self.project is not self._bound_project:
            return
        self._refresh_labels(self.target.currentText())
        subject, record = self.navigation_scope()
        values = dict(subject=subject, record=record, label=self.target.currentText(), epochs=self.epochs.value(),
                      architecture=self.architecture.currentText())
        if self.project.assistant_data.get("cnn") != values:
            staged = copy(self.project)
            staged.assistant_data = deepcopy(self.project.assistant_data)
            staged.assistant_data["cnn"] = values
            try:
                staged.save()
            except (ValueError, OSError) as exc:
                self._bound_project = None
                self.on_show()
                QMessageBox.warning(self, "训练设置未保存", str(exc))
                return
            self.project.assistant_data, self.project._saved_bytes = staged.assistant_data, staged._saved_bytes
        self._update()

    def _key(self):
        return self._bound_project, self._headers, self.target.currentText(), self.epochs.value(), self.architecture.currentText()

    def _update(self):
        self.run_btn.setEnabled(bool(self.target.currentText() and self.scope.currentData()))
        descriptions = {"EEGNet": "紧凑型网络，学习每种时间滤波特征对应的电极分布。",
                        "ShallowFBCSPNet": "浅层网络，用卷积和池化提取与频带功率相关的特征。",
                        "Deep4Net": "四层卷积网络，逐层提取时序特征，训练参数较多。"}
        self.model_description.setText(descriptions[self.architecture.currentText()])
        group = self.scope.currentData() == GROUP
        tip = ("按被试划分训练集和测试集，每名被试只出现在一侧。" if group else
               "留出约四分之一的试次做测试。与测试试次时间重叠的训练片段会自动隔离。")
        self.hint.setText(self._header_error or (tip if self._inputs() else "先在「事件与分段」生成分段，或在项目中导入已有分段。"))
        current = bool(self._result and self._result_inputs == self._key())
        if current and self.view.widget() is self.view.empty:
            self.view.show_result(self._result[1])
        elif not current and self.view.widget() is not self.view.empty:
            self.view.reset()
        self.export_result.setVisible(current)

    def assistant_summary(self):
        scope = self.scope.currentText() or "暂无可用分段"
        status = self._result[1].metrics[0][1] if self._result and self._result_inputs == self._key() else None
        lines = [f"Braindecode 模型：{self.architecture.currentText()}", f"训练数据：{scope}",
                 f"预测标签：{self.target.currentText() or '—'}", f"训练轮数：{self.epochs.value()}"]
        if status:
            lines.append(f"测试准确率：{status}")
        else:
            lines.append("正在训练" if self.ctx.runner.busy else self.hint.text())
        return "\n".join(lines)

    def start_training(self):
        if not self.project or self.ctx.runner.busy or not self.run_btn.isEnabled():
            return
        items = self._inputs()
        key = self._key()
        _, sources_key, target, epochs, architecture = key
        def done(result):
            result.report_key = ("CNN", architecture, tuple((i.path, size, stamp) for i, size, stamp in sources_key), target, epochs)
            self.ctx.add_report(result)
            self._result = self.ctx.reports[-1]
            self._result_inputs = key
            self.view.reset()
            self._update()
        self.run(f"训练 {architecture}", lambda: cnn.train_cnn(items, target, epochs, log=log, architecture=architecture), done)

    def export(self):
        if self._result and self._result_inputs == self._key():
            self.ctx.pages["报告"].export_items([self._result], self.project.name)
