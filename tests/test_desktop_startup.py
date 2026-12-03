"""Exercise the same lock and activation pipe used by the desktop entry point."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PROBE = """
import os, sys, time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget
from eegapp.ui.startup import DesktopInstance
folder = Path(sys.argv[1])
app = QApplication([])
owner = DesktopInstance(folder)
if not owner.start():
    sys.exit(0)
(folder / str(os.getpid())).touch()
if sys.argv[2] == "crash":
    os._exit(23)
window = QWidget()
owner.window = window
window.showMinimized()
def restored():
    if not window.isMinimized() and window.isVisible():
        (folder / 'restored').touch()
        app.quit()
owner.server.newConnection.connect(restored)
# Block the primary event loop to simulate startup while another process clicks the icon.
time.sleep(0.4)
QTimer.singleShot(8000, app.quit)
app.exec()
owner.close()
"""


class DesktopStartupTest(unittest.TestCase):
    def test_first_paint_without_analysis_or_update_dependencies(self):
        # A fresh interpreter makes this independent of the order of GUI tests.
        code = """
import sys, tempfile
from pathlib import Path
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from eegapp.ui.welcome_window import WelcomeWindow
app = QApplication([])
with tempfile.TemporaryDirectory() as folder:
    window = WelcomeWindow(QSettings(str(Path(folder) / "test.ini"), QSettings.IniFormat))
    window.show()
    app.processEvents()
    assert not window.welcome.open_button.icon().isNull()
    assert not window.welcome.folder.pixmap().isNull()
    assert not {"qtawesome", "matplotlib", "pandas", "mne", "torch", "eegapp.core.updater"}.intersection(sys.modules)
    window.close()
"""
        subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, timeout=30, check=True)

    def launch(self, folder, mode="normal"):
        return subprocess.Popen(
            [sys.executable, "-c", PROBE, str(folder), mode],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def test_concurrent_launch_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            crashed = self.launch(folder, "crash")
            crashed.communicate(timeout=10)
            self.assertEqual(crashed.returncode, 23)
            previous = {p for p in folder.iterdir() if p.name.isdecimal()}
            processes = [self.launch(folder), self.launch(folder)]
            for process in processes:
                out, err = process.communicate(timeout=15)
                self.assertEqual(process.returncode, 0, (out, err))
            self.assertTrue((folder / "restored").exists())
            actual = {p for p in folder.iterdir() if p.name.isdecimal()} - previous
            self.assertEqual(len(actual), 1)


if __name__ == "__main__":
    unittest.main()
