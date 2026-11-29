import csv
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import mne
import numpy as np
from PySide6.QtWidgets import QApplication

from eegapp import compat
from eegapp.core import project as pj
from eegapp.core.batch_analysis import BatchSettings, batch_inputs, input_options
from eegapp.ui.batch_analysis import BatchAnalysisPage, batch_root
from eegapp.ui.common import TaskRunner


class BatchAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        compat.setup()
        cls.app = QApplication.instance() or QApplication([])

    def test_two_methods_real_bundled_eeg_missing_input_and_reopen(self):
        """One real event block on either side of a missing file must yield four independent reports."""
        with tempfile.TemporaryDirectory() as folder:
            project = pj.Project(folder)
            source = Path(__file__).resolve().parents[1] / "sample_data" / "eeglab_data.set"
            raw = mne.io.read_raw_eeglab(source, preload=True, verbose=False)
            events, ids = mne.events_from_annotations(raw, verbose=False)
            # Use events from disjoint portions of the shipped example recording.
            for pos, name in enumerate(("前半段", "后半段")):
                part = np.array_split(events, 2)[pos]
                chosen = np.concatenate([part[part[:, 2] == code][1:4] for code in ids.values()])
                epochs = mne.Epochs(raw, chosen[np.argsort(chosen[:, 0])], event_id=ids, tmin=-0.25,
                                    tmax=0.75, baseline=None, preload=True, verbose=False)
                subject = pj.Subject(name)
                project.subjects.append(subject)
                project.store_epochs(subject, epochs)
            project.subjects.insert(1, pj.Subject("已移动", epochs_file="missing-epo.fif"))
            project.save()
            original = Path(project.json_path).read_bytes()
            runner = TaskRunner()
            host = SimpleNamespace(project=project, runner=runner, pages={"报告": Mock()})
            page = BatchAnalysisPage(host)
            page.show()
            self.addCleanup(page.close)
            counts, names, failures = input_options(batch_inputs(project))
            self.assertEqual(set(counts.values()), {2})
            self.assertTrue(names)
            self.assertEqual(len(failures), 1)
            self.assertEqual(len(page.selected()), 3)
            page.tfr_box.click()
            with patch("eegapp.ui.common.show_error") as error:
                page.run_button.click()
                self.wait_for_run(runner)
                error.assert_not_called()
            folder1 = page.history_folder
            state = json.loads((folder1 / "批次.json").read_text(encoding="utf-8"))
            self.assertEqual([row["status"] for row in state["jobs"]], ["完成", "完成", "失败", "失败", "完成", "完成"])
            self.assertTrue(state["finished"])
            reports = [folder1 / row["report"] for row in state["jobs"] if row["report"]]
            self.assertEqual(len(set(reports)), 4)
            for report in reports:
                self.assertIn("分", report.read_text(encoding="utf-8"))
                self.assertTrue(any((report.parent / "图").glob("*.png")))
                self.assertTrue(any((report.parent / "数据").glob("*.npz")))
            with (folder1 / "指标汇总.csv").open(encoding="utf-8-sig", newline="") as rows:
                metrics = list(csv.DictReader(rows))
            self.assertEqual({row["被试"] for row in metrics}, {"前半段", "后半段"})
            self.assertEqual({row["分析"] for row in metrics}, {"ERP", "时频"})
            opts = [np.load(next((report.parent/"数据").glob("*.npz"))) for report in (reports[0], reports[2])]
            try:
                cond = next(key for key in opts[0] if key.startswith("erp_"))
                self.assertFalse(np.array_equal(opts[0][cond], opts[1][cond]))
            finally:
                for data in opts:
                    data.close()

            page.tabs.setCurrentIndex(0)
            page.check_all(False)
            self.assertFalse(page.run_button.isEnabled())
            from PySide6.QtCore import Qt
            page.input_table.item(0, 0).setCheckState(Qt.Checked)
            page.tfr_box.click()
            page.settings = BatchSettings(channels=names[0], conditions=(next(iter(counts)),))
            page.run_button.click()
            self.wait_for_run(runner)
            self.assertEqual(page.history.count(), 2)
            self.assertNotEqual(page.history_folder, folder1)
            retried = json.loads((page.history_folder / "批次.json").read_text(encoding="utf-8"))["jobs"]
            self.assertEqual([r["status"] for r in retried], ["完成"], retried)
            self.assertTrue(all(report.is_file() for report in reports))
            other = BatchAnalysisPage(host)
            self.addCleanup(other.close)
            self.assertEqual(other.history.count(), 2)
            other.history.setCurrentIndex(other.history.findData(str(folder1)))
            self.assertEqual(other.output_table.rowCount(), 6)
            with patch("eegapp.ui.batch_analysis.QDesktopServices.openUrl", return_value=True) as opened:
                other.open_index.click()
                self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), folder1 / "index.html")
                other.open_result.click()
                self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), reports[0])
            self.assertEqual(Path(project.json_path).read_bytes(), original)
            self.assertEqual(len(list(batch_root(project).glob("批次_*"))), 2)

            page.tabs.setCurrentIndex(0)
            page.check_all(True)
            during = []
            def stop_after_start(index, status, detail):
                if index == 0 and status == "运行中":
                    during.append((page.tabs.isTabEnabled(0), page.history.isEnabled(), page.stop_button.isEnabled()))
                    page.stop_button.click()
            page.advanced.connect(stop_after_start, Qt.QueuedConnection)
            page.run_button.click()
            self.wait_for_run(runner)
            self.assertEqual(during, [(False, False, True)])
            stopped = json.loads((page.history_folder / "批次.json").read_text(encoding="utf-8"))
            self.assertTrue(stopped["stopped"])
            self.assertTrue(stopped["finished"])
            self.assertEqual([row["status"] for row in stopped["jobs"]], ["完成", "已跳过", "已跳过"], stopped["jobs"])
            self.assertTrue((page.history_folder / stopped["jobs"][0]["report"]).is_file())
            self.assertIn("已停止，跳过 2 项", page.status_text.text())
            self.assertTrue(page.tabs.isTabEnabled(0))

    def wait_for_run(self, runner):
        until = time.monotonic() + 120
        while runner.busy and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.012)
        self.app.processEvents()
        self.assertFalse(runner.busy)

    def test_individual_and_merged_inputs_are_distinct(self):
        p = pj.Project(".")
        p.subjects = [pj.Subject("同一被试", recordings=[
            pj.Recording("文本", "text.raw", record_epochs_file="text-epo.fif"),
            pj.Recording("图像", "image.raw", record_epochs_file="image-epo.fif")], epochs_file="merged-epo.fif"),
            pj.Subject("二号", recordings=[pj.Recording("独立", "a.raw")], epochs_file="a-epo.fif")]
        inputs = batch_inputs(p)
        self.assertEqual([(i.record, i.preferred) for i in inputs],
                         [("", False), ("文本", True), ("图像", True), ("独立", True)])
