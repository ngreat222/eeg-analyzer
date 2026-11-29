import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import advanced, project as pj
from eegapp.ui.main_window import MainWindow


class AlgorithmModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def test_sidebar_executes_each_local_algorithm(self):
        with tempfile.TemporaryDirectory() as tmp, patch("eegapp.core.workbench.urlopen",
                side_effect=AssertionError("Unexpected model request")) as network, \
                patch("eegapp.ui.common.show_error") as error:
            project = pj.make_demo_project(str(Path(tmp) / "study"), n_subs=1, n_per_cond=16, sfreq=100)
            window = MainWindow(settings=QSettings(str(Path(tmp) / "app.ini"), QSettings.IniFormat))
            try:
                window.setAttribute(Qt.WA_DontShowOnScreen)
                window.show()
                window.set_project(project, quiet=True)
                window.area_buttons["analysis"].click()
                page = window.pages["解码"]
                for method in page.METHODS:
                    with self.subTest(method=method):
                        window.nav_btns[method].click()
                        self.app.processEvents()
                        self.assertIs(window.stack.currentWidget(), page)
                        self.assertEqual(page.heading.text(), method)
                        self.assertEqual(page.method.currentText(), method)
                        self.assertFalse(page.export_result.isVisible())
                        iem = method == "反向编码模型 IEM"
                        self.assertEqual(page.method_form.isRowVisible(page.navg), not iem)
                        self.assertEqual(page.method_form.isRowVisible(page.nperm), iem)
                        page.label.setCurrentText("朝向" if iem else "条件")
                        page.win.setValue(25)
                        page.step.setValue(25)
                        page.folds.setValue(2)
                        page.reps.setValue(1)
                        page.nperm.setValue(100)
                        self.assertTrue(page.run_btn.isEnabled(), page.run_btn.toolTip())
                        page.run_btn.click()
                        deadline = time.monotonic() + 60
                        while window.runner.busy and time.monotonic() < deadline:
                            self.app.processEvents()
                            time.sleep(.01)
                        self.app.processEvents()
                        self.assertFalse(window.runner.busy)
                        error.assert_not_called()
                        result = window.reports[-1][1]
                        self.assertEqual(result.params["方法"], method)
                        self.assertEqual(result.params["折数"], 2)
                        if iem:
                            self.assertNotIn("navg", result.params)
                            self.assertIn("置换次数", result.params)
                        values = result.arrays["mae" if iem else "accuracy"]
                        self.assertTrue(np.isfinite(values).all())
                        self.assertEqual(values.ndim, 3 if method == "跨时间泛化" else 2)
                page.classes.clear()
                page._check_input()
                self.assertFalse(page.run_btn.isEnabled())
                self.assertIn("至少", page.run_btn.toolTip())
                self.assertIsNone(window.assistant)
                network.assert_not_called()
            finally:
                window.close()

    def test_iem_distance_matches_linear_or_circular_feature(self):
        data = advanced.DecodingData(np.ones((1, 4, 2, 1)), np.array([[0, 1, 2, 3]]),
                                     list("0123"), 1., 0., "位置")
        predictions = np.array([3., 1., 2., 0.])
        with patch("inverted_encoding.IEM", return_value=(predictions, None, None, None)):
            _, linear, _ = advanced.iem(data, 1, 2, False, 100)
            _, circular, _ = advanced.iem(data, 1, 2, True, 100)
        self.assertAlmostEqual(float(linear[0, 0]), 1.5)
        self.assertAlmostEqual(float(circular[0, 0]), .5)
