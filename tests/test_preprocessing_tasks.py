"""Independent preparation tasks, return navigation and derived-data invalidation."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import events as event_data, project as pj, workbench
from eegapp.ui import project_bridge
from eegapp.ui.main_window import MainWindow


class PreparationTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, window):
        deadline = time.monotonic() + 90
        while window.runner.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(window.runner.busy)

    def click(self, widget):
        self.assertTrue(widget.isVisible() and widget.isEnabled(), widget.accessibleName())
        QTest.mouseClick(widget, Qt.LeftButton)
        self.app.processEvents()

    def test_open_row_edit_change_row_and_collapse_in_place(self):
        with tempfile.TemporaryDirectory() as folder:
            project = pj.Project(str(Path(folder) / "row-review"))
            sample = compat.resource_path("sample_data", "eeglab_data.set")
            record, = pj.add_raw_files(project, [sample], subject="A")
            sibling, = pj.add_raw_files(project, [sample], subject="B")
            project.save()
            settings = QSettings(str(Path(folder) / "rows.ini"), QSettings.IniFormat)
            window = MainWindow(settings=settings)
            window.setAttribute(Qt.WA_DontShowOnScreen)
            window.resize(1280, 800)
            window.show()
            try:
                window.set_project(project, quiet=True)
                window.goto("预处理", record.id)
                page = window.pages["预处理"]
                self.app.processEvents()

                def check_inline(name, field, next_name):
                    self.assertEqual((page.content.currentIndex(), page.work_tabs.currentIndex()), (0, 0))
                    self.assertEqual(page.steps.expanded_name, name)
                    self.assertTrue(page.steps.isAncestorOf(field) and field.isVisibleTo(window))
                    header = page.steps.entries[name]
                    following = page.steps.entries[next_name]
                    self.assertLess(header.mapTo(page.steps, header.rect().bottomLeft()).y(),
                                    field.mapTo(page.steps, QPoint()).y())
                    self.assertLess(field.mapTo(page.steps, field.rect().bottomLeft()).y(),
                                    following.mapTo(page.steps, QPoint()).y())

                self.click(page.steps.entries["坏导"])
                check_inline("坏导", page.bads, "ICA")
                self.assertFalse(page.reref.isVisibleTo(window))
                self.assertTrue(page.focus_run.isVisibleTo(window))
                page.bads.setFocus()
                QTest.keyClicks(page.bads, "Fp1")
                self.click(page.steps.entries["坏段"].action)
                check_inline("坏段", page.segment_limit, "滤波")
                self.assertFalse(page.bads.isVisibleTo(window))
                self.assertFalse(page.focus_run.isVisibleTo(window))
                restored = pj.Project.load(project.folder)
                self.assertEqual(restored.get_rec(record.id)[1].bads, ["Fp1"])
                self.assertEqual(restored.get_rec(sibling.id)[1].bads, [])
                self.click(page.steps.entries["坏段"])
                self.assertFalse(page.segment_limit.isVisibleTo(window))

                self.click(page.steps.entries["滤波"])
                check_inline("滤波", page.lf, "坏导")
                self.assertTrue(page.hf.isVisibleTo(window))
                self.assertFalse(page.notch.isVisibleTo(window))
                edit = page.lf.lineEdit()
                edit.setFocus()
                QTest.keyClick(edit, Qt.Key_A, Qt.ControlModifier)
                QTest.keyClicks(edit, "1.2")
                QTest.keyClick(page.filter_choice, Qt.Key_Home)
                self.app.processEvents()
                check_inline("滤波", page.notch, "坏导")
                self.assertFalse(page.lf.isVisibleTo(window))
                self.assertAlmostEqual(pj.Project.load(project.folder).pipeline.l_freq, 1.2)
                QTest.keyClick(page.filter_choice, Qt.Key_Down)
                self.app.processEvents()
                self.assertAlmostEqual(page.lf.value(), 1.2)
                self.click(page.step_settings_btn)
                self.assertTrue(page.lf.isVisibleTo(window))
                self.assertTrue(page.single_card.isAncestorOf(page.lf))
                self.assertFalse(page.steps.expanded_name)
                self.assertFalse(page.focus_run.isVisibleTo(window))
                self.assertTrue(page.run_step_btn.isVisibleTo(window))
                self.click(page.step_settings_btn)
                self.assertFalse(page.lf.isVisibleTo(window))
                self.assertEqual((page.content.currentIndex(), page.work_tabs.currentIndex()), (0, 0))

                self.click(page.side_button)
                page.group_picker.setCurrentText("滤波")
                self.assertTrue(all(w.isVisibleTo(window) for w in (page.notch, page.lf, page.hf, page.rs)))
                self.click(page.side_button)
                self.click(page.steps.entries["坏导"])
                self.assertEqual(page.bads.text(), "Fp1")
                self.click(page.steps.entries["坏导"])
                self.assertFalse(page.bads.isVisibleTo(window))
                self.click(page.steps.entries["ICA"])
                check_inline("ICA", page.ica_m, "保存")
                self.click(page.steps.entries["通道"])
                check_inline("通道", page.montage, "坏段")
                self.assertFalse(page.ica_m.isVisibleTo(window))

                self.click(page.steps.entries["坏导"])
                page.bads.setFocus()
                page.bads.selectAll()
                QTest.keyClicks(page.bads, "Fz")
                page.recs.setCurrentIndex(page.recs.findData(sibling.id))
                self.app.processEvents()
                if page.steps.expanded_name != "坏导":
                    self.click(page.steps.entries["坏导"])
                self.assertEqual(page.bads.text(), "")
                page.bads.setFocus()
                QTest.keyClicks(page.bads, "Cz")
                self.click(window.area_buttons["analysis"])
                self.click(window.nav_btns["ERP"])
                self.assertIs(window.stack.currentWidget(), window.pages["ERP"])
                restored = pj.Project.load(project.folder)
                self.assertEqual(restored.get_rec(record.id)[1].bads, ["Fz"])
                self.assertEqual(restored.get_rec(sibling.id)[1].bads, ["Cz"])
            finally:
                window.close()

    def test_run_review_return_and_revise_independent_step(self):
        with tempfile.TemporaryDirectory() as folder:
            project = pj.Project(str(Path(folder) / "study"))
            sample = compat.resource_path("sample_data", "eeglab_data.set")
            record, = pj.add_raw_files(project, [sample], subject="实验被试")
            project.pipeline.resample = 100
            project.pipeline.reject_uv = 0
            project.save()
            window = MainWindow(settings=QSettings(str(Path(folder) / "tasks.ini"), QSettings.IniFormat))
            window.setAttribute(Qt.WA_DontShowOnScreen)
            window.show()
            try:
                window.set_project(project, quiet=True)
                window.goto("预处理", record.id)
                page = window.pages["预处理"]
                page.step_picker.setCurrentText("重采样")
                self.click(page.step_settings_btn)
                self.assertEqual((page.content.currentIndex(), page.work_tabs.currentIndex()), (0, 0))
                self.assertTrue(page.rs.isVisibleTo(window))
                self.assertTrue(page.single_card.isAncestorOf(page.rs))
                self.assertFalse(page.notch.isVisibleTo(window))
                window.goto("事件", record.id)
                window.goto("预处理", record.id)
                self.assertEqual(page._focused_step, "重采样")
                self.assertEqual((page.content.currentIndex(), page.work_tabs.currentIndex()), (0, 0))
                self.assertTrue(page.rs.isVisibleTo(window))
                self.click(page.run_step_btn)
                self.wait_for(window)
                self.assertEqual([x["step"] for x in record.step_history], ["重采样"])
                self.assertEqual(page.work_tabs.currentWidget(), page.result_view)
                self.assertTrue(page.adjust_step.isVisibleTo(window))
                page.adjust_step.click()
                self.assertEqual(page._focused_step, "重采样")
                self.assertEqual((page.content.currentIndex(), page.work_tabs.currentIndex()), (0, 0))
                self.assertTrue(page.rs.isVisibleTo(window))
                self.click(page.step_settings_btn)
                self.assertFalse(page.rs.isVisibleTo(window))
                page.work_tabs.setCurrentWidget(page.result_view)
                page.to_events.click()
                events = window.pages["事件"]
                self.assertEqual(events.recs.currentData(), record.id)
                events.epoch_button.click()
                self.wait_for(window)
                saved = record.record_epochs_file
                self.assertTrue(saved and Path(project.path(saved)).is_file())
                self.assertTrue(events.analysis_button.isVisibleTo(window))
                window.goto("预处理", record.id)
                self.assertEqual(page.work_tabs.currentWidget(), page.result_view)

                # Neither the manual control nor the actual assistant preview may
                # invalidate a result from a chain that never ran a notch filter.
                page.notch.setValue(40)
                proposal = workbench.run_tool(project_bridge.session_state(window), [("step", "陷波")],
                    "edit_step", {"target": "陷波", "params": {"频率Hz": 48}})[1]
                project_bridge.apply_selected(window, [proposal], {})
                disk = pj.Project.load(project.folder)
                owner, restored = disk.get_rec(record.id)
                self.assertEqual(disk.pipeline.notch, 48)
                self.assertEqual(restored.status, pj.REC_PARTIAL)
                self.assertEqual((saved, saved), (owner.epochs_file, restored.record_epochs_file))
                page.rs.setValue(90)
                disk = pj.Project.load(project.folder)
                owner, restored = disk.get_rec(record.id)
                self.assertEqual(restored.status, pj.REC_RAW)
                self.assertFalse(owner.epochs_file or restored.record_epochs_file)
                window.goto("事件", record.id)
                self.assertFalse(events.epoch_button.isEnabled())
                self.assertIn("处理设置已改动", events.empty.text())
                events.epoch_input.setCurrentIndex(events.epoch_input.findData("raw"))
                self.assertTrue(events.epoch_button.isEnabled())
                project.save_events(record, event_data.make([], []))
                events.on_show()
                self.assertFalse(events.epoch_button.isEnabled())
                self.assertTrue(events.empty_choices.isVisibleTo(window))
                events._open_group("分段")
                events.mode.setCurrentText(pj.EPOCH_FIXED)
                self.assertTrue(events.epoch_button.isEnabled())
            finally:
                window.close()

    def test_full_or_unproven_input_is_invalidated(self):
        rec = pj.Recording("r", "r.edf", status=pj.REC_DONE, clean_file="clean.fif")
        self.assertTrue(pj.preprocessing_change_affects(rec, {"notch"}))
        rec.status = pj.REC_PARTIAL
        rec.step_history = [{"step":"重采样", "input":"full-pipeline.fif", "output":"clean.fif"}]
        self.assertTrue(pj.preprocessing_change_affects(rec, {"notch"}))
        rec.step_history[0]["input"] = ""
        self.assertFalse(pj.preprocessing_change_affects(rec, {"order", "notch"}))
        self.assertTrue(pj.preprocessing_change_affects(rec, {"bad_segments"}))
