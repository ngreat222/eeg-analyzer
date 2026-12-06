import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QSplashScreen, QWidget

from eegapp import APP_NAME
from eegapp.compat import resource_path
from eegapp.ui.wave_browser import open_browser


class WaveBrowserBrand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_icon_and_application_identity_before_first_show(self):
        app = self.app
        name, org, original_icon = app.applicationName(), app.organizationName(), app.windowIcon()
        self.addCleanup(app.setWindowIcon, original_icon)
        self.addCleanup(app.setApplicationName, name)
        self.addCleanup(app.setOrganizationName, org)
        icon = QIcon(resource_path("assets", "icon.png"))
        app.setWindowIcon(icon)
        seen = []

        class Browser(QWidget):
            def showEvent(self, event):
                seen.append((self.windowTitle(), self.windowIcon().cacheKey(), app.applicationName(), app.organizationName()))
                super().showEvent(event)

        def factory(**kwargs):
            self.assertEqual(kwargs, dict(block=False, show=False, splash=False))
            self.assertTrue(any(isinstance(w, QSplashScreen) and w.isVisible() for w in app.topLevelWidgets()))
            app.setApplicationName("MNE-Python")
            app.setOrganizationName("MNE")
            return Browser()

        browser = open_browser("ICA 成分波形", factory)
        try:
            self.assertEqual(seen, [(f"ICA 成分波形 · {APP_NAME}", icon.cacheKey(), name, org)])
            self.assertFalse(any(isinstance(w, QSplashScreen) and w.isVisible() for w in app.topLevelWidgets()))
        finally:
            browser.close()

    def test_assistant_uses_registered_mark_mode_and_recognizes_older_editors(self):
        from eegapp.ui.main_window import MainWindow
        from eegapp.ui.workspace_viewers import ViewerControls

        host = SimpleNamespace(_windows=[], _mark_editors={})
        viewers = ViewerControls(host, None, None)
        window = QWidget()
        self.addCleanup(window.close)
        window.mne = SimpleNamespace(instance_type="raw")
        MainWindow.keep_window(host, window, record_id="record", mark_mode="事件")
        window.setWindowTitle(f"示例记录 · {APP_NAME}")
        self.assertEqual(viewers.mode(window), "事件")

        host._mark_editors[window].pop("mode")
        for suffix in ("", f" · {APP_NAME}"):
            window.setWindowTitle("示例记录：选择事件名，拖动标记；关闭窗口后保存" + suffix)
            self.assertEqual(viewers.mode(window), "事件")
        window.setWindowTitle("原始波形")
        self.assertEqual(viewers.mode(window), "坏导和坏段")
        window.mne.instance_type = "ica"
        self.assertEqual(viewers.mode(window), "ICA 成分")

    def test_loader_closes_on_failure_and_missing_backend(self):
        def fail(**_):
            raise ValueError("test")
        with self.assertRaises(ValueError):
            open_browser("记录波形", fail)
        self.assertFalse(any(isinstance(w, QSplashScreen) and w.isVisible() for w in self.app.topLevelWidgets()))
        with patch("eegapp.ui.wave_browser.find_spec", return_value=None), self.assertRaisesRegex(RuntimeError, "mne-qt-browser"):
            open_browser("记录波形", fail)
