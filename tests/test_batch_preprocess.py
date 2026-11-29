import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import batch_preprocess, project as pj
from eegapp.ui.batch_preprocess import BatchPreprocessPage
from eegapp.ui.common import TaskRunner


class BatchPreprocessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.p = pj.Project(self.temp.name)
        self.sample = Path(compat.resource_path("sample_data", "eeglab_data.set"))
        self.a, = pj.add_raw_files(self.p, [str(self.sample)], "S01", "前测")
        self.b, = pj.add_raw_files(self.p, [str(self.sample)], "S01", "后测")
        self.sc = self.p.subjects[0]
        self.no = pj.Recording("缺失记录", str(self.sample.with_name("missing.edf")))
        self.sc.recordings.append(self.no)
        self.a.bads = ["EEG 003"]
        self.a.bad_segments = [[2., 2.5, "manual"]]
        self.b.non_eeg = ["EEG 003"]
        self.p.pipeline.ica = self.p.pipeline.interpolate = False
        self.p.pipeline.notch = 0.
        self.p.pipeline.resample = 100
        self.sc.epochs_file = "epochs/old-epo.fif"
        self.b.record_epochs_file = "epochs/individual-epo.fif"
        self.p.save()

    def run_ids(self, *ids, stop_after_first=False):
        stop = Event()
        def progress(index, status, _):
            if stop_after_first and index == 0 and status == "完成":
                stop.set()
        path = batch_preprocess.run_batch(self.p, ids, progress, stop, lambda _: None)
        return json.loads(path.read_text(encoding="utf8"))

    def test_atomic_results_stop_retry_and_record_marks(self):
        import mne

        source_paths = [self.sample, self.sample.with_suffix(".fdt")]
        hashes = [hashlib.sha256(p.read_bytes()).digest() for p in source_paths]
        stopped = self.run_ids(self.a.id, self.b.id, stop_after_first=True)
        self.assertEqual([j["status"] for j in stopped["jobs"]], ["完成", "已跳过"])
        old = self.a.clean_file
        self.assertTrue(Path(self.p.path(old)).is_file())
        self.assertEqual(self.b.record_epochs_file, "epochs/individual-epo.fif")
        self.assertFalse(self.sc.epochs_file)
        with patch.object(pj.Project, "save", side_effect=OSError("模拟无法写入清单")):
            failed = self.run_ids(self.a.id)
        self.assertEqual(failed["jobs"][0]["status"], "失败")
        self.assertEqual(old, self.a.clean_file)
        self.assertEqual(pj.Project.load(self.temp.name).get_rec(self.a.id)[1].clean_file, old)
        self.assertEqual(len(list((Path(self.temp.name)/"clean"/"records").iterdir())), 1)
        batch = self.run_ids(self.a.id, self.no.id, self.b.id)
        self.assertEqual([j["status"] for j in batch["jobs"]], ["完成", "失败", "完成"])
        self.assertNotEqual(self.a.clean_file, old)
        self.assertTrue(Path(self.p.path(old)).is_file())
        saved = pj.Project.load(self.temp.name)
        for rec, expected_bad in ((self.a, True), (self.b, False)):
            _, stored = saved.get_rec(rec.id)
            self.assertEqual(stored.status, pj.REC_DONE)
            self.assertFalse(stored.record_epochs_file)
            with mne.io.read_raw_fif(saved.path(stored.clean_file), preload=False, verbose=False) as raw:
                self.assertEqual(raw.info["sfreq"], 100)
                self.assertEqual("EEG 003" in raw.ch_names, expected_bad)
                self.assertEqual("EEG 003" in raw.info["bads"], expected_bad)
                self.assertEqual("BAD_qc_manual" in raw.annotations.description, expected_bad)
        self.assertEqual([hashlib.sha256(p.read_bytes()).digest() for p in source_paths], hashes)

    def test_page_selection_stop_and_reopen(self):
        from types import SimpleNamespace

        ctx = SimpleNamespace(project=self.p, runner=TaskRunner(), finish_mark_editors=lambda ids: True,
                              pages={"预处理": SimpleNamespace(result_view=SimpleNamespace(reset=lambda:None))})
        page = BatchPreprocessPage(ctx)
        page.show()
        self.addCleanup(page.close)
        page.select_records([self.a.id, self.b.id])
        self.assertEqual(page.selected_ids(), [self.a.id, self.b.id])
        real = pj.preprocess_recording
        started, allow = Event(), Event()
        def hold(*args, **kwargs):
            started.set()
            allow.wait(timeout=15)
            return real(*args, **kwargs)
        with patch.object(pj, "preprocess_recording", side_effect=hold):
            page.run_button.click()
            self.assertTrue(started.wait(15))
            self.assertEqual(page.tabs.currentIndex(), 1)
            self.assertFalse(page.tabs.isTabEnabled(0))
            page.stop_button.click()
            allow.set()
            until = time.monotonic() + 80
            while ctx.runner.busy and time.monotonic() < until:
                self.app.processEvents()
                time.sleep(.01)
            self.app.processEvents()
        self.assertFalse(ctx.runner.busy)
        self.assertEqual([j["status"] for j in page.jobs], ["完成", "已跳过"])
        self.assertIn("已跳过", page.assistant_summary())
        ctx.project = pj.Project.load(self.temp.name)
        page.on_show()
        self.assertEqual(len(page.jobs), 2)
        page.result_table.selectRow(0)
        self.assertTrue(page.open_files.isEnabled() and page.open_record.isEnabled())
        page.check_all(None)
        self.assertNotIn(self.a.id, page.selected_ids())
        self.assertIn(self.b.id, page.selected_ids())
