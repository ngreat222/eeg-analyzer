import tempfile
import unittest
from unittest.mock import patch

from eegapp.core import project as pj
from eegapp.core.workbench import export_after_parameter_review
from eegapp.ui.base import label_values


class AnalysisNavigationTests(unittest.TestCase):
    def test_condition_menus_read_headers_until_computation(self):
        with tempfile.TemporaryDirectory() as folder:
            demo = pj.make_demo_project(folder, n_subs=1, n_per_cond=8, sfreq=100)
            project = pj.Project.load(demo.folder)
            name = project.subjects[0].name
            with patch.object(pj, "read_epochs", wraps=pj.read_epochs) as reads:
                counts = project.condition_counts(name)
                self.assertTrue(counts[name])
                self.assertEqual(set(project.conditions()), set(label_values(project, "条件", name)))
                self.assertIn("条件", project.label_columns(name))
                self.assertTrue(project.summary()["n_ch"])
                self.assertEqual([c.kwargs for c in reads.call_args_list], [{"preload": False}])
                ep = project.epochs(name)
                self.assertTrue(ep.preload)
                self.assertEqual(counts[name], pj.retained_condition_counts(ep))

    def test_export_requires_all_explicit_parameter_decisions(self):
        goal = ("请把当前记录从预处理做到 ERP 并导出报告。陷波频率改为 60 Hz，高通改为 1 Hz。"
                "先给我看参数预览。等我决定后按我选择的参数继续，直到生成文件。")
        reviewed = {("陷波", "频率Hz"), ("高低通", "高通Hz")}
        self.assertFalse(export_after_parameter_review(goal, {("陷波", "频率Hz")}))
        self.assertTrue(export_after_parameter_review(goal, reviewed))
        for pause in ("导出前请让我看图。", "先看分析结果，再决定。", "如果效果好再导出。", "先别导出。"):
            self.assertFalse(export_after_parameter_review(goal + pause, reviewed))
