import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import project as pj
from eegapp.ui.main_window import MainWindow


class AgentTeamWindowTests(unittest.TestCase):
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
        self.assertTrue(predicate(), "工作窗口未在预期时间内完成")

    def test_review_from_composer_writes_only_selected_component(self):
        # Exercise both concurrent HTTP requests, their coordinator and the real
        # project writer. The scripted endpoint never receives personal data.
        requests = []
        overlap = threading.Barrier(2)

        class Model(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                system, user = body["messages"]
                role = system["content"].split("。", 1)[0]
                parts = user["content"]
                context = json.loads(parts if isinstance(parts, str) else parts[0]["text"])
                names = context["实际绑定的成分图"]
                images = sum(p["type"] == "image_url" for p in parts) if isinstance(parts, list) else 0
                requests.append((role, context, images))
                reply = {"summary": "已核对本次记录。", "ready": True}
                if "协调智能体" not in role:
                    overlap.wait(timeout=10)
                    reply["components"] = [
                        {"target": name, "decision": "keep" if i == 2 and "复核智能体" in role else "exclude",
                         "reason": f"本次图像的独立判断 {i}"}
                        for i, name in enumerate(names)]
                payload = json.dumps({"choices": [{"message": {
                    "role": "assistant", "content": json.dumps(reply, ensure_ascii=False)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        service = threading.Thread(target=server.serve_forever, daemon=True)
        service.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefs = QSettings(str(root / "assistant.ini"), QSettings.IniFormat)
            project = pj.Project(str(root / "demo"))
            sample = compat.resource_path("sample_data", "eeglab_data.set")
            rec, other = [pj.add_raw_files(project, [sample], subject=s)[0] for s in ("甲", "乙")]
            subject, _ = project.get_rec(rec.id)
            subject.locs = compat.resource_path("sample_data", "eeglab_chan32.locs")
            subject.rename_from_locs = True
            project.pipeline = pj.Pipeline(ica_n="3", ica_auto_eog=False, notch=0)
            project.save()
            settings = QSettings(str(root / "window.ini"), QSettings.IniFormat)
            win = MainWindow(settings=settings)
            win.setAttribute(Qt.WA_DontShowOnScreen)
            with patch("eegapp.ui.assistant_panel.QSettings", return_value=prefs):
                try:
                    win.show()
                    win.set_project(project, quiet=True)
                    win.goto("预处理", rec.id)
                    pre = win.pages["预处理"]
                    pre.fit_ica()
                    self.wait_for(lambda: not win.runner.busy)
                    self.assertEqual(pre.ica.n_components_, 3)
                    win.ai_action.setChecked(True)
                    panel = win.assistant
                    panel.team_mode.setCurrentIndex(panel.team_mode.findData("team"))
                    self.assertEqual(panel.team_mode.currentData(), "team")
                    before = Path(project.json_path).read_bytes()
                    endpoint = f"http://127.0.0.1:{server.server_port}/v1"
                    with patch.object(panel, "connection", return_value=("test", "DeepSeek", "test-vision", endpoint)):
                        panel.edit.setPlainText("只复核当前记录的 ICA 成分，给我排除建议。")
                        panel.send.click()
                        self.wait_for(panel.send.isEnabled)
                    self.assertEqual(len(requests), 3, panel.chat.toPlainText())
                    self.assertCountEqual([i[2] for i in requests], [3, 3, 0])
                    self.assertEqual(len(requests[-1][1]["独立意见"]), 2)
                    self.assertTrue(all("独立意见" not in item[1] for item in requests[:2]))
                    self.assertIn("IC-002", panel.chat.toPlainText())
                    self.assertEqual([p["component"] for p in panel.proposals], [0, 1])
                    self.assertEqual(before, Path(project.json_path).read_bytes())
                    panel.open_review()
                    for i in range(panel.pending.count()):
                        panel.pending.item(i).setCheckState(Qt.Checked if i == 1 else Qt.Unchecked)
                    panel.accept()
                    saved = pj.Project.load(project.folder)
                    self.assertEqual(saved.get_rec(rec.id)[1].ica_exclude, [1])
                    self.assertEqual(saved.get_rec(other.id)[1].ica_exclude, [])
                    self.assertEqual(pre.marked_components(), {1})
                    self.assertEqual([p["component"] for p in panel.proposals], [0])
                    self.assertFalse(rec.clean_file)
                    self.assertFalse(win.reports)
                    win.goto("预处理", other.id)
                    before_switch_apply = Path(project.json_path).read_bytes()
                    panel.pending.item(0).setCheckState(Qt.Checked)
                    with patch.object(panel, "warn") as warning:
                        panel.accept()
                    self.assertTrue(warning.called)
                    self.assertEqual(before_switch_apply, Path(project.json_path).read_bytes())
                finally:
                    win.close()
                    self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
