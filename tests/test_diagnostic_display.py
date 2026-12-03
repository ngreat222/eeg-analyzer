import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from eegapp import compat
from eegapp.core import project as pj
from eegapp.core.analysis import Result
from eegapp.ui.main_window import MainWindow


class DiagnosticDisplayTests(unittest.TestCase):
    def test_legacy_diagnostics_collapse_on_reopen_without_editing_saved_messages(self):
        compat.setup()
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = pj.Project(str(root / "history"))
            project.save()
            win = MainWindow(settings=QSettings(str(root / "window.ini"), QSettings.IniFormat))
            win.setAttribute(Qt.WA_DontShowOnScreen)
            text = "SSL unexpected_eof_while_reading"
            old = [dict(kind="message", who=who, text=value) for who, value in (
                ("你", text), ("请求失败", text), ("错误解析 · 本地", "本地旧详情"),
                ("DeepSeek · 错误解析", "模型旧详情"), ("DeepSeek", text),
                ("不是服务商 · 错误解析", "普通消息"))]
            modern = dict(kind="diagnostic", stage="分段", symptom="示例缺少事件。",
                          action="先核对事件表。", model_note="新版补充说明")
            with patch("eegapp.ui.assistant_panel.QSettings", return_value=QSettings(str(root/"assistant.ini"), QSettings.IniFormat)):
                try:
                    win.show()
                    win.set_project(project, quiet=True)
                    win.ai_action.setChecked(True)
                    panel = win.assistant
                    cid = panel.session_id
                    data = dict(entries=[*old, modern], history=[], refs=[], draft="", pending=0)
                    panel.store.save(panel.catalog[cid], data)
                    panel.load_conversations()
                    app.processEvents()
                    self.assertEqual(panel.chat.toPlainText().count(text), 2)
                    self.assertIn("普通消息", panel.chat.toPlainText())
                    self.assertNotIn("本地旧详情", panel.chat.toPlainText())
                    toggles = [b for b in panel.chat.findChildren(QPushButton) if b.text() == "查看详情"]
                    self.assertEqual(len(toggles), 2)
                    for button, expected in zip(toggles, ("请求失败\n"+text, "新版补充说明")):
                        detail = next(w for w in button.parentWidget().findChildren(QLabel) if expected in w.text())
                        self.assertTrue(detail.isHidden())
                        button.click()
                        self.assertFalse(detail.isHidden())
                        if "请求失败" in expected:
                            self.assertIn("错误解析 · 本地\n本地旧详情", detail.text())
                            self.assertIn("DeepSeek · 错误解析\n模型旧详情", detail.text())
                    self.assertEqual(panel.entries, data["entries"])
                    self.assertEqual(panel.store.read(cid), data)
                finally:
                    win.close()
                    app.processEvents()

    def test_failed_rerun_does_not_replace_the_result_or_open_the_assistant(self):
        compat.setup()
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefs = QSettings(str(root / "assistant.ini"), QSettings.IniFormat)
            project = pj.make_demo_project(str(root / "demo"), n_subs=1, n_per_cond=4, sfreq=100)
            win = MainWindow(settings=QSettings(str(root / "window.ini"), QSettings.IniFormat))
            win.setAttribute(Qt.WA_DontShowOnScreen)
            def settle(task):
                self.assertIsNotNone(task)
                end = time.monotonic() + 20
                while win.runner.busy and time.monotonic() < end:
                    app.processEvents()
                    time.sleep(.01)
                app.processEvents()
                self.assertFalse(win.runner.busy)
            with patch("eegapp.ui.assistant_panel.QSettings", return_value=prefs), \
                    patch("eegapp.ui.common.show_error"), \
                    patch("eegapp.ui.assistant_panel.Studio.connection", return_value=("", "DeepSeek", "", "")):
                try:
                    win.show()
                    win.set_project(project, quiet=True)
                    win.open_analysis("ERP", subject=project.subjects[0].name)
                    page = win.pages["ERP"]
                    settings = {"scope": project.subjects[0].name}
                    settle(page.run_analysis("ERP", project, settings, lambda: Result("ERP", "已完成的波形")))
                    baseline = list(win.reports)
                    def fail():
                        raise ValueError("没有可用的事件 DEBUG_PRIVATE")
                    settle(page.run_analysis("ERP", project, settings, fail))
                    self.assertEqual(win.reports, baseline)
                    self.assertIn("上一次成功", page.run_notice.text())
                    self.assertFalse(win.ai_action.isChecked())
                    win.ai_action.setChecked(True)
                    panel = win.assistant
                    notices = [e for e in panel.entries if e["kind"] == "diagnostic"]
                    self.assertEqual(len(notices), 1)
                    self.assertIn("事件", notices[0]["action"])
                    self.assertNotIn("DEBUG_PRIVATE", str(notices[0]))
                    card_details = next(b for b in panel.chat.findChildren(QPushButton) if b.text() == "查看详情")
                    self.assertFalse(card_details.isChecked())
                    card_details.click()
                    self.assertTrue(card_details.isChecked())
                    self.assertEqual(card_details.text(), "收起详情")
                finally:
                    win.close()
                    app.processEvents()


if __name__ == "__main__":
    unittest.main()
