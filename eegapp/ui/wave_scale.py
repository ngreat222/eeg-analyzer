"""Shared display-only EEG voltage scale for the waveform and annotation views."""
from math import isfinite

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QHBoxLayout, QWidget


PRESETS_UV = (10, 25, 50, 100, 150, 200, 300, 500)
MIN_UV, MAX_UV = 0.001, 1_000_000.


class WaveScalePreference(QObject):
    changed = Signal()

    def __init__(self, settings, parent):
        super().__init__(parent)
        self.settings = settings
        selected = str(settings.value("waveform/scale_mode", "auto"))
        self.mode = selected if selected in ("auto", "full", "custom", *map(str, PRESETS_UV)) else "auto"
        try:
            value = float(settings.value("waveform/custom_uv", 100.))
        except (TypeError, ValueError):
            value = 100.
        self.custom_uv = value if isfinite(value) and MIN_UV <= value <= MAX_UV else 100.

    def select(self, mode, custom_uv):
        if (self.mode, self.custom_uv) == (mode, custom_uv):
            return
        self.mode, self.custom_uv = mode, custom_uv
        self.settings.setValue("waveform/scale_mode", mode)
        self.settings.setValue("waveform/custom_uv", custom_uv)
        self.changed.emit()

    def amplitude(self):
        if self.mode in ("auto", "full"):
            return self.mode
        return self.custom_uv if self.mode == "custom" else float(self.mode)


class VoltageInput(QDoubleSpinBox):
    def keyPressEvent(self, event):
        # Return commits the voltage without activating a containing dialog's default button.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.interpretText()
            self.selectAll()
            event.accept()
            return
        super().keyPressEvent(event)


class WaveScalePicker(QWidget):
    def __init__(self, preference):
        super().__init__()
        self.preference = preference
        self.mode = QComboBox()
        self.mode.setAccessibleName("波形纵向量程")
        self.mode.setToolTip("选择固定幅值，或选「自定义」输入每个通道的显示半量程。")
        self.mode.addItem("自动量程", "auto")
        self.mode.addItem("全幅", "full")
        for value in PRESETS_UV:
            self.mode.addItem(f"±{value} µV", str(value))
        self.mode.addItem("自定义…", "custom")
        self.custom = VoltageInput()
        self.custom.setAccessibleName("自定义量程（微伏）")
        self.custom.setToolTip("输入正数，按 Enter 或离开输入框应用到波形。")
        self.custom.setPrefix("±")
        self.custom.setSuffix(" µV")
        self.custom.setDecimals(3)
        self.custom.setRange(MIN_UV, MAX_UV)
        self.custom.setKeyboardTracking(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.mode)
        layout.addWidget(self.custom)
        self.refresh()
        self.mode.currentIndexChanged.connect(self.select_mode)
        self.custom.valueChanged.connect(lambda value: preference.select("custom", value))
        preference.changed.connect(self.refresh)

    def refresh(self):
        with QSignalBlocker(self.mode), QSignalBlocker(self.custom):
            self.mode.setCurrentIndex(self.mode.findData(self.preference.mode))
            self.custom.setValue(self.preference.custom_uv)
        self.custom.setVisible(self.preference.mode == "custom")

    def select_mode(self):
        mode = self.mode.currentData()
        self.preference.select(mode, self.custom.value())
        if mode == "custom":
            self.custom.setFocus()
            self.custom.selectAll()
