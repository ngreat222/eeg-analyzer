import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import mne
import numpy as np

from eegapp.core import attachments, project as pj
from eegapp.ui import agent_team_bridge as bridge


class TeamCaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = pj.Project(self.root / "project")
        raw = mne.io.RawArray(np.zeros((1, 500)), mne.create_info(["Cz"], 100, "eeg"), verbose=False)
        raw.set_annotations(mne.Annotations([1, 2, 3], [0, 0, 0], ["A", "B", "A"]))
        source = self.root / "sample_raw.fif"
        raw.save(source, verbose=False)
        self.rec = pj.Recording("current", str(source))
        self.other = pj.Recording("other", str(source))
        self.project.subjects = [pj.Subject("subject", [self.rec, self.other])]
        self.project.save()
        self.selected = self.rec.id
        self.marks = {1}
        self.pre = SimpleNamespace(ica=SimpleNamespace(n_components_=3), raw_ica=raw, fit_token="fit",
                                   marked_components=lambda: set(self.marks))

        def check_fit(token):
            if self.pre.fit_token != token:
                raise ValueError("分解已失效")
            return self.project.get_rec(self.selected)

        self.pre.check_fit = check_fit
        host = SimpleNamespace(project=self.project, runner=SimpleNamespace(busy=False), pages={"预处理": self.pre})
        self.panel = SimpleNamespace(bound=self.project, host=host, refs=[], files={}, event_refs={})
        for owner, name, effect in ((bridge, "current_record", lambda _: self.selected),
                                    (bridge.project_bridge, "steps", lambda _: [])):
            mocked = patch.object(owner, name, side_effect=effect)
            mocked.start()
            self.addCleanup(mocked.stop)

    def capture(self, question, state=None):
        return bridge.capture(self.panel, state or {}, self.panel.refs, question)

    def test_review_uses_header_without_writing_and_rejects_changed_events(self):
        project_path = Path(self.project.json_path)
        initial = project_path.read_bytes()
        gate = self.capture("检查两种条件的事件计数")
        state, _ = gate.prepare({}, [])
        self.assertEqual(state["team_context"]["原始事件计数"], {"A": 2, "B": 1})
        self.assertFalse(state["team_context"]["review_ica"])
        event_path = Path(self.project.events_path(self.rec))
        self.assertFalse(event_path.exists())
        self.assertEqual(initial, project_path.read_bytes())
        event_path.parent.mkdir(parents=True, exist_ok=True)
        event_path.write_text("onset,duration,description\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "变化"):
            gate.validate(self.panel)

    def test_no_fit_needed_for_running_ica_but_required_for_review(self):
        self.pre.fit_token = None
        self.assertFalse(self.capture("只运行 ICA").summary["review_ica"])
        with self.assertRaisesRegex(ValueError, "拟合 ICA"):
            self.capture("只复核这条记录的 ICA")

    def test_followup_keeps_prior_answer_bound_to_record_and_fit(self):
        self.panel.entries = [
            dict(review_record="current", review_fit="fit", text="当前分解的判断"),
            dict(review_record="other", review_fit="other-fit", text="另一条记录的判断")]
        gate = self.capture("为什么建议排除 IC-001")
        self.assertEqual(gate.picks, (1,))
        self.assertEqual(gate.previous_review, "当前分解的判断")
        self.assertFalse(self.capture("核对事件计数").previous_review)
        self.pre.fit_token = "new-fit"
        self.assertFalse(self.capture("为什么建议排除 IC-001").previous_review)

    def test_foreign_reference_and_changed_fit_are_rejected(self):
        self.panel.refs = [("table", "记录摘要 · other")]
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.capture("复核这条记录的 ICA")
        self.panel.refs = []
        gate = self.capture("复核 IC-001")
        self.assertEqual(gate.picks, (1,))
        self.pre.fit_token = "new"
        with self.assertRaisesRegex(ValueError, "分解已失效"):
            gate.validate(self.panel)

    def test_existing_attachments_are_rebound_to_the_original_image_and_kept_read_only(self):
        path = self.root / "IC-001.png"
        path.write_bytes(b"example")
        info = attachments.inspect_file(path)
        info["ica"] = dict(record="current", fit="fit", component=1, excluded=False)
        self.panel.files = {path.name: info}
        self.panel.refs = [("attachment", path.name)]
        state = {"attachments": self.panel.files}
        ordinary = self.capture("只运行 ERP", state)
        self.assertFalse(ordinary.summary["review_ica"])
        _, ordinary_refs = ordinary.prepare(state, self.panel.refs)
        self.assertEqual(ordinary_refs, [])
        gate = self.capture("看一下", state)
        prepared, references = gate.prepare(state, self.panel.refs)
        self.assertTrue(prepared["attachments"][path.name]["ica"]["excluded"])
        self.assertFalse(info["ica"]["excluded"])
        self.assertEqual(references, self.panel.refs)
        self.marks.add(2)
        with self.assertRaisesRegex(ValueError, "标记|清单"):
            gate.validate(self.panel)
        gate.after_apply(self.panel)
        gate.validate(self.panel)
        self.selected = self.other.id
        with self.assertRaisesRegex(ValueError, "已切换"):
            gate.validate(self.panel)

    def test_auto_evidence_only_covers_requested_components_and_stops_before_model(self):
        gate = self.capture("帮我复核 IC-002 和 IC-000")
        self.assertEqual(gate.picks, (2, 0))
        with self.assertRaises(InterruptedError):
            gate.prepare({}, [], cancelled=lambda: True)
        self.assertIsNone(gate.folder)
        self.assertIsNone(gate.raw_ica)
        self.assertIsNone(gate.ica)

        def render(raw, ica, picks, folder, *, cancelled):
            self.assertIs(raw, self.pre.raw_ica)
            self.assertIs(ica, self.pre.ica)
            self.assertEqual(picks, [2, 0])
            paths = [folder / f"IC-{idx:03d}.png" for idx in picks]
            for path in paths:
                path.write_bytes(b"example")
            return paths

        gate = self.capture("帮我复核 IC-002 和 IC-000")
        with patch("eegapp.core.ica_visual.evidence", side_effect=render):
            state, refs = gate.prepare({}, [])
        self.assertIsNone(gate.raw_ica)
        self.assertIsNone(gate.ica)
        self.addCleanup(gate.folder.cleanup)
        items = [state["attachments"][name]["ica"] for _, name in refs]
        self.assertEqual([item["component"] for item in items], [2, 0])
        self.assertTrue(all(item["fit"] == "fit" and item["record"] == "current" for item in items))


if __name__ == "__main__":
    unittest.main()
