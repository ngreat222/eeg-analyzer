import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QListWidget, QPushButton, QTableView

from eegapp import compat
from eegapp.core import project as pj, workbench
from eegapp.ui.assistant_inspector import WaveSnippet
from eegapp.ui.main_window import MainWindow


class AssistantInspectorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def test_conversation_files_work_and_partial_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = pj.Project(str(root / "sample"))
            rec = pj.add_raw_files(project, [compat.resource_path("sample_data", "eeglab_data.set")], subject="A")[0]
            project.pipeline.l_freq, project.pipeline.h_freq = .1, 30.
            project.save()
            window = MainWindow(settings=QSettings(str(root/"settings.ini"), QSettings.IniFormat))
            window.setAttribute(Qt.WA_DontShowOnScreen)
            window.show()
            try:
                window.set_project(project, quiet=True)
                window.goto("预处理", rec.id)
                window.ai_action.setChecked(True)
                studio = window.assistant
                with patch.object(studio, "warn", side_effect=AssertionError):
                    studio.say("你", "查看事件并调整滤波")
                    studio.project_ref(project.folder, "events", rec.id)
                    studio.turn_cards()
                    card = next(b for b in studio.chat.findChildren(QPushButton) if "工作表　" in b.text())
                    card.click()
                    self.assertFalse(studio.chat.isHidden())
                    self.assertFalse(studio.inspector.isHidden())
                    self.assertIsNotNone(studio.inspector.files.currentWidget().findChild(QTableView))
                    studio.clear_refs()
                    card.click()
                    self.assertIsNotNone(studio.inspector.files.currentWidget().findChild(QTableView))
                    studio.workspace_button.click()
                    self.assertIsNotNone(studio.inspector.work.findChild(WaveSnippet))
                    studio.current_snapshot()
                    _, change = workbench.run_tool(studio.state, [("step","高低通")], "edit_step",
                        {"target":"高低通", "params":{"高通Hz":.5,"低通Hz":25.}, "title":"调整滤波"})
                    studio.add_proposals([change])
                    studio.open_review()
                    options = studio.tabs.currentWidget()
                    self.assertIsInstance(options, QListWidget)
                    options.item(0).setCheckState(Qt.Checked)
                    self.assertEqual(studio.pending.item(0).checkState(), Qt.PartiallyChecked)
                    studio.accept()
                    saved = pj.Project.load(project.folder)
                    self.assertEqual((saved.pipeline.l_freq, saved.pipeline.h_freq), (.5, 30.))
                    self.assertEqual(studio.proposals[0]["fields"], ["低通Hz"])
                    self.assertIn("已重新读取", studio.chat.toPlainText())
                    studio.new_conversation()
                    self.assertFalse(studio.history)
                    studio.say("你", "第二个对话")
                    studio.threads.setCurrentIndex(0)
                    self.assertIn("查看事件并调整滤波", studio.chat.toPlainText())
                    self.assertNotIn("第二个对话", studio.chat.toPlainText())
                    studio.pending.item(0).setCheckState(Qt.Checked)
                    studio.accept()
                    saved = pj.Project.load(project.folder)
                    self.assertEqual((saved.pipeline.l_freq, saved.pipeline.h_freq), (.5, 25.))
                    studio.revert()
                    self.assertEqual(pj.Project.load(project.folder).pipeline.h_freq, 30.)
                    studio.revert()
                    self.assertEqual(pj.Project.load(project.folder).pipeline.l_freq, .1)
            finally:
                window.close()
