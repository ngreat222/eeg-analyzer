"""Exercise the actual desktop launcher, using projects and settings under a temporary folder."""
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QAbstractButton, QFileDialog, QInputDialog, QLabel, QMessageBox

from eegapp import APP_FULL_NAME, APP_NAME, __version__, compat
from eegapp.core import project as pj
from eegapp.ui.welcome_window import WelcomeWindow


class WelcomeFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = QSettings(str(self.root / "desktop.ini"), QSettings.IniFormat)
        self.enterContext(patch("eegapp.ui.main_window.PROJECTS_ROOT", str(self.root / "projects")))
        self.enterContext(patch("eegapp.ui.welcome_window.PROJECTS_ROOT", str(self.root / "projects")))
        self.enterContext(patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok))

    def start(self):
        launcher = WelcomeWindow(settings=self.settings)
        launcher.setAttribute(Qt.WA_DontShowOnScreen)
        launcher.show()
        self.app.processEvents()

        def close():
            if launcher.workspace is not None:
                launcher.workspace.close()
            launcher.close()
            self.app.processEvents()

        self.addCleanup(close)
        self.assertIsNone(launcher.workspace)
        return launcher

    def study(self):
        project = pj.Project(str(self.root / "原项目"), "原项目")
        sample = compat.resource_path("sample_data", "eeglab_data.set")
        pj.add_raw_files(project, [sample], "S01", "图像")
        pj.add_raw_files(project, [sample], "S01", "文本")
        project.pipeline.notch = 60.0
        project.save()
        return project

    def click(self, widget):
        self.assertTrue(widget.isVisible(), widget.text())
        self.assertTrue(widget.isEnabled(), widget.text())
        widget.click()
        self.app.processEvents()

    def wait_for(self, condition, message):
        deadline = time.monotonic() + 45
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(condition(), message)

    def workspace(self, launcher):
        self.wait_for(lambda: launcher.workspace is not None and launcher.workspace.isVisible(),
                      "工作窗口未打开")
        return launcher.workspace

    def go_home(self, workspace):
        button = next(b for b in workspace.findChildren(QAbstractButton) if b.isVisible()
                      and (b.text() == "欢迎页" or b.accessibleName() == "欢迎页"))
        self.click(button)

    def test_new_and_cancel_then_resume_after_restart(self):
        launcher = self.start()
        page = launcher.welcome
        self.assertEqual(launcher.windowTitle(), f"欢迎使用 {APP_NAME} {__version__}")
        self.assertEqual(page.findChild(QLabel, "BrandName").text(), APP_NAME)
        self.assertIn(APP_FULL_NAME, [label.text() for label in page.findChildren(QLabel) if label.isVisible()])
        self.assertFalse(page.resume_button.isVisible())
        with patch.object(QInputDialog, "getText", return_value=("", False)):
            self.click(page.first_new)
        with patch.object(QInputDialog, "getText", return_value=("已取消", True)), \
                patch.object(QFileDialog, "getExistingDirectory", return_value=""):
            self.click(page.first_new)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=""):
            self.click(page.open_button)
        self.assertTrue(page.isVisible())
        self.assertFalse(list(self.root.rglob("project.json")))
        with patch.object(QInputDialog, "getText", return_value=("新建试验", True)), \
                patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.root)):
            self.click(page.first_new)
        window = self.workspace(launcher)
        self.assertEqual(window.windowTitle(), f"新建试验 — {APP_NAME} {__version__}")
        self.assertEqual(window.findChild(QLabel, "Brand").text(), APP_NAME)
        folder = self.root / "新建试验"
        self.assertEqual(pj.Project.load(str(folder)).name, "新建试验")
        self.assertEqual(Path(window.project.folder), folder)
        self.assertIs(window.stack.currentWidget(), window.pages["项目"])
        self.go_home(window)
        self.click(page.resume_button)
        self.assertIs(self.workspace(launcher), window)
        self.go_home(window)
        launcher.close()
        self.app.processEvents()
        self.settings.sync()
        self.settings = QSettings(str(self.root / "desktop.ini"), QSettings.IniFormat)
        reopened = self.start()
        self.assertTrue(reopened.welcome.resume_button.isVisible())
        self.click(reopened.welcome.resume_button)
        self.assertEqual(Path(self.workspace(reopened).project.folder), folder)

    def test_missing_or_invalid_manifest_and_open_other_project(self):
        project = self.study()
        original_path = Path(project.json_path)
        pristine = original_path.read_bytes()
        self.settings.setValue("last_project", project.folder)
        launcher = self.start()
        page = launcher.welcome
        self.assertTrue(page.resume_button.isVisible())
        original_path.rename(self.root / "moved-manifest.json")
        self.click(page.resume_button)
        self.assertTrue(page.isVisible())
        broken = self.root / "损坏的项目"
        broken.mkdir()
        invalid = b"not a manifest"
        (broken / "project.json").write_bytes(invalid)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(broken)):
            self.click(page.open_button)
        self.assertTrue(page.isVisible())
        self.assertEqual((broken / "project.json").read_bytes(), invalid)
        (self.root / "moved-manifest.json").rename(original_path)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=project.folder):
            self.click(page.open_button)
        window = self.workspace(launcher)
        self.assertEqual(len(window.project.subjects[0].recordings), 2)
        self.assertEqual(window.project.pipeline.notch, 60.0)
        self.assertEqual(original_path.read_bytes(), pristine)

    def test_sample_preview_and_independent_single_step(self):
        study = self.study()
        original = Path(study.json_path).read_bytes()
        self.settings.setValue("last_project", study.folder)
        launcher = self.start()
        page = launcher.welcome
        self.click(page.example_button)
        for name in ("Fz", "Cz", "Pz", "全部"):
            self.click(page.channel_buttons[name])
            self.assertEqual(page.sample_wave.channel, name)
            self.assertTrue(page.channel_buttons[name].isChecked())
            self.assertEqual(page.stat_value.text(), {
                "Fz": "104.1 µV", "Cz": "136.8 µV", "Pz": "150.5 µV", "全部": "3 个通道",
            }[name])
        self.click(page.back_button)
        self.assertTrue(page.resume_button.isVisible())
        self.assertIsNone(launcher.workspace)
        self.assertEqual(list(self.root.rglob("project.json")), [Path(study.json_path)])
        self.click(page.example_button)
        self.click(page.start_button)
        window = self.workspace(launcher)
        self.assertNotEqual(window.project.folder, study.folder)
        self.assertTrue(Path(window.project.folder).is_relative_to(self.root))
        pre = window.pages["预处理"]
        self.assertIs(window.stack.currentWidget(), pre)
        subject, record = next(iter(window.project.recordings()))
        self.assertEqual(Path(record.source).name, "eeglab_data.set")
        self.assertTrue(Path(record.source).is_file())
        self.assertTrue(Path(subject.locs).is_file())
        pre.step_picker.setCurrentText("高低通")
        self.click(pre.run_step_btn)
        self.wait_for(lambda: not window.runner.busy and bool(record.clean_file), "示例单步处理未写回")
        reopened = pj.Project.load(window.project.folder)
        saved = reopened.get_rec(record.id)[1]
        self.assertTrue(Path(reopened.path(saved.clean_file)).is_file())
        self.assertTrue(saved.step_history)
        self.assertEqual(Path(study.json_path).read_bytes(), original)
        active = window.project
        self.go_home(window)
        self.click(page.resume_button)
        self.assertIs(self.workspace(launcher).project, active)
        self.go_home(window)
        self.click(page.example_button)
        self.click(page.start_button)
        self.assertIs(self.workspace(launcher).project, active)
        self.assertEqual(len(active.recordings()), 1)
        self.assertEqual(active.recordings()[0][1].clean_file, saved.clean_file)
        self.assertEqual(len(list(self.root.rglob("project.json"))), 2)
        self.assertEqual(Path(study.json_path).read_bytes(), original)

    def test_damaged_previous_sample_opens_a_fresh_copy(self):
        broken = self.root / "projects" / "EEGLAB 示例项目"
        broken.mkdir(parents=True)
        manifest = broken / "project.json"
        manifest.write_bytes(b"truncated project manifest")
        self.settings.setValue("last_project", str(broken))
        self.settings.setValue("welcome/sample_project", str(broken))
        launcher = self.start()
        page = launcher.welcome
        self.assertFalse(page.resume_button.isVisible())
        self.click(page.example_button)
        self.click(page.start_button)
        window = self.workspace(launcher)
        fresh = Path(window.project.folder)
        self.assertEqual(fresh.parent, broken.parent)
        self.assertNotEqual(fresh, broken)
        self.assertEqual(window.stack.currentWidget(), window.pages["预处理"])
        self.assertEqual(len(pj.Project.load(str(fresh)).recordings()), 1)
        self.assertEqual(Path(self.settings.value("welcome/sample_project")), fresh)
        self.assertEqual(manifest.read_bytes(), b"truncated project manifest")
