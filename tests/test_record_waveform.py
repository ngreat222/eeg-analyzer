import os
import tempfile
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import project as pj
from eegapp.ui.main_window import MainWindow


class RecordWaveformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, widget):
        deadline = time.monotonic() + 60
        while widget.jobs and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertFalse(widget.jobs)
        self.assertFalse(widget.plot.status, widget.plot.status)

    def test_raw_click_drag_navigation_and_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = pj.Project(str(Path(tmp) / "wave"))
            path = compat.resource_path("sample_data", "eeglab_data.set")
            first, = pj.add_raw_files(project, [path], subject="A")
            second, = pj.add_raw_files(project, [path], subject="B")
            project.save()
            window = MainWindow(settings=QSettings(str(Path(tmp)/"settings.ini"), QSettings.IniFormat))
            window.setAttribute(Qt.WA_DontShowOnScreen)
            window.resize(1400, 950)
            window.show()
            try:
                window.set_project(project, quiet=True)
                window.goto("预处理", first.id)
                page = window.pages["预处理"]
                wave = page.record_wave
                self.wait(wave)
                self.assertEqual(wave.plot.samples.shape, (8, 1024))
                self.assertGreater(wave.plot.samples.std(), 1.)
                self.assertEqual(wave.plot.start, 0)
                self.assertTrue(wave.isVisibleTo(window))
                QTest.mouseClick(wave.mode_buttons["坏导"], Qt.LeftButton)
                track = wave.plot
                rect = track.plot_rect()
                row = QPoint(12, int(rect.top()+rect.height()/16))
                ch = track.names[0]
                QTest.mouseClick(track,Qt.LeftButton, pos=row)
                restored = pj.Project.load(project.folder)
                self.assertEqual(restored.get_rec(first.id)[1].bads, [ch])
                self.assertEqual(restored.get_rec(second.id)[1].bads, [])
                QTest.mouseClick(wave.undo,Qt.LeftButton)
                self.assertEqual(pj.Project.load(project.folder).get_rec(first.id)[1].bads, [])
                QTest.mouseClick(track,Qt.LeftButton, pos=row)
                QTest.mouseClick(wave.next,Qt.LeftButton)
                self.wait(wave)
                self.assertEqual(wave.plot.start,8)
                QTest.mouseClick(wave.mode_buttons["坏段"],Qt.LeftButton)
                rect = track.plot_rect()
                start = QPoint(int(rect.left()+rect.width()/4),row.y())
                end = QPoint(int(rect.left()+rect.width()/2),row.y())
                QTest.mousePress(track,Qt.LeftButton,pos=start)
                QTest.mouseMove(track,end)
                QTest.mouseRelease(track,Qt.LeftButton,pos=end)
                saved = pj.Project.load(project.folder).get_rec(first.id)[1]
                self.assertAlmostEqual(saved.bad_segments[0][0],10,delta=.04)
                self.assertAlmostEqual(saved.bad_segments[0][1],12,delta=.04)
                page.recs.setCurrentIndex(page.recs.findData(second.id))
                self.wait(wave)
                self.assertFalse(track.bads)
                self.assertFalse(track.segments)
                page.recs.setCurrentIndex(page.recs.findData(first.id))
                self.wait(wave)
                self.assertEqual(track.bads, {ch})
                self.assertEqual(track.segments,saved.bad_segments)
                if target := os.environ.get("BIAP_WAVE_QA_SCREENSHOT"):
                    QTest.mouseClick(wave.mode_buttons["坏导"],Qt.LeftButton)
                    self.app.processEvents()
                    self.assertTrue(window.grab().save(target))
            finally:
                window.close()
