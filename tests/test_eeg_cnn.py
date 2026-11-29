import tempfile
import unittest
from pathlib import Path

import numpy as np

from eegapp import compat
from eegapp.core import cnn, project as pj
from eegapp.core.braindecode_worker import model_parameters
from eegapp.ui.report_page import export_new_report


class CNNTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compat.setup()

    def test_four_blocks_fit_short_windows_without_padding_trials(self):
        for points in (12, 32, 65, 128, 151, 250, 500):
            config = model_parameters("Deep4Net", points)
            length = points
            for key in ("filter_time_length", "filter_length_2", "filter_length_3", "filter_length_4"):
                length = (length - config[key] + 1 - config["pool_time_length"]) // config["pool_time_stride"] + 1
            self.assertGreaterEqual(length, 1)
        with self.assertRaisesRegex(ValueError, "九个"):
            model_parameters("Deep4Net", 8)

    def test_single_subject_prevents_shared_raw_samples(self):
        n = 40
        who = np.full(n, "one")
        origins = np.full(n, "file")
        starts = np.arange(n) * .45
        ends = starts + 1
        labels = np.arange(n) % 2
        train, test, ignored = cnn.split_trials(labels, who, origins, starts, ends - starts, 42)
        self.assertGreater(ignored, 0)
        self.assertEqual(n, len(train) + len(test) + ignored)
        for i in train:
            self.assertFalse(np.any((starts[test] <= ends[i]) & (ends[test] >= starts[i])))
        self.assertEqual(set(labels[train]), set(labels[test]))
        with self.assertRaisesRegex(ValueError, "重叠"):
            cnn.split_trials(labels, who, origins, starts * 0, np.ones(n), 42)

    def test_same_source_cannot_be_assigned_to_different_subjects(self):
        one = cnn.Input("被试一", "record1-epo.fif", raw_sources=("the-same.edf",))
        two = cnn.Input("被试二", "record2-epo.fif", raw_sources=("the-same.edf",))
        with self.assertRaisesRegex(ValueError, "同一原始文件"):
            cnn.train_cnn([one, two], epochs=1)

    def test_duplicate_imports_dont_leak_through_renamed_epochs(self):
        with tempfile.TemporaryDirectory() as tmp:
            demo = pj.make_demo_project(str(Path(tmp) / "data"), n_subs=1, n_per_cond=4, sfreq=80, log=lambda _: None)
            original = demo.path(demo.subjects[0].epochs_file)
            project = pj.Project(str(Path(tmp) / "duplicate"))
            pj.add_epochs_files(project, [original, original], log=lambda _:None)
            with self.assertRaisesRegex(ValueError, "重复导入"):
                cnn.train_cnn(cnn.sources(project), epochs=1)

    def test_group_training_and_export(self):
        from datetime import datetime
        with tempfile.TemporaryDirectory() as tmp:
            project = pj.make_demo_project(str(Path(tmp) / "demo"), n_subs=3, n_per_cond=10, sfreq=100, log=lambda _: None)
            inputs = cnn.sources(project)
            result = cnn.train_cnn(inputs, epochs=4, log=lambda _: None)
            p, arrays = result.params, result.arrays
            self.assertEqual(p["训练试次"] + p["测试试次"], 60)
            self.assertFalse(set(p["训练被试"]) & set(p["测试被试"]))
            self.assertEqual(arrays["confusion_matrix"].sum(), p["测试试次"])
            self.assertTrue(np.isfinite(arrays["loss"]).all())
            self.assertTrue(p["Braindecode"])
            self.assertGreater(p["可训练参数量"], 0)
            self.assertTrue(any(k.startswith("weight_") for k in arrays))
            self.assertEqual(p["官方模型类"], "EEGNet")
            path = Path(export_new_report(tmp, "网络", [(datetime.now(), result)]))
            self.assertIn("测试准确率", path.read_text(encoding="utf-8"))
            self.assertTrue(any((path.parent/"图").glob("*.png")))
            with np.load(next((path.parent/"数据").glob("*.npz"))) as saved:
                np.testing.assert_array_equal(saved["confusion_matrix"], arrays["confusion_matrix"])

    def test_single_bundled_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = pj.Project(tmp)
            sample = compat.resource_path("sample_data", "eeglab_data.set")
            rec, = pj.add_raw_files(project, [sample], subject="示例")
            project.pipeline.reject_uv = 0
            project.pipeline.tmin, project.pipeline.tmax = -.15, .35
            project.pipeline.baseline = False
            pj.epoch_record(project, rec, log=lambda _: None, source="raw")
            for architecture in ("ShallowFBCSPNet", "Deep4Net"):
                with self.subTest(architecture=architecture):
                    result = cnn.train_cnn(cnn.sources(project), epochs=2, architecture=architecture, log=lambda _: None)
                    self.assertEqual(result.params["官方模型类"], architecture)
                    self.assertEqual(result.params["评估方式"], "单被试试次留出")
                    self.assertEqual(len(result.arrays["classes"]), 2)
                    self.assertGreater(result.params["训练试次"], result.params["测试试次"])


if __name__ == "__main__":
    unittest.main()
