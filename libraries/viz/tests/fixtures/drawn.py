"""What the renderer tests measure on a drawn matplotlib figure."""

import math
from typing import Any

import pytest

from mascope_viz.charts import Figure
from mascope_viz.render import common, theme


def label_clashes(drawn: Any) -> int:
    """Neighbouring x tick labels of a matplotlib figure that overlap: level
    labels by their extents; slanted ones, which are parallel, when their
    ticks stand less than a line's height apart across the slant."""
    from matplotlib.textpath import TextToPath

    drawn.draw_without_rendering()
    measure = TextToPath()
    clashes = 0
    for ax in drawn.axes:
        labels = [t for t in ax.get_xticklabels() if t.get_visible() and t.get_text()]
        for a, b in zip(labels, labels[1:]):
            angle = a.get_rotation()
            if angle == 0:
                clashes += a.get_window_extent().x1 > b.get_window_extent().x0
                continue
            ticks = ax.transData.transform(
                [(a.get_position()[0], 0), (b.get_position()[0], 0)]
            )
            across = (ticks[1][0] - ticks[0][0]) * math.sin(math.radians(angle))
            _, line, _ = measure.get_text_width_height_descent(
                a.get_text(), a.get_fontproperties(), ismath=False
            )
            # Points, as pixels of the figure
            clashes += across < line * drawn.dpi / 72
    return clashes


def placed_lines(fig: Figure, index: int) -> list[tuple[str, int]]:
    """The labels :func:`common.label_places` draws on panel *index*, each
    with its line, in its order."""
    places = common.label_places(fig, fig.panels[index], theme.LIGHT)
    return [
        (p.text, p.line) for p in places.labels.itertuples() if p.line != common.DROPPED
    ]


def point_label_lines(ax) -> list[tuple[str, int]]:
    """The point labels a matplotlib panel draws, each with the line its
    offset from its mark puts it on (:func:`common.label_shift`)."""
    from matplotlib.text import Annotation

    height = theme.LIGHT.type.small * common.LINE_HEIGHT
    out = []
    for text in ax.texts:
        if not isinstance(text, Annotation):
            continue
        shift = text.xyann[1] / 0.75
        if text.get_verticalalignment() == "bottom":
            line = (shift - common.LABEL_OFFSET) / height
        else:
            line = (-shift - common.LABEL_OFFSET) / height + 1
        assert line == pytest.approx(round(line))
        out.append((text.get_text(), round(line)))
    return out


def plotly_point_label_lines(plotted, index: int) -> list[tuple[str, int]]:
    """The point labels a plotly figure draws on its *index*-th axes: the
    text trace's on line 0, then each annotation's on the line its shift
    puts it on."""
    suffix = "" if index == 0 else str(index + 1)
    height = theme.LIGHT.type.small * common.LINE_HEIGHT
    out = []
    for trace in plotted.data:
        if trace.mode == "text" and trace.yaxis == f"y{suffix}":
            out += [(text, 0) for text in trace.text]
    for note in plotted.layout.annotations:
        if note.yref != f"y{suffix}":
            continue
        if note.yanchor == "bottom":
            line = (note.yshift - common.LABEL_OFFSET) / height
        else:
            line = (-note.yshift - common.LABEL_OFFSET) / height + 1
        assert line == pytest.approx(round(line))
        out.append((note.text, round(line)))
    return out


def panel_axes(drawn: Any) -> list[Any]:
    """A matplotlib figure's axes, one per panel: its colour bars left
    out."""
    return [ax for ax in drawn.axes if not hasattr(ax, "_colorbar")]


def point_label_clashes(drawn, fig: Figure) -> tuple[int, int]:
    """How many pairs of point labels a laid-out matplotlib figure prints
    over one another, and how many labels stand outside their panel."""
    drawn.draw_without_rendering()
    clashes = cuts = 0
    for ax, panel in zip(panel_axes(drawn), fig.panels):
        if panel.primitive not in ("sticks", "scatter"):
            continue
        boxes = [t.get_window_extent() for t in ax.texts if t.get_text()]
        clashes += sum(
            a.overlaps(b) for i, a in enumerate(boxes) for b in boxes[i + 1 :]
        )
        plot = ax.get_window_extent()
        cuts += sum(
            not (
                b.x0 >= plot.x0
                and b.x1 <= plot.x1
                and b.y0 >= plot.y0
                and b.y1 <= plot.y1
            )
            for b in boxes
        )
    return clashes, cuts
