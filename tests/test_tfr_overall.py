import os
import tempfile
import time
import unittest
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import patch

import mne
import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import analysis, project as pj
from eegapp.core.batch_analysis import BatchInput, BatchSettings, analyze_input
from eegapp.ui.main_window import MainWindow
from eegapp.ui.report_page import export_new_report
from eegapp.ui.record_workflow import RecordWorkflow


class OverallTFRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, win):
        until = time.monotonic() + 90
        while win.runner.busy and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.01)
        self.assertFalse(win.runner.busy)

    def test_all_epochs_use_each_trial_once_and_keep_pair_comparison(self):
        with tempfile.TemporaryDirectory() as folder:
            project = pj.Project(folder)
            source = compat.resource_path("sample_data", "eeglab_data.set")
            raw = mne.io.read_raw_eeglab(source, preload=True, verbose=False)
            ep = mne.Epochs(raw, np.array([[512,0,1], [1024,0,1], [1536,0,2]]),
                            event_id={"stim/a":1, "stim/b":2}, tmin=0, tmax=1,
                            baseline=None, preload=True, verbose=False)
            file = Path(folder)/"demo-epo.fif"
            ep.save(file, verbose=False)
            pj.add_epochs_files(project, [str(file)], log=lambda _: None)
            subject = project.done_subjects()[0]
            kwargs = dict(scope=subject.name, channels="", fmin=6, fmax=12, fstep=2, cycles_div=3,
                          baseline=(-.2, -.05), win=(0,1), metric_band=(8,12), metric_win=(.2,.5),
                          do_stats=False, normalization="自动", log=lambda _: None)
            pooled = analysis.tfr(project, conditions=[], **kwargs)
            self.assertEqual(pooled.params["计量"], "绝对功率")
            key = "tfr_全部保留分段"
            self.assertEqual(pooled.arrays[key].shape[0], 3)
            named = analysis.tfr(project, conditions=["stim/a", "stim/b"], **kwargs)
            pair = np.concatenate([named.arrays["tfr_stim/a"], named.arrays["tfr_stim/b"]])
            np.testing.assert_allclose(pooled.arrays[key], pair)
            self.assertIn("差异时频图", dict(named.figures))
            settings = BatchSettings(pool_tfr=True, frequencies=(6,12))
            result, = analyze_input(BatchInput(subject.name, "", str(file), "分段"), "时频", settings, lambda _: None)
            self.assertEqual(result.arrays[key].shape[0], 3)

    def test_continuous_without_events_offers_real_clock_and_skips_bad_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = pj.Project(str(root/"project"))
            raw = mne.io.read_raw_eeglab(compat.resource_path("sample_data", "eeglab_data.set"), preload=True, verbose=False)
            raw.crop(0, 12)
            raw.set_annotations(mne.Annotations([], [], []))
            path = root / "continuous_raw.fif"
            raw.save(path, verbose=False)
            rec, = pj.add_raw_files(project, [str(path)], subject="甲")
            rec.bad_segments = [[4., 6., "manual"]]
            project.save()
            win = MainWindow(settings=QSettings(str(root/"window.ini"), QSettings.IniFormat))
            try:
                win.setAttribute(Qt.WA_DontShowOnScreen)
                win.show()
                win.set_project(project, quiet=True)
                win.goto("时频")
                page = win.pages["时频"]
                page.source_mode.setCurrentText("整条连续记录")
                self.assertTrue(page.run_btn.isEnabled())
                self.assertEqual(page.navigation_scope(), ("甲", rec.id))
                with patch("eegapp.ui.common.show_error") as error:
                    page.run_btn.click()
                    self.wait(win)
                self.assertEqual(len(win.reports), 1, str(error.call_args))
                res = win.reports[-1][1]
                self.assertEqual(res.params["记录"], rec.id)
                self.assertEqual(res.params["输入"], "原始记录")
                arrays = res.arrays
                missing = (arrays["times"] >= 4.25) & (arrays["times"] < 5.75)
                self.assertTrue(missing.any())
                self.assertTrue(np.isnan(arrays["power_db_uv2_per_hz"][:,missing]).all())
                self.assertTrue((arrays["valid_windows"][missing] == 0).all())
                self.assertTrue(np.isfinite(arrays["power_db_uv2_per_hz"][:,0]).all())
                self.assertGreater(arrays["times"][-1], 11)
                report = Path(export_new_report(root, "测试", win.reports))
                self.assertIn("功率谱密度", report.read_text(encoding="utf-8"))
                self.assertFalse(rec.clean_file or rec.record_epochs_file)
                win.goto("预处理", rec.id)
                panel = SimpleNamespace(host=win, bound=project, refs=[], say=lambda *args: None)
                workflow = RecordWorkflow(panel, rec.id, "只做当前整条连续记录的时频分析")
                reply = Queue()
                workflow.run_single({"step":"时频"}, reply)
                self.wait(win)
                self.assertEqual(reply.get(timeout=2)["范围"], rec.id)
                self.assertFalse(rec.record_epochs_file)
            finally:
                win.close()
                self.app.processEvents()
