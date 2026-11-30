import unittest

import mne
import numpy as np

from eegapp.compat import resource_path
from eegapp.core.brain_surface import brain_face_colors, brain_for_sensors, load_brain_surface


class BrainSurfaceTests(unittest.TestCase):
    def test_bundled_geometry_is_separate_from_eeg(self):
        vertices, faces = load_brain_surface()
        self.assertEqual(faces.shape, (14000, 3))
        self.assertEqual(vertices.shape, (7004, 3))
        self.assertFalse(vertices.flags.writeable)
        self.assertTrue(np.isfinite(vertices).all())
        self.assertGreaterEqual(faces.min(), 0)
        self.assertLess(faces.max(), len(vertices))
        # The midline must not contain fictitious cross-hemispheric triangles.
        self.assertFalse(np.intersect1d(faces[:7000], faces[7000:]).size)
        colors = brain_face_colors(vertices, faces)
        self.assertEqual(colors.shape, (len(faces), 3))
        self.assertTrue(((colors >= 0) & (colors <= 1)).all())

    def test_sample_cap_and_invalid_geometry(self):
        montage = mne.channels.read_custom_montage(resource_path("sample_data", "eeglab_chan32.locs"))
        names = [name for name in montage.ch_names if not name.startswith("EOG")]
        info = mne.create_info(names, 128, "eeg")
        info.set_montage(montage)
        xyz = np.array([ch["loc"][:3] for ch in info["chs"]]) * 1000
        original = xyz.copy()
        surface, _, note = brain_for_sensors(names, xyz)
        self.assertIn("30 个同名电极近似配准", note)
        self.assertLess(surface[:, 2].max(), xyz[names.index("Cz"), 2])
        self.assertGreater(surface[:, 2].max(), 70)
        np.testing.assert_array_equal(original, xyz)
        reference, _ = load_brain_surface()
        for invalid in (np.full_like(xyz, np.nan), xyz * 10, xyz * [-1, 1, 1]):
            displayed, _, reason = brain_for_sensors(names, invalid)
            self.assertIn("标准模板位姿", reason)
            np.testing.assert_array_equal(displayed, reference)
