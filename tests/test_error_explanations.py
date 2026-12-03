import json
import os
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget

from eegapp.core.error_explanation import classify, model_explanation
from eegapp.ui.error_assistant import ErrorAssistant


class ModelBoundary(unittest.TestCase):
    def test_only_normalized_diagnostics_reach_provider_with_no_tools(self):
        private = r"C:\secret\Participant123.csv token=sk-dummy-test [0.4592831]"
        issue = classify("分段 " + private, "没有可用的事件。 " + private, private)
        with patch("eegapp.core.workbench._read_model_reply", return_value={"content": "请检查本条记录的事件。"}) as read:
            self.assertIn("事件", model_explanation(issue, ("test-key", "DeepSeek", "my-model", "https://example.invalid/v1")))
        request, _, cancelled = read.call_args.args
        body = json.loads(request.data)
        self.assertEqual(set(body), {"model", "messages", "max_tokens"})
        self.assertIsNone(cancelled)
        self.assertNotIn("Authorization", request.headers)
        self.assertIn("Authorization", request.unredirected_hdrs)
        for fragment in ("secret", "Participant123", "sk-dummy-test", "0.4592831"):
            self.assertNotIn(fragment, str(body))
        self.assertIn("事件", body["messages"][1]["content"])

    def test_fallback_is_safe_with_arbitrary_error_text(self):
        issue = classify("ATTACK-SUBJECT", "sample: private!!!", "private traceback")
        self.assertNotIn("private", issue.summary())
        self.assertIn("日志", issue.summary())
        self.assertIn("模型服务", classify("模型请求", "unexpected_eof_while_reading SSL").summary())


class StudioStub(QWidget):
    def __init__(self):
        super().__init__()
        self.host = None
        self.bound, self.session_id = object(), "thread-1"
        self.messages = []
        self.config = ("", "DeepSeek", "demo", "https://example.invalid")
        self.guide = ErrorAssistant(self)

    def connection(self):
        return self.config

    def record_diagnostic(self, issue, technical):
        self.messages.append((issue.stage, issue.summary()))
        return lambda note: self.messages.append(("已展开的详情", note))


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.studio = StudioStub()

    def tearDown(self):
        self.studio.close()
        self.studio.deleteLater()

    def wait_until(self, done):
        end = time.monotonic() + 5
        while not done() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(done())

    def test_offline_duplicate_and_failed_request_return_local_explanation(self):
        with patch("eegapp.core.error_explanation.model_explanation") as net:
            for _ in range(2):
                self.studio.guide.report("分段", "没有可用的事件")
            self.assertEqual(len(self.studio.messages), 1)
            self.studio.config = ("unused", *self.studio.config[1:])
            self.studio.guide.report("模型请求", "SSL EOF", remote=False)
            self.assertIn("连接", self.studio.messages[-1][1])
            net.assert_not_called()

    def test_network_failure_no_recursion_or_action(self):
        self.studio.config = ("unused", *self.studio.config[1:])
        with patch("eegapp.core.error_explanation.model_explanation", side_effect=OSError("secret")) as net:
            self.studio.guide.report("ERP", "缺少已选条件")
            self.wait_until(lambda: not self.studio.guide.pending)
            net.assert_called_once()
            self.assertEqual(len(self.studio.messages), 1)
            self.assertNotIn("secret", str(self.studio.messages))

    def test_late_reply_dropped_on_project_conversation_and_close(self):
        for change in ("project", "session", "closed"):
            with self.subTest(change=change):
                release = threading.Event()
                def wait(*_):
                    release.wait(3)
                    return "stale reply"
                self.studio.config = ("unused", *self.studio.config[1:])
                self.studio.guide.invalidate()
                with patch("eegapp.core.error_explanation.model_explanation", side_effect=wait):
                    self.studio.guide.report("分段", "没有可用的事件")
                    if change == "project":
                        self.studio.bound = object()
                    elif change == "session":
                        self.studio.session_id += "x"
                    else:
                        self.studio.guide.invalidate()
                    release.set()
                    self.wait_until(lambda: not self.studio.guide.pending)
                    self.assertNotIn("stale reply", str(self.studio.messages))
