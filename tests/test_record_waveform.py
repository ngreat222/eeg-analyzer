import os
import tempfile
import time
import unittest
from pathlib import Path

import mne
import numpy as np
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import project as pj
from eegapp.ui.main_window import MainWindow
from eegapp.ui.preprocess_page import parse_bad_segments
from eegapp.ui.segment_editor import SegmentEditor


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

    def test_voltage_range_is_shared_persisted_and_display_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = pj.Project(str(Path(tmp) / "study"))
            source = compat.resource_path("sample_data", "eeglab_data.set")
            record, = pj.add_raw_files(project, [source], subject="S01")
            project.save()
            settings_path = str(Path(tmp) / "layout.ini")
            def open_window():
                win = MainWindow(settings=QSettings(settings_path, QSettings.IniFormat))
                win.setAttribute(Qt.WA_DontShowOnScreen)
                win.show()
                win.set_project(project, quiet=True)
                win.goto("预处理", record.id)
                self.wait(win.pages["预处理"].record_wave)
                return win

            win = open_window()
            try:
                page = win.pages["预处理"]
                wave = page.record_wave
                before = Path(project.json_path).read_bytes()
                samples = wave.plot.samples.copy()
                with mne.io.read_raw_eeglab(source, preload=False, verbose=False) as raw:
                    editor = SegmentEditor(page, raw, record, [], 150, lambda rows: True, parse_bad_segments)
                    editor.setAttribute(Qt.WA_DontShowOnScreen)
                    editor.show()
                    try:
                        self.assertEqual(wave.gain.mode.currentData(), "auto")
                        wave.gain.mode.setCurrentIndex(wave.gain.mode.findData("50"))
                        self.assertEqual((wave.plot.amplitude, editor.wave.amplitude), (50., 50.))
                        scale = editor.scale
                        scale.mode.setCurrentIndex(scale.mode.findData("custom"))
                        self.assertTrue(scale.custom.isVisibleTo(editor))
                        scale.custom.selectAll()
                        QTest.keyClicks(scale.custom, "37.125")
                        QTest.keyClick(scale.custom, Qt.Key_Return)
                        self.assertTrue(editor.isVisible())
                        self.assertEqual((wave.plot.amplitude, editor.wave.amplitude), (37.125, 37.125))
                        self.assertEqual(wave.gain.mode.currentData(), "custom")
                        self.assertIn("37.125", wave.info.text())
                        for mode in ("full", "auto"):
                            wave.gain.mode.setCurrentIndex(wave.gain.mode.findData(mode))
                            for plot in (wave.plot, editor.wave):
                                self.assertEqual(plot.amplitude, max(1., plot.peak) if mode == "full" else plot.automatic)
                        wave.gain.mode.setCurrentIndex(wave.gain.mode.findData("custom"))
                        self.assertEqual(wave.gain.custom.value(), 37.125)
                        np.testing.assert_array_equal(wave.plot.samples, samples)
                        self.assertEqual(Path(project.json_path).read_bytes(), before)
                    finally:
                        editor.close()
            finally:
                win.close()
            reopened = open_window()
            try:
                wave = reopened.pages["预处理"].record_wave
                self.assertEqual(wave.gain.mode.currentData(), "custom")
                self.assertEqual(wave.plot.amplitude, 37.125)
                self.assertEqual(Path(project.json_path).read_bytes(), before)
            finally:
                reopened.close()
