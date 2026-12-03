import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QWidget

from eegapp.core.agent_team import ROLES
from eegapp.ui import agent_team_models as models


class TeamModelSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "assistant.ini"
        self.prefs = QSettings(str(self.path), QSettings.IniFormat)

    def test_override_all_roles_despite_unconfigured_current_provider(self):
        default = ("", "DeepSeek", "unconfigured", "https://example.invalid/v1")
        local = ("", "自定义兼容服务", "local-text", "http://127.0.0.1:11434/v1")
        panel = SimpleNamespace(prefs=self.prefs, connection=Mock(return_value=local))
        with self.assertRaisesRegex(ValueError, "质控智能体"):
            models.connections(panel, default)
        for role in ROLES:
            self.prefs.setValue("team_models/" + role + "/provider", local[1])
        self.prefs.setValue("team_models/team_quality/model", "local-vision")
        resolved = models.connections(panel, default)
        self.assertEqual(resolved["team_quality"], ("", local[1], "local-vision", local[3]))
        self.assertEqual(resolved["team_reviewer"], local)
        self.assertEqual(resolved["team_coordinator"], local)

    def test_role_selection_survives_restart_and_cancel_preserves_choice(self):
        panel = QWidget()
        panel.prefs = self.prefs
        chosen = "通义千问"
        provider = ("isolated-test-key", chosen, "default-model", "https://example.invalid/v1")
        panel.connection = Mock(return_value=provider)
        def change(accept):
            dialog = self.app.activeModalWidget()
            combo = dialog.findChildren(QComboBox)[0]
            combo.setCurrentIndex(combo.findData(chosen if accept else "DeepSeek"))
            dialog.findChildren(QLineEdit)[0].setText("vision" if accept else "discard")
            dialog.accept() if accept else dialog.reject()
        QTimer.singleShot(0, lambda: change(True))
        models.configure(panel)
        QTimer.singleShot(0, lambda: change(False))
        models.configure(panel)
        panel.prefs = QSettings(str(self.path), QSettings.IniFormat)
        default = ("separate-test-key", "DeepSeek", "default", "https://test.invalid/v1")
        resolved = models.connections(panel, default)
        self.assertEqual(resolved["team_quality"], (*provider[:2], "vision", provider[3]))
        self.assertEqual(resolved["team_reviewer"], default)
        self.assertEqual(resolved["team_coordinator"], default)
        self.assertNotIn(b"test-key", self.path.read_bytes())
        panel.close()


if __name__ == "__main__":
    unittest.main()
