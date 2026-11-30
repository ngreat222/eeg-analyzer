import io
import unittest

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from mpl_toolkits.mplot3d import proj3d

from eegapp.ui.brain_scene import BrainScene


class BrainSceneTests(unittest.TestCase):
    def setUp(self):
        self.figure = Figure(figsize=(4, 4), dpi=100, facecolor="white")
        self.canvas = FigureCanvasAgg(self.figure)
        self.axes = ax = self.figure.add_axes([0, 0, 1, 1], projection="3d", proj_type="ortho")
        ax.set_axis_off()
        ax.set_box_aspect((1, 1, 1))
        ax.set(xlim=(-1, 1), ylim=(-1, 1), zlim=(-1, 1))
        ax.view_init(elev=90, azim=-90)
        plane = np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]])
        self.scene = BrainScene(ax, plane, [[0, 1, 2], [0, 2, 3]], [[.6, .6, .6], [.6, .6, .6]])
        self.lines = np.array([[[-.75, .4, .5], [.75, .4, .5]],
                               [[-.75, -.4, -.5], [.75, -.4, -.5]],
                               [[-.75, 0, -.6], [.75, 0, .6]]])
        self.nodes = np.array([[.2, .75, .5], [.2, -.75, -.5]])
        self.scene.set_network(self.lines, ["#ff0000", "#00ff00", "#0000ff"], [5, 5, 5],
                               self.nodes, ["#ff0000", "#00ff00"])

    def pixel(self, xyz):
        x, y, _ = proj3d.proj_transform(*xyz, self.axes.get_proj())
        px, py = self.axes.transData.transform((x, y))
        return np.asarray(self.canvas.buffer_rgba())[round(self.figure.bbox.height - py), round(px), :3]

    def test_opaque_surface_clips_crossing_edges_and_swaps_sides_when_rotated(self):
        self.scene.set_transparency(0)
        self.canvas.draw()
        front, back = self.lines[:2].mean(axis=1)
        np.testing.assert_allclose(self.pixel(front), [255, 0, 0], atol=2)
        np.testing.assert_allclose(self.pixel(back), [153, 153, 153], atol=2)
        np.testing.assert_allclose(self.pixel([-.45, 0, -.36]), [153, 153, 153], atol=2)
        np.testing.assert_allclose(self.pixel([.45, 0, .36]), [0, 0, 255], atol=2)
        np.testing.assert_allclose(self.pixel(self.nodes[0]), [255, 0, 0], atol=2)
        np.testing.assert_allclose(self.pixel(self.nodes[1]), [153, 153, 153], atol=2)
        self.axes.view_init(elev=-90, azim=-90)
        self.canvas.draw()
        np.testing.assert_allclose(self.pixel(front), [153, 153, 153], atol=2)
        np.testing.assert_allclose(self.pixel(back), [0, 255, 0], atol=2)

    def test_transparency_reveals_rear_markers_and_edges_and_exports(self):
        for percent, expected in ((50, [77, 204, 77]), (100, [0, 255, 0])):
            self.scene.set_transparency(percent)
            self.canvas.draw()
            np.testing.assert_allclose(self.pixel(self.lines[1].mean(axis=0)), expected, atol=2)
            np.testing.assert_allclose(self.pixel(self.nodes[1]), expected, atol=2)
        self.scene.set_transparency(30)
        for ext in ("svg", "pdf"):
            with self.subTest(ext=ext), io.BytesIO() as buffer:
                self.figure.savefig(buffer, format=ext, dpi=140)
                self.assertGreater(len(buffer.getvalue()), 1000)

    def test_overlapping_folds_receive_one_surface_opacity(self):
        old = self.scene
        for artist in (old.surface, old.rear, old.front):
            artist.remove()
        vertices = np.vstack((old.vertices, old.vertices + [0, 0, .15]))
        faces = np.vstack((old.faces, old.faces + len(old.vertices)))
        self.scene = BrainScene(self.axes, vertices, faces,
                                [[.3, .3, .3], [.3, .3, .3], [.6, .6, .6], [.6, .6, .6]])
        self.scene.set_network(self.lines[1:2], ["#00ff00"], [5], [], [])
        self.scene.set_transparency(30)
        self.canvas.draw()
        np.testing.assert_allclose(self.pixel(self.lines[1].mean(axis=0)), [107, 184, 107], atol=2)
