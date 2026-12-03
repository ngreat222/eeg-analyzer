"""Preprocessing checkpoints from the desktop's real EEGLAB example."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import mne
import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import preprocessing_history as checkpoints
from eegapp.core import project as pj
from eegapp.ui.main_window import MainWindow


class CheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = pj.Project(self.root / "sample")
        sample = compat.resource_path("sample_data", "eeglab_data.set")
        self.rec, = pj.add_raw_files(self.project, [sample], subject="当前被试")
        self.other, = pj.add_raw_files(self.project, [sample], subject="另一被试")
        self.owner, _ = self.project.get_rec(self.rec.id)
        self.pipe = self.project.pipeline
        self.pipe.ica, self.pipe.resample, self.pipe.reref = False, 100, "平均参考"
        self.project.save()

    def full(self):
        with pj.preprocess_recording(self.project, self.owner, self.rec, log=lambda *_: None):
            pass

    def test_failure_resume_and_rollback_without_replaying_saved_samples(self):
        original_filter = pj.filter_raw
        calls = []
        def fail_resample(raw, pipe, **kw):
            step = kw["only_step"]
            calls.append(step)
            if step == "重采样":
                raise ValueError("模拟失败")
            return original_filter(raw, pipe, **kw)
        with patch.object(pj, "filter_raw", side_effect=fail_resample), self.assertRaisesRegex(ValueError, "已保留"):
            self.full()
        self.assertEqual(calls, ["陷波", "高低通", "重采样"])
        self.assertEqual([s["step"] for s in self.rec.step_history], ["通道", "陷波", "高低通"])
        self.assertEqual(self.rec.status, pj.REC_PARTIAL)
        prefix = self.rec.clean_file
        prefix_hash = Path(self.project.path(prefix)).read_bytes()
        calls.clear()
        def track_filter(raw, pipe, **kw):
            calls.append(kw["only_step"])
            return original_filter(raw, pipe, **kw)
        with patch.object(pj, "filter_raw", side_effect=track_filter):
            self.full()
        self.assertEqual(calls, ["重采样", "重参考"])
        end = self.rec.clean_file
        self.assertEqual(self.rec.step_history[-1]["after"]["sfreq"], 100)
        self.assertEqual(len(checkpoints.versions(self.rec)), 5)
        expected_raw, _ = pj.open_raw(self.owner, self.rec, self.pipe, log=lambda *_: None)
        with expected_raw, mne.io.read_raw_fif(self.project.path(end), preload=False, verbose=False) as final:
            pj.filter_raw(expected_raw, self.pipe, log=lambda *_: None)
            np.testing.assert_allclose(expected_raw.get_data(), final.get_data(), atol=1e-12)
        checkpoints.restore(self.project, self.owner, self.rec, prefix)
        self.assertEqual(self.rec.clean_file, prefix)
        self.assertEqual(self.rec.status, pj.REC_PARTIAL)
        self.assertEqual(prefix_hash, Path(self.project.path(prefix)).read_bytes())
        self.project = pj.Project.load(self.project.folder)
        self.owner, self.rec = self.project.get_rec(self.rec.id)
        self.assertIn(end, checkpoints.versions(self.rec))
        checkpoints.restore(self.project, self.owner, self.rec, end)
        self.assertEqual(self.rec.status, pj.REC_DONE)
        self.assertFalse(self.project.get_rec(self.other.id)[1].clean_file)
        checkpoints.restore(self.project, self.owner, self.rec, "")
        self.assertFalse(self.rec.clean_file)
        self.assertEqual(len(checkpoints.versions(self.rec)), 5)

    def test_oserror_saving_split_ica_checkpoint_retains_prefix_and_resumes(self):
        self.pipe.notch, self.pipe.ica = 0, True
        original_save = mne.io.BaseRaw.save
        incomplete = []
        def interrupt_ica_save(raw, fname, **kwargs):
            path = Path(fname)
            if path.name == "05-raw.fif":
                incomplete.extend([path, path.with_name("incomplete-split-02_raw.fif")])
                for part in incomplete:
                    part.write_bytes(b"partial FIF")
                raise OSError("模拟 FIF 写入中断")
            return original_save(raw, fname, **kwargs)
        ica_result = {"mode": "auto", "exclude": [1]}
        with patch.object(mne.io.BaseRaw, "save", interrupt_ica_save), \
             patch.object(pj, "_remove_ica", return_value=ica_result), \
             self.assertRaisesRegex(ValueError, "已保留"):
            self.full()
        self.assertEqual(len(incomplete), 2)
        self.assertFalse(any(part.exists() for part in incomplete))
        self.assertEqual(self.rec.status, pj.REC_PARTIAL)
        self.assertEqual(self.rec.processed_ica, {})
        self.assertEqual(self.rec.ica_exclude, [])
        self.assertEqual(self.rec.step_history[-1]["step"], "重参考")
        prefix = [entry["output"] for entry in self.rec.step_history]
        self.assertTrue(all(Path(self.project.path(path)).is_file() for path in prefix))
        self.project = pj.Project.load(self.project.folder)
        self.owner, self.rec = self.project.get_rec(self.rec.id)
        with patch.object(pj, "filter_raw", side_effect=AssertionError("重复执行已完成的步骤")), \
             patch.object(pj, "_remove_ica", return_value=ica_result):
            self.full()
        self.assertEqual(prefix, [entry["output"] for entry in self.rec.step_history[:-1]])
        self.assertEqual(self.rec.step_history[-1]["step"], "ICA")
        self.assertEqual(self.rec.processed_ica, ica_result)

    def test_disabled_filters_and_unchanged_rate_write_no_checkpoint(self):
        self.pipe.l_freq = self.pipe.h_freq = self.pipe.notch = 0
        self.pipe.resample, self.pipe.interpolate, self.pipe.reref = 128, False, "不改变"
        raw, _ = pj.open_raw(self.owner, self.rec, self.pipe, log=lambda *_: None)
        with raw:
            original = raw.get_data()
            with patch.object(pj, "filter_raw", side_effect=AssertionError("无操作不应执行滤波")):
                self.full()
            with mne.io.read_raw_fif(self.project.path(self.rec.clean_file), verbose=False) as saved:
                np.testing.assert_allclose(saved.get_data(), original, atol=1e-12)
            raw._data += 5e-6
            with_offset = raw.get_data()
            pj.filter_raw(raw, self.pipe, only_step="高低通", log=lambda *_: None)
            np.testing.assert_array_equal(raw.get_data(), with_offset)
        self.assertEqual([entry["step"] for entry in self.rec.step_history], ["通道"])
        self.assertEqual(len(list((Path(self.project.folder) / "clean").rglob("*.fif"))), 1)
        skipped = " ".join(self.rec.step_history[-1]["skipped"])
        self.assertIn("未设置高通或低通", skipped)
        self.assertIn("已经是 128 Hz", skipped)

    def test_changed_previously_skipped_step_cannot_reuse_its_successors(self):
        self.pipe.notch = 0
        self.full()
        band = next(s for s in self.rec.step_history if s["step"] == "高低通")
        checkpoint = self.rec.step_history[0]["output"]
        checkpoints.restore(self.project, self.owner, self.rec, band["output"])
        self.pipe.notch = 50
        self.project.save()
        self.full()
        self.assertEqual(self.rec.step_history[0]["output"], checkpoint)
        self.assertEqual([s["step"] for s in self.rec.step_history], ["通道", "陷波", "高低通", "重采样", "重参考"])
        self.assertNotEqual(self.rec.step_history[2]["output"], band["output"])

    def test_legacy_full_result_remains_selectable_after_return_to_raw(self):
        with pj.preprocess_step(self.project, self.owner, self.rec, "重采样"):
            pass
        previous = self.rec.clean_file
        self.rec.step_history = []
        self.rec.status = pj.REC_DONE
        self.project.save()
        checkpoints.restore(self.project, self.owner, self.rec, "")
        self.assertEqual(checkpoints.versions(self.rec)[previous]["step"], "已有连续结果")
        checkpoints.restore(self.project, self.owner, self.rec, previous)
        self.assertEqual(self.rec.clean_file, previous)
        self.assertEqual(self.rec.status, pj.REC_DONE)

    def test_single_ica_reuses_exact_reviewed_fit_after_a_checkpoint(self):
        self.pipe.ica_n, self.pipe.ica_auto_eog = "3", False
        self.owner.locs = compat.resource_path("sample_data", "eeglab_chan32.locs")
        self.owner.rename_from_locs = True
        self.project.save()
        with pj.preprocess_step(self.project, self.owner, self.rec, "重采样", log=lambda *_: None):
            pass
        before = self.rec.clean_file
        window = MainWindow(settings=QSettings(str(self.root / "fit.ini"), QSettings.IniFormat))
        window.setAttribute(Qt.WA_DontShowOnScreen)
        def finish():
            end = time.monotonic() + 90
            while window.runner.busy and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(.01)
            self.assertFalse(window.runner.busy)
        try:
            window.show()
            window.set_project(self.project, quiet=True)
            window.goto("预处理", self.rec.id)
            page = window.pages["预处理"]
            page.step_picker.setCurrentText("ICA")
            page.fit_ica(step_source="auto")
            finish()
            self.assertEqual(page.ica.n_components_, 3)
            page.set_component_marks(page.fit_token, {0})
            with patch.object(pj, "fit_ica", side_effect=AssertionError("已复核的相同输入不应重新拟合")):
                page.run_step_btn.click()
                finish()
            self.assertEqual(self.rec.step_history[-1]["input"], before)
            self.assertEqual(self.rec.processed_ica["exclude"], [0])
        finally:
            window.close()

    def test_window_preview_does_not_filter_single_step_opens_result_and_undo_survives_reopen(self):
        window = MainWindow(settings=QSettings(str(self.root / "window.ini"), QSettings.IniFormat))
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        def finish():
            for _ in range(9000):
                self.app.processEvents()
                if not window.runner.busy:
                    return
                time.sleep(.01)
            self.fail("工作窗口任务超时")
        try:
            window.set_project(self.project, quiet=True)
            window.goto("预处理", self.rec.id)
            page = window.pages["预处理"]
            with patch.object(pj, "filter_raw", side_effect=AssertionError("只读预览不应滤波")):
                page.preview()
                finish()
            self.assertFalse(self.rec.clean_file)
            with patch.object(pj, "preprocess_recording", side_effect=AssertionError("单步不应跑整条流程")):
                page.step_picker.setCurrentText("重采样")
                page.run_step_btn.click()
                finish()
            self.assertEqual(page.work_tabs.currentWidget(), page.result_view)
            self.assertEqual(page.history_picker.count(), 2)
            self.assertEqual(page.restore_step.text(), "撤回这一步")
            output = self.rec.clean_file
            page.restore_step.click()
            finish()
            self.assertFalse(self.rec.clean_file)
            reopened = pj.Project.load(self.project.folder)
            self.assertIn(output, checkpoints.versions(reopened.get_rec(self.rec.id)[1]))
            page.history_picker.setCurrentIndex(page.history_picker.findData(output))
            page.history_picker.activated.emit(page.history_picker.currentIndex())
            finish()
            self.assertEqual(page.restore_step.text(), "回到此步")
            page.restore_step.click()
            finish()
            self.assertEqual(self.rec.clean_file, output)
        finally:
            window.close()
