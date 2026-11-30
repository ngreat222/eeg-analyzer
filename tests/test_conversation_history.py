import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from eegapp import compat
from eegapp.core.conversation_store import ConversationStore
from eegapp.core import workbench
from eegapp.core.project import Project
from eegapp.ui.main_window import MainWindow


class ConversationHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def test_project_history_restart_recycle_and_permanent_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = Project(str(root / "视听"))
            project.save()
            other = Project(str(root / "静息"))
            other.save()

            def open_project():
                win = MainWindow(settings=QSettings(str(root / "ui.ini"), QSettings.IniFormat))
                win.setAttribute(Qt.WA_DontShowOnScreen)
                win.set_project(Project.load(project.folder), quiet=True)
                win.ai_action.setChecked(True)
                return win

            win = open_project()
            assistant = win.assistant
            cid = assistant.session_id
            try:
                private_key = "sk-never-write-this-test-secret"
                assistant.keys[("demo", "https://example.org")] = private_key
                assistant.say("你", "请复核波形")
                assistant.say("工作窗口", "已读取当前记录")
                _, change = workbench.run_tool(assistant.state, [("step","高低通")], "edit_step",
                    {"target":"高低通", "params":{"高通Hz":2.5}, "title":"调整高通"})
                assistant.add_proposals([change])
                assistant.pending.item(0).setCheckState(Qt.Checked)
                assistant.accept()
                self.assertEqual(Project.load(project.folder).pipeline.l_freq, 2.5)
                original = Path(project.json_path).read_bytes()
                assistant.history.extend([{"role": "user", "content": "请复核波形"},
                                          {"role": "assistant", "content": "已读取当前记录"}])
                assistant.entries.append({"kind":"tools", "lines":["工作窗口 · 打开预处理"]})
                assistant.proposals.append({"title": "旧预览"})
                attachment = root / "simulated.txt"
                attachment.write_text("private-file-content-never-save", encoding="utf8")
                assistant.add_attachment(attachment)
                assistant.edit.setPlainText("保留的草稿 " + private_key)
                self.assertTrue(assistant.rename_conversation(cid, "波形讨论"))
                self.assertTrue(assistant.flush_conversation())
                store = ConversationStore(project.folder)
                self.assertNotIn(private_key.encode(), store.path.read_bytes())
                self.assertNotIn(attachment.read_bytes(), store.path.read_bytes())
                # Switch away using the normal project-entry point and come back.
                win.set_project(other, quiet=True)
                self.assertNotIn(cid, assistant.catalog)
                self.assertEqual(assistant.chat.toPlainText(), "")
                assistant.say("你", "静息项目的对话")
                win.set_project(Project.load(project.folder), quiet=True)
                self.assertEqual(assistant.session_id, cid)
                self.assertNotIn("静息项目", assistant.chat.toPlainText())
            finally:
                win.close()

            win = open_project()
            assistant = win.assistant
            try:
                self.assertEqual(assistant.session_id, cid)
                self.assertEqual(assistant.catalog[cid]["title"], "波形讨论")
                self.assertIn("请复核波形", assistant.chat.toPlainText())
                self.assertIn("上次还有未采用", assistant.chat.toPlainText())
                self.assertIn("simulated.txt", assistant.chat.toPlainText())
                self.assertFalse(assistant.proposals)
                self.assertFalse(assistant.files)
                self.assertEqual(assistant.history[-1]["role"], "assistant")
                self.assertEqual(assistant.edit.toPlainText(), "保留的草稿 [已隐藏]")
                assistant.new_conversation()
                other_id = assistant.session_id
                self.assertNotEqual(other_id, cid)
                assistant.say("你", "保留这一条")
                assistant.show_thread_history()
                library = assistant.thread_library
                with patch.object(QMessageBox, "exec", return_value=QMessageBox.No):
                    library.remove(cid)
                self.assertFalse(assistant.catalog[cid]["deleted"])
                with patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
                    library.remove(cid)
                    self.assertTrue(assistant.catalog[cid]["deleted"])
                    library.undo_remove()
                    self.assertFalse(assistant.catalog[cid]["deleted"])
                    library.remove(cid)
                    library.toggle_trash()
                    library.remove(cid, permanent=True)
                self.assertNotIn(cid, assistant.catalog)
                self.assertEqual(assistant.session_id, other_id)
                # Removing the active conversation creates a clean compose view.
                self.assertTrue(assistant.delete_conversation(other_id))
                self.assertEqual(assistant.chat.toPlainText(), "")
                self.assertTrue(assistant.restore_conversation(other_id))
            finally:
                win.close()
            rows, _ = store.catalog()
            self.assertNotIn(cid, rows)
            self.assertFalse(rows[other_id]["deleted"])
            self.assertEqual(Path(project.json_path).read_bytes(), original)
            self.assertEqual(Project.load(project.folder).pipeline.l_freq, 2.5)

    def test_stale_window_cannot_revive_a_deleted_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConversationStore(tmp)
            row = dict(id="one", title="讨论", revision=0, deleted=False)
            store.save(row, {"draft":"第一版"})
            other, _ = store.catalog()
            store.change(row, row["title"], True)
            with self.assertRaises(ValueError):
                store.save(other["one"], {"draft":"旧窗口"})
            store.purge(row)
            with self.assertRaises(ValueError):
                store.save(other["one"], {"draft":"旧窗口"})
            self.assertEqual(store.catalog()[0], {})
