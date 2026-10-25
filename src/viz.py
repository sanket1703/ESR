"""Matplotlib house style: validated reference palette (dataviz skill), thin marks,
hairline grids, text in ink tokens (never series colour), one axis per chart."""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
BLUE, ORANGE, AQUA = SERIES[:3]
RED, NEUTRAL = "#e34948", "#f0efec"
SEQ = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]
DIVERGING = LinearSegmentedColormap.from_list("bluegrayred", [BLUE, NEUTRAL, RED])
SEQUENTIAL = LinearSegmentedColormap.from_list("blueseq", SEQ)

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "font.family": ["Helvetica Neue", "Arial", "DejaVu Sans"], "font.size": 10,
    "text.color": INK, "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": MUTED,
    "axes.edgecolor": AXIS, "axes.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "grid.linestyle": "-", "axes.axisbelow": True,
    "axes.titlesize": 12, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlecolor": INK,
    "lines.linewidth": 2, "lines.solid_capstyle": "round", "lines.markersize": 7,
    "legend.frameon": False, "legend.fontsize": 9, "figure.dpi": 110, "savefig.dpi": 200,
    "savefig.bbox": "tight",
})


def finish(fig, path, title=None, subtitle=None, source="Source: NSE BRSR XBRL filings, FY2022-23 to FY2025-26; authors' analysis."):
    h = fig.get_figheight()  # place header in inches above the figure so it never collides, whatever the height
    if title:
        fig.text(0.01, 1 + 0.42 / h, title, ha="left", va="bottom", fontsize=13, fontweight="bold", color=INK)
    if subtitle:
        fig.text(0.01, 1 + 0.14 / h, subtitle, ha="left", va="bottom", fontsize=9.5, color=INK2)
    fig.text(0.01, -0.10 / h, source, ha="left", va="top", fontsize=7.5, color=MUTED)
    fig.savefig(path)
    plt.close(fig)
