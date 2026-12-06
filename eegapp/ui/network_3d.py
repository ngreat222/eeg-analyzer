"""Interactive sensor-space network. Qt owns the canvas and Matplotlib the camera."""
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.colors import Normalize
from matplotlib.cm import ScalarMappable
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from ..figure_brand import credit_figure
from ..core.network_figure import EDGE_COLORS, NODE_COLORS, _display_edges
from ..core.brain_surface import brain_face_colors, brain_for_sensors
from .brain_scene import BrainScene
from .network_backdrop import NetworkBackdrop
from .widgets import btn, label


class Network3DView(QWidget):
    def __init__(self, result, parent=None):
        super().__init__(parent)
        data = result.arrays
        self.conditions = list(map(str, data["conditions"]))
        self.names = data["channel_names"]
        self.matrices = data["connectivity"]
        self.strengths = data["node_strength"]
        self.positions = np.asarray(data["positions_head_m"]) * 1000  # MNE metres to millimetres.
        self.located = np.isfinite(self.positions).all(axis=1) & np.any(self.positions != 0, axis=1)
        self.edge_limit = result.params["显示连线数上限"]
        self.node_norm = Normalize(0, max(float(self.strengths.max()), np.finfo(float).eps))
        self.artists = []

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.condition = QComboBox()
        self.condition.addItems(self.conditions)
        self.condition.setAccessibleName("显示条件")
        self.condition.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        row.addWidget(label("条件"))
        row.addWidget(self.condition, 1)
        self.labels = QCheckBox("电极名")
        row.addWidget(self.labels)
        self.top = btn("俯视", self.top_view)
        self.reset = btn("复位", self.reset_view)
        self.snapshot = btn("保存视角", self.save_view)
        for button in (self.top, self.reset, self.snapshot):
            row.addWidget(button)
        layout.addLayout(row)
        self.figure = Figure(figsize=(7.0, 4.8), facecolor="white")
        credit_figure(self.figure)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.canvas.setAccessibleName("三维大脑与电极功能连接")
        self.canvas.setFocusPolicy(Qt.StrongFocus)
        layout.addWidget(self.canvas, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        located = self.positions[self.located]
        if len(np.unique(located.round(3), axis=0)) < 2:
            for control in (self.canvas, self.labels, self.top, self.reset, self.snapshot, self.condition):
                control.hide()
            row.itemAt(0).widget().hide()
            self.status.setText("至少需要两个不同位置的电极才能旋转查看。可在「论文平面图与数据」查看完整圆环和边表，或在预处理中补充电极位置后重新分段。")
            layout.addStretch()
            return

        self.ax = self.figure.add_axes([.01, .12, .98, .83], projection="3d", proj_type="ortho",
                                       facecolor="white", computed_zorder=False)
        self.caption = self.figure.suptitle("", x=.045, y=.975, ha="left", fontsize=11, color="#233044")
        self.orientation = self.figure.text(.955, .958, "", ha="right", fontsize=9, color="#576674")
        self.ax.set_axis_off()
        self.ax.set_box_aspect((1, 1, 1), zoom=1.48)
        self.ax.mouse_init(rotate_btn=1)
        vertices, faces, registration = brain_for_sensors(self.names, self.positions)
        self.scene = BrainScene(self.ax, vertices, faces, brain_face_colors(vertices, faces))
        self.figure.text(.045, .92, "ICBM152 标准脑模板", ha="left", fontsize=8, color="#576674")
        self.canvas.setToolTip(registration)
        boundary = np.vstack([vertices.min(axis=0), vertices.max(axis=0), located])
        self.center = (boundary.min(axis=0) + boundary.max(axis=0)) / 2
        self.radius = float(np.ptp(boundary, axis=0).max()) * .59
        options = QHBoxLayout()
        options.addWidget(label("脑表面透明度"))
        self.transparency = QSlider(Qt.Horizontal)
        self.transparency.setAccessibleName("脑表面透明度")
        self.transparency.setRange(0, 100)
        self.transparency.setSingleStep(5)
        self.transparency.setValue(30)
        self.transparency.setMaximumWidth(200)
        self.transparency.setToolTip("0% 显示完整脑表面，100% 只显示电极和连线。")
        options.addWidget(self.transparency, 1)
        self.percent = label("")
        self.percent.setMinimumWidth(self.percent.fontMetrics().horizontalAdvance("100%") + 4)
        options.addWidget(self.percent)
        options.addStretch()
        self.backdrop = NetworkBackdrop(self.figure, self.canvas, self)
        options.addWidget(self.backdrop.button)
        layout.insertLayout(1, options)
        self.transparency.valueChanged.connect(self._set_transparency)
        self._set_transparency(self.transparency.value())
        self.zoom = 1.0
        for x, palette, norm, title in ((.12, EDGE_COLORS, Normalize(0, 1), "连线 · |r|"),
                                         (.59, NODE_COLORS, self.node_norm, "节点 · 平均 |r|")):
            bar = self.figure.colorbar(ScalarMappable(norm=norm, cmap=palette),
                                       cax=self.figure.add_axes([x, .09, .27, .021]), orientation="horizontal")
            bar.ax.tick_params(labelsize=8, length=2, colors="#34495c")
            bar.ax.set_xlabel(title, fontsize=9, labelpad=1, color="#34495c")
            bar.outline.set_visible(False)
        self.canvas.mpl_connect("scroll_event", self._scroll)
        self.canvas.mpl_connect("motion_notify_event", self._update_orientation)
        self.condition.currentIndexChanged.connect(self._draw_condition)
        self.labels.toggled.connect(self._draw_condition)
        self._draw_condition()
        self.reset_view()

    def _update_orientation(self, event=None):
        elev, azim = np.radians([self.ax.elev, self.ax.azim])
        direction = (np.cos(elev) * np.cos(azim), np.cos(elev) * np.sin(azim), np.sin(elev))
        words = [pair[int(value > 0)] for value, pair in zip(direction, (("左", "右"), ("后", "前"), ("下", "上")))
                 if abs(value) >= .30]
        self.orientation.set_text("视角 · " + "".join(words) + "方")

    def _set_transparency(self, percent):
        self.scene.set_transparency(percent)
        self.percent.setText(f"{percent}%")
        self.canvas.draw_idle()

    def _draw_condition(self, *_):
        for artist in self.artists:
            artist.remove()
        self.artists.clear()
        index = self.condition.currentIndex()
        self.caption.set_text(f"{self.conditions[index]} · 电极功能连接")
        edges, weights, _ = _display_edges(self.matrices[index], self.edge_limit)
        visible = self.located[edges].all(axis=1)
        edges, weights = edges[visible], weights[visible]
        xyz = self.positions[self.located]
        self.scene.set_network(self.positions[edges], EDGE_COLORS(weights), .45 + 1.6 * weights,
                               xyz, NODE_COLORS(self.node_norm(self.strengths[index, self.located])))
        if self.labels.isChecked():
            for name, (x, y, z) in zip(self.names[self.located], xyz):
                self.artists.append(self.ax.text(x, y, z + 3, name, ha="center", fontsize=8, color="#233044", zorder=5))
        self.status.setText(f"拖动旋转，滚轮缩放。标准脑模板上叠加了 {len(xyz)}/{len(self.names)} 个头皮电极、{len(edges)} 条电极连接。")
        self.canvas.draw_idle()

    def _limits(self):
        span = self.radius / self.zoom
        for setter, center in zip((self.ax.set_xlim3d, self.ax.set_ylim3d, self.ax.set_zlim3d), self.center):
            setter(center - span, center + span)

    def _scroll(self, event):
        if event.inaxes is self.ax:
            self.zoom = float(np.clip(self.zoom * 1.18 ** np.clip(event.step, -8, 8), .55, 4))
            self._limits()
            self.canvas.draw_idle()

    def reset_view(self):
        self.zoom = 1.0
        self._limits()
        self.ax.view_init(elev=19, azim=18, roll=0)
        self._update_orientation()
        self.canvas.draw_idle()

    def top_view(self):
        self.ax.view_init(elev=90, azim=-90, roll=0)
        self._update_orientation()
        self.canvas.draw_idle()

    def save_view(self):
        path, kind = QFileDialog.getSaveFileName(self, "保存当前三维视角", "功能连接视角",
                    "PNG 图片 (*.png);;透明背景 PNG (*.png);;SVG 矢量图 (*.svg);;PDF 文档 (*.pdf)")
        if path:
            try:
                transparent = kind.startswith("透明背景")
                suffix = ".svg" if kind.startswith("SVG") else ".pdf" if kind.startswith("PDF") else ".png"
                if not Path(path).suffix:
                    path += suffix
                self.figure.savefig(path, dpi=300, transparent=transparent,
                                    facecolor="none" if transparent else "white")
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "未能保存视角", str(exc))
