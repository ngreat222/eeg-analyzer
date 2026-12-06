"""Add the application credit once without changing scientific labels."""
from matplotlib.layout_engine import ConstrainedLayoutEngine

from . import APP_NAME


def credit_figure(fig):
    for item in fig.texts:
        if item.get_gid() == "biawwt-figure-credit":
            return item
    # Constrained layout reserves room for a figure label at every canvas size.
    # Explicitly laid-out figures already reserve margins along the edges.
    r, g, b, _ = fig.get_facecolor()
    color = "#536176" if .2126 * r + .7152 * g + .0722 * b > .5 else "#bbc7d9"
    style = dict(ha="right", va="bottom", fontsize=8, fontfamily="DejaVu Sans",
                 color=color, gid="biawwt-figure-credit")
    if isinstance(fig.get_layout_engine(), ConstrainedLayoutEngine) and not fig.get_supxlabel():
        return fig.supxlabel(APP_NAME, x=.985, **style)
    return fig.text(.985, .012, APP_NAME, **style)
