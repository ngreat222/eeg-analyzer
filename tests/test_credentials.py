import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from eegapp.core import credentials


class CredentialTests(unittest.TestCase):
    def test_request_authentication_stays_at_configured_endpoint(self):
        from urllib.request import HTTPRedirectHandler
        from eegapp.core import workbench
        secret = secrets.token_urlsafe(32)

        def reply(request, *args):
            self.assertEqual(request.get_header("Authorization"), "Bearer " + secret)
            moved = HTTPRedirectHandler().redirect_request(
                request, None, 302, "moved", {}, "https://another.invalid/api")
            self.assertFalse(moved.has_header("Authorization"))
            return {"role": "assistant", "content": "ok"}
        with patch.object(workbench, "_model_message", side_effect=reply):
            answer, _, _ = workbench.discuss(workbench.initial_state(), [], [], "你好",
                                             secret, endpoint="https://model.invalid")
            self.assertEqual(answer, "ok")

    def test_endpoint_identity(self):
        normalize = credentials.normalize_url
        self.assertEqual(normalize(" HTTPS://Service.Test:443/v1/ "), "https://service.test/v1")
        self.assertEqual(normalize("http://[::1]:80/"), "http://[::1]")
        base = "https://service.test/v1"
        slot = credentials.credential_id("DeepSeek", base)
        self.assertNotEqual(slot, credentials.credential_id("custom", base))
        self.assertNotEqual(slot, credentials.credential_id("DeepSeek", base + "/other"))
        for bad in ("http://remote.test", "https://abc@remote.test", "https://remote.test/?q=1",
                    "https://remote.test/#token", "ftp://localhost", "https://remote.test:nan",
                    "https://remote.test" + chr(92) + "abc"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize(bad)

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "requires an OS credential vault")
    def test_persistence_in_another_process(self):
        provider = "BIAP test"
        base = "https://" + secrets.token_hex(16) + ".invalid/v1"
        code = ("import sys; from eegapp.core import credentials as c; "
                "sys.exit(0 if c.read_key(sys.argv[1],sys.argv[2]) == sys.stdin.read() else 1)")
        try:
            for _ in range(2):
                secret = secrets.token_urlsafe(40)
                credentials.write_key(provider, base, secret)
                subprocess.run([sys.executable, "-c", code, provider, base],
                               cwd=Path(__file__).resolve().parents[1], input=secret,
                               text=True, timeout=30, check=True)
                self.assertFalse(credentials.read_key("Other", base))
        finally:
            credentials.delete_key(provider, base)
        self.assertFalse(credentials.read_key(provider, base))


class ConnectionDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import QSettings
        from eegapp.ui import assistant_panel

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.ini = self.folder / "empty.ini"
        self.prefs = QSettings(str(self.ini), QSettings.IniFormat)
        prefs = patch.object(assistant_panel, "QSettings", return_value=self.prefs)
        prefs.start()
        self.addCleanup(prefs.stop)
        self.panel = assistant_panel.Studio(self.folder / "workspace.json")
        self.addCleanup(self.panel.close)
        self.provider = "自定义兼容服务"
        self.base = "https://" + secrets.token_hex(12) + ".invalid"
        self.secret = secrets.token_urlsafe(28)

    def dialog(self, flow):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QFormLayout, QPushButton
        errors = []

        def interact():
            dlg = QApplication.activeModalWidget()
            try:
                form = dlg.layout()
                model, url, key = (form.itemAt(i, QFormLayout.FieldRole).widget() for i in (1, 2, 3))
                forget = next(b for b in dlg.findChildren(QPushButton) if "移除" in b.text())
                apply = flow(dlg.findChild(QComboBox), model, url, key, dlg.findChild(QCheckBox), forget)
                dlg.accept() if apply else dlg.reject()
            except Exception as exc:
                errors.append(exc)
                dlg.reject()
        QTimer.singleShot(0, interact)
        result = self.panel.configure()
        if errors:
            raise errors[0]
        return result

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "requires an OS credential vault")
    def test_real_dialog_reopen_switch_and_forget(self):
        from eegapp.ui import assistant_panel
        self.addCleanup(credentials.delete_key, self.provider, self.base)
        def save(provider, model, url, key, remember, forget):
            provider.setCurrentText(self.provider)
            model.setText("local-test")
            url.setText(self.base.upper() + ":443/")
            key.setText("disposable")
            url.setText(self.base)
            self.assertFalse(key.text())
            self.assertTrue(remember.isChecked())
            key.setText(self.secret)
            return True
        self.assertTrue(self.dialog(save))
        self.assertEqual(self.panel.connection()[0], self.secret)
        self.assertNotIn(self.secret.encode(), self.ini.read_bytes())
        self.panel.close()
        self.panel = assistant_panel.Studio(self.folder / "workspace.json")
        self.addCleanup(self.panel.close)
        self.assertEqual(self.panel.connection()[0], self.secret)

        def cancel(provider, model, url, key, remember, forget):
            self.assertFalse(key.text())
            self.assertTrue(forget.isEnabled())
            forget.click()
            provider.setCurrentText("DeepSeek")
            self.assertFalse(key.text())
            return False
        self.assertFalse(self.dialog(cancel))
        self.assertEqual(self.panel.connection()[0], self.secret)

        def only_this_session(provider, model, url, key, remember, forget):
            remember.setChecked(False)
            return True
        self.assertTrue(self.dialog(only_this_session))
        self.assertFalse(credentials.read_key(self.provider, self.base))
        self.assertEqual(self.panel.connection()[0], self.secret)
        def remember_again(provider, model, url, key, remember, forget):
            self.assertFalse(remember.isChecked())
            remember.setChecked(True)
            return True
        self.assertTrue(self.dialog(remember_again))
        self.assertEqual(credentials.read_key(self.provider, self.base), self.secret)

        def forget_confirm(provider, model, url, key, remember, forget):
            forget.click()
            return True
        self.assertTrue(self.dialog(forget_confirm))
        self.assertFalse(self.panel.connection()[0])
        self.assertFalse(credentials.read_key(self.provider, self.base))

    def test_failure_session_only_and_environment(self):
        panel = self.panel
        with patch.object(credentials, "write_key", side_effect=credentials.VaultError("offline")):
            with self.assertRaises(credentials.VaultError):
                panel._save_connection_key(self.provider, self.base, self.secret, True, False)
        group = "credentials/" + credentials.credential_id(self.provider, self.base)
        self.assertFalse(self.prefs.value(group + "/saved", False, type=bool))
        panel._save_connection_key(self.provider, self.base, self.secret, False, False)
        self.assertEqual(panel.keys[(self.provider, self.base)], self.secret)
        panel._save_connection_key(self.provider, self.base, "", False, True)
        self.assertFalse(panel.keys)
        panel.provider = "通义千问"
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": self.secret}):
            self.assertEqual(panel.connection()[0], self.secret)
            self.prefs.setValue(panel.provider + "/url", self.base)
            self.assertFalse(panel.connection()[0])
        self.prefs.sync()
        self.assertNotIn(self.secret.encode(), self.ini.read_bytes())
