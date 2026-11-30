import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from PIL import Image
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget

from eegapp.ui.network_backdrop import NetworkBackdrop


class NetworkBackdropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.figure = Figure(figsize=(4, 4), dpi=100, facecolor="white")
        self.canvas = FigureCanvasAgg(self.figure)
        self.axes = self.figure.add_axes([0, 0, 1, 1], projection="3d", facecolor="white")
        self.axes.set_axis_off()
        self.parent = QWidget()
        self.backdrop = NetworkBackdrop(self.figure, self.canvas, self.parent)
        self.choose, self.remove = self.backdrop.button.menu().actions()

    def saved_image(self):
        buffer = io.BytesIO()
        self.figure.savefig(buffer, format="png", dpi=120, facecolor="white")
        buffer.seek(0)
        with Image.open(buffer) as saved:
            return np.array(saved.convert("RGB"))

    def test_transparent_reference_is_fixed_and_exports_behind_network(self):
        pixels = np.zeros((20, 40, 4), dtype=np.uint8)
        pixels[:, :20] = [255, 0, 0, 128]
        path = self.folder / "半透明.png"
        Image.fromarray(pixels).save(path)
        original = path.read_bytes()
        self.assertFalse(self.remove.isEnabled())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            self.choose.trigger()
        self.assertTrue(self.remove.isEnabled())
        self.assertIn("更换", self.choose.text())
        self.axes.view_init(elev=71, azim=8)
        self.axes.set_xlim3d(-4, 4)
        rendered = self.saved_image()
        # The 2:1 PNG remains centered inside the square plotting area, with alpha preserved.
        np.testing.assert_allclose(rendered[240, 120], [255, 127, 127], atol=1)
        np.testing.assert_array_equal(rendered[240, 360], [255, 255, 255])
        np.testing.assert_array_equal(rendered[60, 120], [255, 255, 255])
        self.axes.view_init(elev=-17, azim=117)
        np.testing.assert_array_equal(self.saved_image(), rendered)
        self.axes.scatter([0], [0], [0], s=1000, c="#00ff00", depthshade=False)
        with_graph = self.saved_image()
        green = (with_graph[:, :, 1] > 240) & (with_graph[:, :, 0] < 10)
        self.assertGreater(int(green.sum()), 50)
        self.remove.trigger()
        self.assertFalse(self.remove.isEnabled())
        np.testing.assert_array_equal(self.saved_image()[240, 120], [255, 255, 255])
        self.assertEqual(path.read_bytes(), original)

    def test_replace_cancel_and_invalid_image_preserve_selection_and_camera(self):
        first = self.folder / "one.png"
        second = self.folder / "two.png"
        damaged = self.folder / "broken.png"
        Image.new("RGBA", (10, 10), (50, 60, 70, 255)).save(first)
        Image.new("RGBA", (10, 10), (90, 100, 110, 255)).save(second)
        damaged.write_bytes(b"not a PNG")
        self.axes.view_init(elev=12, azim=93, roll=14)
        for name in (first, second):
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(name), "")):
                self.choose.trigger()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(damaged), "")), \
                patch.object(QMessageBox, "warning") as warning:
            self.choose.trigger()
            warning.assert_called_once()
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
            self.choose.trigger()
        np.testing.assert_array_equal(self.saved_image()[240, 240], [90, 100, 110])
        self.assertIn(second.name, self.backdrop.button.toolTip())
        self.assertEqual((self.axes.elev, self.axes.azim, self.axes.roll), (12, 93, 14))
