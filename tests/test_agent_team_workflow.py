import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import project as pj, workbench
from eegapp.core.analysis import Result
from eegapp.ui.main_window import MainWindow


class TeamWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate):
        deadline = time.monotonic() + 90
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.015)
        self.assertTrue(predicate(), "工作窗口未按时完成本轮操作")

    def run_review_then_export(self, accept):
        roles, executed = [], []

        def model(request, provider, progress, cancelled):
            body = json.loads(request.data)
            if "tools" in body:
                spec = body["tools"][0]["function"]
                self.assertEqual(spec["name"], "run_single_step")
                step, = spec["parameters"]["properties"]["step"]["enum"]
                executed.append(step)
                return {"role": "assistant", "content": None, "tool_calls": [{
                    "id": str(len(executed)), "type": "function", "function": {
                        "name": "run_single_step", "arguments": json.dumps({"step": step})}}]}
            system, user = body["messages"]
            role = system["content"].split("。", 1)[0]
            roles.append(role)
            parts = user["content"]
            context = json.loads(parts[0]["text"] if isinstance(parts, list) else parts)
            result = {"summary": "已核对当前记录的成分图和分段。", "ready": True}
            if "协调智能体" not in role:
                result["components"] = [
                    {"target": name, "decision": "exclude" if i == 0 else "keep", "reason": "复核测试意见"}
                    for i, name in enumerate(context["实际绑定的成分图"])]
            return {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = pj.Project(str(root / "项目"))
            sample = compat.resource_path("sample_data", "eeglab_data.set")
            rec, other = [pj.add_raw_files(project, [sample], subject=s)[0] for s in ("甲", "乙")]
            subject, _ = project.get_rec(rec.id)
            subject.locs = compat.resource_path("sample_data", "eeglab_chan32.locs")
            subject.rename_from_locs = True
            rec.condition = "目标条件"
            project.pipeline = pj.Pipeline(ica_n="3", ica_auto_eog=False, notch=0, reject_uv=0)
            project.save()
            _, _, epochs = pj.epoch_record(project, rec, source="raw", log=lambda _: None)
            expected_counts = pj.retained_condition_counts(epochs)
            self.assertEqual((expected_counts["目标条件/square"], expected_counts["目标条件/rt"]), (80, 74))
            epoch_path = Path(project.path(rec.record_epochs_file))
            epoch_stamp = epoch_path.stat().st_mtime_ns

            prefs = QSettings(str(root / "assistant.ini"), QSettings.IniFormat)
            with patch("eegapp.ui.assistant_panel.QSettings", return_value=prefs):
                win = MainWindow(settings=QSettings(str(root / "window.ini"), QSettings.IniFormat))
                try:
                    win.setAttribute(Qt.WA_DontShowOnScreen)
                    win.show()
                    win.set_project(project, quiet=True)
                    win.goto("预处理", rec.id)
                    pre = win.pages["预处理"]
                    pre.fit_ica()
                    self.wait_for(lambda: not win.runner.busy)
                    self.assertEqual(pre.ica.n_components_, 3)
                    foreign_title = f"先前结果仅属于 {other.id}"
                    win.reports.append((datetime.now(), Result("ERP", foreign_title)))
                    win.ai_action.setChecked(True)
                    panel = win.assistant
                    panel.team_mode.setCurrentIndex(panel.team_mode.findData("team"))
                    connection = ("test", "DeepSeek", "test-vision", "http://localhost/biap-test")
                    with patch.object(panel, "connection", return_value=connection), \
                            patch.object(workbench, "_model_message", side_effect=model):
                        panel.edit.setPlainText("复核 ICA，再做 ERP 并导出报告。")
                        panel.send.click()
                        self.wait_for(panel.send.isEnabled)
                        self.assertEqual(len(roles), 3, panel.chat.toPlainText())
                        self.assertIn("目标条件/square 80", panel.chat.toPlainText())
                        self.assertIn("目标条件/rt 74", panel.chat.toPlainText())
                        self.assertEqual(executed, [])
                        self.assertEqual([p["component"] for p in panel.proposals], [0], panel.chat.toPlainText())
                        self.assertFalse(rec.ica_exclude)
                        self.assertEqual(len(win.reports), 1)
                        self.assertFalse((Path(project.folder) / "报告").exists())
                        pending = panel.team_continuation
                        self.assertIsNotNone(pending, panel.chat.toPlainText())
                        panel.open_review()
                        panel.pending.item(0).setCheckState(Qt.Checked if accept else Qt.Unchecked)
                        panel.apply_team_continue.click()
                        if accept:
                            self.assertEqual(executed, [])
                            self.assertIs(panel.team_continuation, pending)
                            self.assertIn("已有分段", pending["button"].text())
                            self.assertIn("新标记", pending["button"].text())
                            self.assertEqual(pj.Project.load(project.folder).get_rec(rec.id)[1].ica_exclude, [0])
                            pending["button"].click()
                        self.assertFalse(panel.continue_team(pending))
                        self.wait_for(panel.send.isEnabled)
                    self.assertEqual(len(roles), 3, panel.chat.toPlainText())
                    self.assertEqual(executed, ["ERP", "报告导出"], panel.chat.toPlainText())
                    receipts = [r for tool, r in panel.trace if tool == "run_single_step"]
                    self.assertEqual([r.get("范围") for r in receipts], [rec.id, rec.id], str(receipts))
                    report = Path(receipts[-1]["已导出"])
                    self.assertEqual(list((Path(project.folder) / "报告").glob("*/报告.html")), [report])
                    html = report.read_text(encoding="utf-8")
                    self.assertIn(rec.id, html)
                    self.assertNotIn(foreign_title, html)
                    self.assertIn("ERP", html)
                    if accept:
                        self.assertIn("不包含随后保存的 ICA 标记", html)
                    self.assertTrue(list((report.parent / "图").glob("*.png")))
                    self.assertTrue(list((report.parent / "数据").iterdir()))
                    self.assertEqual(win.pages["报告"].record_name, rec.id)
                    self.assertEqual(len(win.pages["报告"].displayed_items), 1)
                    saved = pj.Project.load(project.folder)
                    target, alternate = [saved.get_rec(r.id)[1] for r in (rec, other)]
                    self.assertEqual(target.ica_exclude, [0] if accept else [])
                    self.assertEqual(alternate.ica_exclude, [])
                    self.assertFalse(target.clean_file)
                    if accept:
                        self.assertFalse(target.record_epochs_file)
                        self.assertFalse(saved.get_rec(rec.id)[0].epochs_file)
                    self.assertFalse(alternate.record_epochs_file)
                    self.assertEqual(epoch_path.stat().st_mtime_ns, epoch_stamp)
                    self.assertEqual(pj.retained_condition_counts(pj.read_epochs(str(epoch_path), preload=False)),
                                     expected_counts)
                finally:
                    win.close()
                    self.app.processEvents()

    def test_apply_ica_then_use_existing_epochs(self):
        self.run_review_then_export(accept=True)

    def test_keep_ica_and_use_existing_epochs(self):
        self.run_review_then_export(accept=False)


if __name__ == "__main__":
    unittest.main()
