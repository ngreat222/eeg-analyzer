"""Optional, screen-fixed local PNG behind a rotatable connectivity graph."""
from pathlib import Path

import numpy as np
from matplotlib.image import BboxImage
from matplotlib.transforms import Bbox
from PIL import Image
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox

from .widgets import ToolbarMenuButton


class NetworkBackdrop:
    def __init__(self, figure, canvas, parent):
        self.figure = figure
        self.canvas = canvas
        self.parent = parent
        self._artist = None
        self._source = None
        self.button = ToolbarMenuButton("参考图")
        self.button.setAccessibleName("二维参考图")
        menu = QMenu(self.button)
        self.button.setMenu(menu)
        self._choose_action = menu.addAction("添加 PNG…", self.choose)
        self._remove_action = menu.addAction("移除参考图", self.clear)
        self._update_menu()

    def _update_menu(self):
        tip = "本地 PNG 固定在画布上，旋转和缩放电极网络时参考图保持原位。保存视角会包含这张图。"
        if self._source is not None:
            tip = f"当前参考图：{self._source.name}\n{tip}"
        self.button.setToolTip(tip)
        self._choose_action.setText("更换 PNG…" if self._source is not None else "添加 PNG…")
        self._remove_action.setEnabled(self._source is not None)

    def choose(self):
        start = str(self._source.parent) if self._source is not None else ""
        path, _ = QFileDialog.getOpenFileName(self.parent, "选择二维参考图", start, "PNG 图片 (*.png)")
        if not path:
            return
        try:
            self.load(path)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            QMessageBox.warning(self.parent, "无法载入 PNG 参考图", str(exc))

    def load(self, path):
        source = Path(path)
        with Image.open(source, formats=("PNG",)) as image:
            pixels = np.array(image.convert("RGBA"))
        axes = next((ax for ax in self.figure.axes if ax.name == "3d"), None)
        if axes is None:
            raise ValueError("当前记录没有可显示的三维电极图。")
        height, width = pixels.shape[:2]

        def on_screen(renderer):
            viewport = axes.get_window_extent(renderer)
            scale = min(viewport.width / width, viewport.height / height)
            w, h = scale * width, scale * height
            return Bbox.from_bounds(viewport.x0 + (viewport.width - w) / 2,
                                    viewport.y0 + (viewport.height - h) / 2, w, h)

        artist = BboxImage(on_screen, origin="upper", interpolation="bilinear", zorder=-10)
        artist.set_data(pixels)
        artist.set_in_layout(False)
        axes.add_artist(artist)
        if self._artist is not None:
            self._artist.remove()
        self._artist = artist
        self._source = source
        self._update_menu()
        self.canvas.draw_idle()

    def clear(self):
        if self._artist is not None:
            self._artist.remove()
            self._artist = None
            self._source = None
            self._update_menu()
            self.canvas.draw_idle()
