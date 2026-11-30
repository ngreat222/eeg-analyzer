import unittest
from types import SimpleNamespace
from unittest.mock import patch

import mne
import numpy as np

from eegapp.core.analysis import GROUP
from eegapp.core.connectivity import functional_connectivity


class EpochProject:
    def __init__(self, **subjects):
        self.subjects = subjects

    def epochs(self, name):
        return self.subjects[name]

    def done_subjects(self):
        return [SimpleNamespace(name=name) for name in self.subjects]


def make_epochs(names, data, labels, types=None):
    data = np.asarray(data, dtype=float) * 1e-6
    info = mne.create_info(names, 100, types or "eeg")
    ids = {name: i + 1 for i, name in enumerate(dict.fromkeys(labels))}
    events = np.column_stack((np.arange(len(labels)) * 100, np.zeros(len(labels), int),
                              [ids[name] for name in labels]))
    return mne.EpochsArray(data, info, events=events, event_id=ids, verbose=False)


class ConnectivityTests(unittest.TestCase):
    def setUp(self):
        self.fig = self.enterContext(patch("eegapp.core.network_figure.network_figure"))
        self.x = np.array([-1., 1., -1., 1.])
        self.y = np.array([-1., -1., 1., 1.])  # Exactly orthogonal to x.

    def test_mean_absolute_r_equal_subject_weight_and_channel_alignment(self):
        x, y = self.x, self.y
        first = make_epochs(["F3", "F4", "BAD", "EOG"],
                            [[x, x, y, y], [x, -x, y, y], [x, -x, y, y], [x, y, y, y]],
                            ["text"] * 3 + ["image"], ["eeg", "eeg", "eeg", "eog"])
        second = make_epochs(["f4", "BAD", "F3"], [[y, x, x], [-x, y, x]], ["text", "image"])
        second.info["bads"] = ["BAD"]
        result = functional_connectivity(EpochProject(a=first, b=second), GROUP, ["text", "image"], log=lambda _: None)
        data = result.arrays
        np.testing.assert_array_equal(data["channel_names"], ["F3", "F4"])
        np.testing.assert_array_equal(data["used_epochs"], [[3, 1], [1, 1]])
        np.testing.assert_allclose(data["connectivity"][:, 0, 1], [.5, .5])
        np.testing.assert_allclose(data["node_strength"], .5)
        self.assertEqual(result.table[1][0][:3], ("text", "F3", "F4"))
        self.assertEqual(len(result.table[1]), 2)
        self.assertEqual(self.fig.call_count, 2)
        self.assertEqual(self.fig.call_args_list[0].kwargs["node_vmax"],
                         self.fig.call_args_list[1].kwargs["node_vmax"])
        self.assertTrue(np.isfinite(data["positions_head_m"]).all())
        self.assertTrue(all(array.dtype != object for array in data.values()))

    def test_missing_positions_and_incomplete_epochs(self):
        x, y = self.x, self.y
        ep = make_epochs(["custom A", "custom B"], [[x, y], [x, np.ones(4)], [x, y * np.nan]],
                         ["stim/picture"] * 3)
        result = functional_connectivity(EpochProject(a=ep), "a", ["stim/picture"], '"custom B", "custom A"',
                                         log=lambda _: None)
        data = result.arrays
        np.testing.assert_array_equal(data["channel_names"], ["custom B", "custom A"])
        np.testing.assert_array_equal(data["used_epochs"], [[1]])
        np.testing.assert_array_equal(data["total_epochs"], [[3]])
        self.assertTrue(np.isnan(data["positions_head_m"]).all())
        self.assertTrue(any("2/3" in note and "custom B" in note for note in result.notes))
        self.assertTrue(np.isfinite(data["connectivity"]).all())

    def test_reordered_channels_with_distinct_edges(self):
        x, y = self.x, self.y
        a = make_epochs(["F3", "Cz", "P3"], [[x, -x, y]], ["c"])
        b = make_epochs(["P3", "F3", "Cz"], [[y, x, -x]], ["c"])
        result = functional_connectivity(EpochProject(a=a, b=b), GROUP, ["c"], log=lambda _: None)
        np.testing.assert_allclose(result.arrays["connectivity"][0],
                                   [[0, 1, 0], [1, 0, 0], [0, 0, 0]], atol=1e-12)

    def test_numeric_picks_count_only_good_eeg_and_preserve_quoted_numeric_names(self):
        x, y = self.x, self.y
        ep = make_epochs(["MEG1", "bad", "F3", "1", "Cz"], [[y, y, x, -x, y]], ["c"],
                         ["mag", "eeg", "eeg", "eeg", "eeg"])
        ep.info["bads"] = ["bad"]
        res = functional_connectivity(EpochProject(a=ep), "a", ["c"], '1, "1"', log=lambda _: None)
        np.testing.assert_array_equal(res.arrays["channel_names"], ["F3", "1"])
        self.assertAlmostEqual(res.arrays["connectivity"][0, 0, 1], 1.)

    def test_no_valid_trials_or_channels_give_actionable_errors(self):
        ep = make_epochs(["F3", "F4", "EOG"], [[self.x, np.ones(4), self.y]], ["c"], ["eeg", "eeg", "eog"])
        project = EpochProject(a=ep)
        for channels, reason in [("", "F4"), ("F3", "两个"), ("F3 EOG", "EEG")]:
            with self.subTest(channels=channels), self.assertRaisesRegex(ValueError, reason):
                functional_connectivity(project, "a", ["c"], channels, log=lambda _: None)
        too_short = make_epochs(["F3", "F4"], [[[0, 1], [1, 0]]], ["c"])
        with self.assertRaisesRegex(ValueError, "采样点"):
            functional_connectivity(EpochProject(a=too_short), "a", ["c"], log=lambda _: None)
