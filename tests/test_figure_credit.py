import unittest

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from eegapp import APP_NAME
from eegapp.figure_brand import credit_figure


class FigureCreditTests(unittest.TestCase):
    def test_constrained_layout_reserves_space_after_resizing(self):
        fig = Figure(layout="constrained")
        canvas = FigureCanvasAgg(fig)
        ax = fig.subplots()
        ax.set(title="P3", xlabel="Recording time (s)", ylabel="Amplitude (µV)")
        ax.plot([0, 1], [0, 1])
        credit = credit_figure(fig)
        for size in [(3.6, 2.5), (10, 4)]:
            fig.set_size_inches(size)
            canvas.draw()
            self.assertIs(credit_figure(fig), credit)
            self.assertEqual(credit.get_text(), APP_NAME)
            self.assertEqual(ax.get_title(), "P3")
            self.assertLess(credit.get_window_extent().y1, ax.get_tightbbox(canvas.get_renderer()).y0)
            self.assertTrue(fig.bbox.contains(*credit.get_window_extent().p0))
        self.assertEqual(sum(t.get_text() == APP_NAME for t in fig.texts), 1)

    def test_scientific_label_is_preserved(self):
        fig = Figure(layout="constrained")
        fig.supxlabel("Latency (ms)")
        credit = credit_figure(fig)
        self.assertEqual(fig.get_supxlabel(), "Latency (ms)")
        self.assertIs(credit_figure(fig), credit)
