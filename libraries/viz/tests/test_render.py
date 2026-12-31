"""The Figure spec and its two renderers (docs/dev/visual_digest.md, 2.4).

Every primitive renders on both backends from the same spec; a NaN bin
breaks a line on both; log axes, bands and spans appear on both; the
palettes pass the contrast check in both themes; a PNG is the same bytes
on every run; a spec round-trips through JSON and renders the same from
the parsed document; and the data layer and the charts import without
the renderers.
"""

import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
import zoneinfo
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from fixtures import specs
from fixtures.drawn import (
    label_clashes,
    panel_axes,
    placed_lines,
    plotly_point_label_lines,
    point_label_clashes,
    point_label_lines,
)
from matplotlib.collections import PolyCollection, QuadMesh
from matplotlib.patches import PathPatch, Rectangle
from matplotlib.path import Path as MplPath
from matplotlib.table import Table

from mascope_viz import render
from mascope_viz.charts import FIGURE_SPEC_VERSION, PRIMITIVES, Figure, Panel
from mascope_viz.render import common, theme


TESTS = Path(__file__).parent

ALL = [*specs.FIGURES, *specs.EXTRA, "everything"]


def _figure(name: str) -> Figure:
    if name == "everything":
        return specs.everything()
    return {**specs.FIGURES, **specs.EXTRA}[name]()


def _png(fig: Figure, theme_name: str = "light") -> bytes:
    drawn = render.matplotlib(fig, theme=theme_name)
    buffer = io.BytesIO()
    drawn.savefig(buffer, format="png")
    return buffer.getvalue()


def _texts(drawn) -> list[str]:
    """Every text a matplotlib figure draws."""
    return [t.get_text() for t in drawn.findobj(lambda a: hasattr(a, "get_text"))]


def _runs(line) -> int:
    """How many pieces a matplotlib line is drawn in: a NaN starts a new
    one."""
    codes = [code for _, code in line.get_path().iter_segments(remove_nans=True)]
    return codes.count(MplPath.MOVETO)


# --- every primitive, both backends ---------------------------------------------


def test_the_fixtures_cover_every_primitive():
    assert set(specs.FIGURES) == set(PRIMITIVES)
    assert {p.primitive for p in specs.everything().panels} == set(PRIMITIVES)


@pytest.mark.parametrize("theme_name", theme.THEMES)
@pytest.mark.parametrize("name", ALL)
def test_every_primitive_renders_on_both_backends(name, theme_name):
    fig = _figure(name)
    drawn = render.matplotlib(fig, theme=theme_name)
    assert _png(fig, theme_name).startswith(b"\x89PNG")
    assert len(drawn.axes) >= len(fig.panels)
    plotted = render.plotly(fig, theme=theme_name)
    json.loads(plotted.to_json())
    assert plotted.layout.paper_bgcolor == theme.get(theme_name).paper
    assert len(plotted.data) >= len(fig.panels)


#: The trace types each primitive's fixture draws with plotly: a legend
#: entry with no data of its own (a gap, a hollow box) is a scatter, and so
#: are the bars' intervals.
TRACES = {
    "series": {"scatter"},
    "strip": {"bar", "scatter"},
    "heatmap": {"heatmap", "scatter"},
    "scatter": {"scatter"},
    "sticks": {"scatter"},
    "bars": {"bar", "scatter"},
    "box": {"box", "scatter"},
    "table": {"table"},
}


@pytest.mark.parametrize("name", list(specs.FIGURES))
def test_each_primitive_draws_its_marks_on_both_backends(name):
    fig = specs.FIGURES[name]()
    plotted = render.plotly(fig)
    assert {trace.type for trace in plotted.data} == TRACES[name]
    ax = render.matplotlib(fig).axes[0]
    children = ax.get_children()
    if name == "series":
        assert len(ax.get_lines()) >= 2
    elif name == "strip":
        assert any(isinstance(c, PolyCollection) for c in children)
    elif name == "heatmap":
        assert any(isinstance(c, QuadMesh) for c in children)
    elif name == "scatter":
        assert len(ax.collections) >= 1
    elif name == "sticks":
        assert ax.collections and ax.collections[0].get_segments()
    elif name == "bars":
        bars = [c for c in children if isinstance(c, Rectangle) and c.get_width() < 1]
        assert len(bars) == 6
    elif name == "box":
        assert len([c for c in children if isinstance(c, PathPatch)]) == 7
    else:
        assert any(isinstance(c, Table) for c in children)


def test_the_eight_primitives_draw_the_same_counts_on_both_backends():
    """What a renderer draws of a spec is the spec's: the same bars, boxes,
    sticks and cells on both."""
    bars = specs.bars()
    plotted = render.plotly(bars)
    drawn = render.matplotlib(bars)
    plotly_bars = sum(len(t.x) for t in plotted.data if t.type == "bar")
    mpl_bars = sum(
        1
        for ax in drawn.axes
        for c in ax.get_children()
        if isinstance(c, Rectangle) and 0 < c.get_width() < 1
    )
    assert plotly_bars == mpl_bars == 12
    box = specs.box()
    plotly_boxes = sum(len(t.x) for t in render.plotly(box).data if t.type == "box")
    mpl_boxes = sum(
        isinstance(c, PathPatch) for c in render.matplotlib(box).axes[0].get_children()
    )
    # One box has no first quartile: neither draws it.
    assert plotly_boxes == mpl_boxes == 7
    sticks = specs.sticks()
    plotly_sticks = sum(
        sum(1 for v in t.y if v is not None) // 2
        for t in render.plotly(sticks).data
        if t.mode == "lines"
    )
    mpl_sticks = sum(
        len(c.get_segments())
        for ax in render.matplotlib(sticks).axes
        for c in ax.collections
    )
    assert plotly_sticks == mpl_sticks == 16


#: The axes whose grid a primitive hides: a heatmap's cells, a strip's rows
#: and a category x. Every other axis draws its grid.
HIDDEN_GRIDS = {"strip": {"y"}, "heatmap": {"x", "y"}, "bars": {"x"}, "box": {"x"}}


def _mpl_grid(ax, axis: str) -> bool:
    """Whether a matplotlib axis draws its grid: every gridline, or none."""
    shown = {line.get_visible() for line in getattr(ax, f"{axis}axis").get_gridlines()}
    assert len(shown) == 1
    return shown.pop()


@pytest.mark.parametrize("theme_name", theme.THEMES)
@pytest.mark.parametrize("name", ALL)
def test_both_backends_hide_the_same_grids(name, theme_name):
    """The theme's axis style does not turn a grid a panel hides back on:
    plotly styles the axes before the panels draw."""
    fig = _figure(name)
    drawn = render.matplotlib(fig, theme=theme_name)
    drawn.draw_without_rendering()
    axes = [ax for ax in drawn.axes if ax.get_subplotspec() is not None]
    plotted = render.plotly(fig, theme=theme_name)
    style = theme.get(theme_name)
    cells = common.arrange(fig, style).cells
    for panel, ax, (row, column) in zip(fig.panels, axes, cells, strict=True):
        if panel.primitive == "table":
            continue
        subplot = plotted.get_subplot(row + 1, column + 1)
        for axis in ("x", "y"):
            shown = axis not in HIDDEN_GRIDS.get(panel.primitive, set())
            where = (panel.primitive, axis)
            assert _mpl_grid(ax, axis) is shown, where
            styled = getattr(subplot, f"{axis}axis")
            assert styled.showgrid == shown, where
            # The rest of the theme's style still reaches every axis.
            assert styled.gridcolor == style.grid, where
            assert styled.showline is True and styled.zeroline is False, where


# --- gaps, log axes, bands and spans -------------------------------------------------


def test_a_nan_bin_breaks_the_line_on_both_backends():
    fig = specs.series()
    rows = fig.data[fig.data["key"] == "ion:1"]
    gaps = np.flatnonzero(rows["value"].isna().to_numpy())
    assert list(gaps) == [20, 21, 30, 32]
    ax = render.matplotlib(fig).axes[0]
    line = next(line for line in ax.get_lines() if len(line.get_ydata()) == 48)
    assert np.isnan(np.asarray(line.get_ydata(), dtype=float)[gaps]).all()
    # 0-19, 22-29, 31 alone, 33-47
    assert _runs(line) == 4
    plotted = render.plotly(fig)
    lines = [t for t in plotted.data if t.mode == "lines" and t.fill is None]
    assert len(lines) == 2
    for trace in lines:
        assert trace.connectgaps is False
        assert [i for i, v in enumerate(trace.y) if v is None] == [20, 21, 30, 32]


def test_a_value_alone_between_gaps_is_a_point_on_both_backends():
    """A line through one value draws nothing: both draw it as a point."""
    fig = specs.series()
    ax = render.matplotlib(fig).axes[0]
    dots = [
        line
        for line in ax.get_lines()
        if line.get_linestyle() == "None" and line.get_marker() == "o"
    ]
    assert len(dots) == 2 and all(len(d.get_xdata()) == 1 for d in dots)
    plotted = render.plotly(fig)
    points = [t for t in plotted.data if t.mode == "markers"]
    assert len(points) == 2 and all(len(t.y) == 1 for t in points)


def test_log_axes_bands_and_spans_appear_on_both_backends():
    fig = specs.series()
    ax = render.matplotlib(fig).axes[0]
    assert ax.get_yscale() == "log"
    bands = [c for c in ax.collections if isinstance(c, PolyCollection)]
    # Four runs of band per species: the line's runs.
    assert len(bands) == 8
    spans = [
        c
        for c in ax.get_children()
        if isinstance(c, Rectangle) and c.get_zorder() == 0.5
    ]
    assert len(spans) == 2
    rules = [line for line in ax.get_lines() if line.get_zorder() == 1.5]
    assert len(rules) == 1
    texts = [t.get_text().strip() for t in ax.texts]
    assert {"Episode 1", "no samples", "run changes"} <= set(texts)
    plotted = render.plotly(fig)
    assert plotted.layout.yaxis.type == "log"
    filled = [t for t in plotted.data if t.fill == "toself"]
    assert len(filled) == 2
    assert sum(v is None for v in filled[0].x) == 3
    shapes = plotted.layout.shapes
    assert [s.type for s in shapes] == ["rect", "rect", "line"]
    gap, event = theme.LIGHT.token("gap"), theme.LIGHT.token("event")
    assert shapes[0].fillcolor.startswith(
        "rgba(" + ",".join(str(round(c * 255)) for c in theme.rgb(event))
    )
    assert shapes[1].fillcolor.startswith(
        "rgba(" + ",".join(str(round(c * 255)) for c in theme.rgb(gap))
    )
    assert {"Episode 1", "no samples", "run changes"} <= {
        a.text for a in plotted.layout.annotations
    }


def test_a_log_axis_draws_a_value_that_is_not_positive_as_a_gap():
    fig = specs.series()
    fig.data.loc[5, "value"] = 0.0
    fig.data.loc[6, "value"] = -1.0
    fig = Figure.from_json(fig.to_json())
    line = next(
        line
        for line in render.matplotlib(fig).axes[0].get_lines()
        if len(line.get_ydata()) == 48
    )
    assert np.isnan(np.asarray(line.get_ydata(), dtype=float)[[5, 6]]).all()
    trace = render.plotly(fig).data[1]
    assert trace.y[5] is None and trace.y[6] is None


def test_time_axes_show_the_columns_zone_on_both_backends():
    """Both renderers place a time at its instant and label the axis in
    the column's zone, by one tick rule: plotly, which has no zones, is
    given the instant as its UTC time and the ticks as a list."""
    fig = specs.series()
    first = pd.Timestamp("2026-07-01T00:00", tz=specs.ZONE)
    plotted = render.plotly(fig)
    # Midnight in Helsinki is 21:00 UTC the day before.
    assert plotted.data[1].x[0] == "2026-06-30T21:00:00"
    axis = plotted.layout.xaxis
    assert axis.type == "date" and axis.tickmode == "array"
    low, high = first, first + pd.Timedelta(hours=47)
    # The axes, their zones and the instants their marks reach, for a page.
    assert plotted.layout.meta == {
        "mascope_time_axes": {"xaxis": specs.ZONE},
        "mascope_time_reach": {"xaxis": [low.value // 10**6, high.value // 10**6]},
    }
    ticks = common.time_ticks(low, high, specs.ZONE, theme.LIGHT.layout.width)
    assert list(axis.tickvals) == [t.tz_localize(None).isoformat() for t, _ in ticks]
    # The days the range shows under the first tick, as plotly wrote them.
    texts = [text for _, text in ticks]
    texts[0] += "<br>Jul 1 - 2, 2026"
    assert list(axis.ticktext) == texts
    assert "Jul-02" in axis.ticktext
    drawn = render.matplotlib(fig)
    drawn.canvas.draw()
    ax = drawn.axes[0]
    # matplotlib's date number of the first bin's instant: days since 1970 UTC
    assert ax.get_lines()[0].get_xdata()[0] == pytest.approx(
        first.as_unit("ns").value / 86400e9, abs=1e-9
    )
    view = [pd.Timestamp(v * 86400e9, tz="UTC") for v in ax.get_xlim()]
    expected = common.time_ticks(*view, specs.ZONE, theme.LIGHT.layout.width)
    assert ax.get_xticks() == pytest.approx(
        [t.value / 86400e9 for t, _ in expected], abs=1e-9
    )
    assert [t.get_text() for t in ax.get_xticklabels()] == [
        text for _, text in expected
    ]


# --- a clock change: instants, ticks in the zone, hovers -------------------------------------

#: The issue's figure: hourly in Helsinki across the night clocks go back.
_BACK = pd.date_range("2026-10-24 22:00", periods=6, freq="1h", tz="UTC")


def _hourly(start: pd.DatetimeIndex) -> Figure:
    return Figure(
        "p",
        "t",
        data=pd.DataFrame({"t": start.tz_convert(specs.ZONE), "v": np.arange(6.0)}),
        panels=[Panel("series", encodings={"x": "t", "y": "v"})],
    )


def _ms(values) -> np.ndarray:
    """plotly x values (UTC times) as milliseconds since 1970."""
    return np.array(
        [pd.Timestamp(v).as_unit("ns").value // 1_000_000 for v in values],
        dtype="int64",
    )


def test_a_clock_going_back_repeats_an_hours_label_not_its_place():
    plotted = render.plotly(_hourly(_BACK))
    x = _ms(plotted.data[0].x)
    assert (np.diff(x) == 3_600_000).all()
    assert list(plotted.layout.xaxis.ticktext) == [
        "01:00<br>Oct 25, 2026",
        "02:00",
        "03:00",
        "03:00",
        "04:00",
        "05:00",
    ]
    assert list(_ms(plotted.layout.xaxis.tickvals)) == list(x)


def test_a_clock_going_forward_leaves_no_hole_and_one_label_out():
    spring = pd.date_range("2026-03-28 22:00", periods=6, freq="1h", tz="UTC")
    plotted = render.plotly(_hourly(spring))
    assert (np.diff(_ms(plotted.data[0].x)) == 3_600_000).all()
    labels = list(plotted.layout.xaxis.ticktext)
    assert labels == [
        "Mar-29<br>Mar 29, 2026",
        "01:00",
        "02:00",
        "04:00",
        "05:00",
        "06:00",
    ]
    assert (np.diff(_ms(plotted.layout.xaxis.tickvals)) == 3_600_000).all()


@pytest.mark.parametrize("direction", ["back", "forward"])
def test_strip_cells_heatmap_columns_and_spans_meet_across_a_change(direction):
    fig = specs.clock_change(direction)
    plotted = render.plotly(fig)
    hour = 3_600_000
    (bars,) = [t for t in plotted.data if t.type == "bar"]
    rows: dict[str, list[tuple[int, int]]] = {}
    for row, base, width in zip(bars.y, _ms(bars.base), bars.x):
        rows.setdefault(row, []).append((int(base), int(base + width)))
    for cells in rows.values():
        cells.sort()
        assert all(end == start for (_, end), (start, _) in zip(cells, cells[1:]))
        assert all(end - start == hour for start, end in cells)
    (heatmap,) = [t for t in plotted.data if t.type == "heatmap"]
    assert (np.diff(_ms(heatmap.x)) == hour).all()
    # The strip's axis runs from its first cell's start to its last's end.
    starts = [start for cells in rows.values() for start, _ in cells]
    ends = [end for cells in rows.values() for _, end in cells]
    strip_axis = plotted.layout[f"xaxis{'' if bars.xaxis == 'x' else bars.xaxis[1:]}"]
    assert list(_ms(strip_axis.range)) == [min(starts), max(ends)]
    span = next(s for s in plotted.layout.shapes if s.type == "rect")
    assert _ms([span.x1])[0] - _ms([span.x0])[0] == 2 * hour
    # matplotlib draws them alike.
    ax_strip = render.matplotlib(fig).axes[1]
    widths = [
        path.get_extents().width
        for collection in ax_strip.collections
        if isinstance(collection, PolyCollection)
        for path in collection.get_paths()
    ]
    assert widths and all(w == pytest.approx(1 / 24) for w in widths)


def _plotly_instants(fig: Figure) -> dict[int, set[int]]:
    """Per panel, the instants (ms) plotly places marks of a time x at:
    series points, strip cells' starts, heatmap columns."""
    plotted = render.plotly(fig)
    names = {}
    arrangement = common.arrange(fig, theme.LIGHT)
    for index, (row, column) in enumerate(arrangement.cells):
        sub = plotted.get_subplot(row + 1, column + 1)
        if hasattr(sub, "xaxis"):
            names["x" + sub.xaxis.plotly_name[len("xaxis") :]] = index
    found: dict[int, set[int]] = {}
    for trace in plotted.data:
        if trace.type == "table":
            continue
        panel = names.get(trace.xaxis or "x")
        if panel is None or not common.time_kind(fig, fig.panels[panel], "x"):
            continue
        if trace.type == "bar":
            values = trace.base
        elif trace.type == "heatmap" or (
            trace.type == "scatter" and "lines" in (trace.mode or "")
        ):
            values = trace.x
        else:
            continue
        if trace.type == "scatter" and trace.fill:
            continue
        found.setdefault(panel, set()).update(
            int(v) for v in _ms([v for v in values if v is not None])
        )
    return found


def _matplotlib_instants(fig: Figure) -> dict[int, set[int]]:
    """The same, as matplotlib places them."""
    drawn = render.matplotlib(fig)
    found: dict[int, set[int]] = {}
    day = 86_400_000
    # The panels' axes, not their colour bars'
    axes = [ax for ax in drawn.axes if ax.get_subplotspec() is not None]
    for index, (panel, ax) in enumerate(zip(fig.panels, axes)):
        if panel.primitive == "table" or not common.time_kind(fig, panel, "x"):
            continue
        places: list[float] = []
        if panel.primitive == "series":
            for line in ax.get_lines():
                if line.get_zorder() == 1.5 or not len(line.get_xdata()):
                    continue
                places += list(np.asarray(line.get_xdata(), dtype=float))
        elif panel.primitive == "strip":
            for collection in ax.collections:
                if isinstance(collection, PolyCollection):
                    places += [p.vertices[:, 0].min() for p in collection.get_paths()]
        elif panel.primitive == "heatmap":
            mesh = next(c for c in ax.collections if isinstance(c, QuadMesh))
            edges = mesh.get_coordinates()[0, :, 0]
            places += list((edges[:-1] + edges[1:]) / 2)
        found[index] = {int(round(p * day)) for p in places if np.isfinite(p)}
    return found


@pytest.mark.parametrize("name", [*ALL])
def test_both_renderers_place_every_time_at_the_same_instant(name):
    fig = _figure(name)
    plotted = _plotly_instants(fig)
    drawn = _matplotlib_instants(fig)
    assert plotted.keys() == drawn.keys()
    for panel in plotted:
        assert plotted[panel] == drawn[panel], panel


def test_a_hover_inside_the_repeated_hour_names_its_offset():
    trace = render.plotly(_hourly(_BACK)).data[0]
    # A line without a name has no name beside its hover, as plotly's own
    assert trace.hovertemplate == "(%{customdata}, %{y})<extra></extra>"
    named = render.plotly(specs.series()).data[1]
    assert named.hovertemplate == "(%{customdata}, %{y})" and named.name
    assert list(trace.customdata) == [
        "2026-10-25 01:00",
        "2026-10-25 02:00",
        "2026-10-25 03:00 (UTC+03:00)",
        "2026-10-25 03:00 (UTC+02:00)",
        "2026-10-25 04:00",
        "2026-10-25 05:00",
    ]
    fig = specs.clock_change("back")
    plotted = render.plotly(fig)
    (bars,) = [t for t in plotted.data if t.type == "bar"]
    assert "2026-10-25 03:00 (UTC+02:00)" in bars.customdata
    assert bars.hovertemplate == "%{customdata}<br>%{y}<extra></extra>"
    (heatmap,) = [t for t in plotted.data if t.type == "heatmap"]
    assert heatmap.hovertemplate == (
        "x: %{text}<br>y: %{y}<br>z: %{customdata}<extra></extra>"
    )
    assert heatmap.text[0][3] == "2026-10-25 03:00 (UTC+03:00)"
    assert heatmap.text[1][4] == "2026-10-25 03:00 (UTC+02:00)"
    # Away from a change a hover gives no offset; seconds only when a time
    # has them.
    texts = common.time_texts(
        pd.Series(
            pd.to_datetime(["2026-07-01T08:00:30Z", None], utc=True)
        ).dt.tz_convert(specs.ZONE)
    )
    assert texts == ["2026-07-01 11:00:30", None]
    # A time without a zone is read as it is.
    assert common.time_texts(pd.Series(pd.to_datetime(["2026-10-25T03:00"]))) == [
        "2026-10-25 03:00"
    ]


def _utc_series(**options) -> Panel:
    return Panel("series", encodings={"x": "t", "y": "v"}, options=options)


def _utc_frame(start: str, hours: int) -> pd.DataFrame:
    t = pd.date_range(start, periods=hours, freq="1h", tz="UTC")
    return pd.DataFrame({"t": t, "v": np.arange(float(hours))})


@pytest.mark.parametrize(
    "options",
    [
        {"rules": [{"at": pd.Timestamp("2026-07-02T00:00", tz="UTC"), "label": ""}]},
        {
            "spans": [
                {
                    "start": pd.Timestamp("2026-07-01T20:00", tz="UTC"),
                    "end": pd.Timestamp("2026-07-02T00:00", tz="UTC"),
                    "label": "",
                    "kind": "event",
                }
            ]
        },
    ],
    ids=["rule", "span"],
)
def test_a_figures_ticks_reach_its_spans_and_rules(options):
    """The ticks of a returned figure cover all its marks reach, a span
    or a rule past the data's end included."""
    fig = Figure(
        "r",
        "R",
        data=_utc_frame("2026-07-01T00:00", 7),
        panels=[_utc_series(**options)],
    )
    axis = render.plotly(fig).layout.xaxis
    assert axis.tickvals[-1] == "2026-07-02T00:00:00"
    assert axis.ticktext[-1] == "Jul-02"


def test_a_strips_and_a_lone_heatmap_cells_ticks_reach_their_ends():
    data = pd.DataFrame(
        {
            "t": pd.to_datetime(["2026-07-01T00:00", "2026-07-01T01:00"], utc=True),
            "row": "a",
            "v": [1.0, 2.0],
        }
    )
    strip = Panel(
        "strip",
        encodings={"x": "t", "y": "row", "value": "v"},
        options={"width": "12h"},
    )
    axis = render.plotly(Figure("s", "S", panels=[strip], data=data)).layout.xaxis
    # The last cell ends at 13:00.
    assert axis.tickvals[-1] == "2026-07-01T12:00:00"
    moment = pd.Timestamp("2026-07-01T12:00", tz="UTC")
    lone = render.plotly(_grid_figure([moment], [3.0, 4.0], {})).layout.xaxis
    # A lone cell is a day wide: its ticks run from 00:00 to 24:00.
    assert lone.tickvals[0] == "2026-07-01T00:00:00"
    assert lone.tickvals[-1] == "2026-07-02T00:00:00"


def test_panels_sharing_x_share_their_ticks_an_empty_one_included():
    data = pd.concat(
        [
            _utc_frame("2026-07-01T00:00", 3).assign(part="first"),
            _utc_frame("2026-07-03T00:00", 3).assign(part="second"),
        ],
        ignore_index=True,
    ).assign(row="a")
    panels = [
        Panel("series", encodings={"x": "t", "y": "v"}, where={"part": part})
        for part in ("first", "second")
    ]
    # A strip without a cell draws nothing on its axis
    panels.append(
        Panel("strip", encodings={"x": "t", "y": "row"}, where={"part": "empty"})
    )
    plotted = render.plotly(Figure("s", "S", panels=panels, data=data, share_x=True))
    axes = [plotted.layout[name] for name in ("xaxis", "xaxis2", "xaxis3")]
    assert all(axis.tickvals == axes[0].tickvals for axis in axes)
    # They span both panels' data: two days and two hours.
    assert axes[0].tickvals[0] == "2026-07-01T00:00:00"
    assert axes[0].tickvals[-1] >= "2026-07-03T00:00:00"
    assert set(plotted.layout.meta["mascope_time_axes"]) == {
        "xaxis",
        "xaxis2",
        "xaxis3",
    }
    # Without share_x each panel ticks its own range.
    alone = render.plotly(Figure("s", "S", panels=panels[:2], data=data))
    assert alone.layout.xaxis.tickvals[-1] < "2026-07-02T00:00:00"


def test_a_value_alone_and_a_marked_strip_cell_hover_in_the_zone():
    t = _BACK.tz_convert(specs.ZONE)
    values = [np.nan, np.nan, np.nan, 3.0, np.nan, np.nan]
    fig = Figure(
        "a",
        "A",
        data=pd.DataFrame({"t": t, "v": values}),
        panels=[Panel("series", encodings={"x": "t", "y": "v"})],
    )
    (alone,) = [t for t in render.plotly(fig).data if t.mode == "markers"]
    assert list(alone.customdata) == ["2026-10-25 03:00 (UTC+02:00)"]
    assert alone.hovertemplate == "(%{customdata}, %{y})<extra></extra>"
    strip = specs.strip()
    (marks,) = [
        trace
        for trace in render.plotly(strip).data
        if trace.type == "scatter" and trace.marker.symbol == "triangle-down"
    ]
    # The marked hour, 06:00 to 07:00 on 2 July in Helsinki: its middle.
    assert list(marks.customdata) == ["2026-07-02 06:30"] * len(marks.x)
    # At its instant: 03:30 UTC.
    assert list(marks.x) == ["2026-07-02T03:30:00"] * len(marks.x)
    assert marks.hovertemplate == "%{customdata}<br>%{y}"


def test_a_time_y_axis_is_placed_and_ticked_alike():
    """A heatmap's y may be time too: placed at its instants and ticked in
    its zone on both renderers."""
    t = _BACK.tz_convert(specs.ZONE)
    data = pd.DataFrame({"x": "a", "t": t, "v": np.arange(6.0)})
    panel = Panel("heatmap", encodings={"x": "x", "y": "t", "value": "v"})
    fig = Figure("y", "Y", panels=[panel], data=data)
    plotted = render.plotly(fig)
    (cells,) = [trace for trace in plotted.data if trace.type == "heatmap"]
    assert (np.diff(_ms(cells.y)) == 3_600_000).all()
    assert cells.text[3][0] == "2026-10-25 03:00 (UTC+02:00)"
    assert cells.hovertemplate.startswith("x: %{x}<br>y: %{text}<br>")
    # Time on both axes: the cell's text gives both.
    both = Figure(
        "b",
        "B",
        panels=[Panel("heatmap", encodings={"x": "t", "y": "u", "value": "v"})],
        data=pd.DataFrame({"t": t[:2], "u": t[2:4], "v": [1.0, 2.0]}),
    )
    (cells,) = [t for t in render.plotly(both).data if t.type == "heatmap"]
    assert cells.text[1][0] == ("2026-10-25 01:00<br>y: 2026-10-25 03:00 (UTC+02:00)")
    assert cells.hovertemplate == "x: %{text}<br>z: %{customdata}<extra></extra>"
    assert plotted.layout.meta["mascope_time_axes"] == {"yaxis": specs.ZONE}
    # Ticked over the cells' edges, by the panel's height.
    half = pd.Timedelta(minutes=30)
    ticks = common.time_ticks(
        _BACK[0] - half, _BACK[-1] + half, specs.ZONE, theme.LIGHT.layout.panel
    )
    texts = [text for _, text in ticks]
    texts[0] += "<br>" + common.time_context(
        _BACK[0] - half, _BACK[-1] + half, specs.ZONE
    )
    assert list(plotted.layout.yaxis.ticktext) == texts
    assert list(_ms(plotted.layout.yaxis.tickvals)) == [
        t.value // 1_000_000 for t, _ in ticks
    ]
    drawn = render.matplotlib(fig)
    drawn.canvas.draw()
    ax = drawn.axes[0]
    labels = [label.get_text() for label in ax.get_yticklabels()]
    view = [pd.Timestamp(v * 86400e9, tz="UTC") for v in ax.get_ylim()]
    expected = common.time_ticks(*view, specs.ZONE, theme.LIGHT.layout.panel)
    assert labels == [text for _, text in expected]


def test_a_time_axis_without_a_mark_is_named_for_the_page():
    data = pd.DataFrame(
        {
            "x": pd.Series([], dtype="object"),
            "t": pd.DatetimeIndex([], tz=specs.ZONE).as_unit("ns"),
            "v": pd.Series([], dtype="float64"),
        }
    )
    panel = Panel("heatmap", encodings={"x": "x", "y": "t", "value": "v"})
    plotted = render.plotly(Figure("e", "E", panels=[panel], data=data))
    # Named, with no marks to reach.
    assert plotted.layout.meta == {
        "mascope_time_axes": {"yaxis": specs.ZONE},
        "mascope_time_reach": {},
    }
    assert plotted.layout.yaxis.tickvals is None


def test_a_time_axis_without_a_mark_is_drawn_on_windows_too(monkeypatch):
    """matplotlib leaves such an axis at 1970's first day, and its ticks ask
    for the zone's offset a day before that. On Windows ``fromtimestamp``
    refuses a time more than 12 hours before 1970. CI runs on Linux, which
    takes any, so the test refuses it on every platform."""

    class OnWindows(datetime.datetime):
        @classmethod
        def fromtimestamp(cls, timestamp, tz=None):
            if timestamp < -12 * 3600:
                raise OSError(22, "Invalid argument")
            return super().fromtimestamp(timestamp, tz)

    names = vars(datetime) | {"datetime": OnWindows}
    monkeypatch.setattr(common, "datetime", SimpleNamespace(**names))
    fig = _hourly(_BACK)
    fig.data = fig.data.iloc[:0]
    drawn = render.matplotlib(fig)
    drawn.canvas.draw()
    labels = [label.get_text() for label in drawn.axes[0].get_xticklabels()]
    assert labels == ["04:00", "08:00", "12:00", "16:00", "20:00", "Jan-02"]
    # A time before 1970 has the offset its zone kept then: here summer time
    evening = ("1969-07-20T22:00Z", "1969-07-21T04:00Z")
    ticks = common.time_ticks(*evening, "America/New_York", 440)
    assert [label for _, label in ticks] == ["18:00", "20:00", "22:00", "Jul-21"]


@pytest.mark.parametrize(
    ("tz", "name"),
    [
        (None, "UTC"),
        (datetime.timezone.utc, "UTC"),
        (zoneinfo.ZoneInfo("Europe/Helsinki"), "Europe/Helsinki"),
        (datetime.timezone(datetime.timedelta(hours=5, minutes=30)), "+05:30"),
        (datetime.timezone(datetime.timedelta(hours=-3)), "-03:00"),
    ],
)
def test_a_columns_zone_is_named_as_the_tick_rule_and_a_page_read_it(tz, name):
    assert common.zone_name(tz) == name
    if tz is not None:
        moment = datetime.datetime(2026, 10, 25, 1, 30, tzinfo=datetime.timezone.utc)
        zone = common.zone_of(name)
        assert moment.astimezone(zone).utcoffset() == moment.astimezone(tz).utcoffset()


_TICK_CASES = json.loads((TESTS / "fixtures" / "time_ticks.json").read_text())["cases"]


@pytest.mark.parametrize("case", _TICK_CASES, ids=[c["case"] for c in _TICK_CASES])
def test_the_tick_rule_passes_the_fixture_cases(case):
    ticks = common.time_ticks(case["start"], case["end"], case["zone"], case["width"])
    assert [
        {"at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "label": label} for at, label in ticks
    ] == case["ticks"]
    assert (
        common.time_context(case["start"], case["end"], case["zone"])
        == (case["context"])
    )


def test_the_fixture_names_the_day_of_a_window_and_the_span_across_midnight():
    """The cases the context rests on: a window inside one day and one
    across midnight, both in a zone other than UTC, where the day in the
    zone is not the day in UTC."""
    by_case = {c["case"]: c for c in _TICK_CASES}
    inside = by_case["a zoom into a few hours names the day in the zone, not in UTC"]
    assert (inside["zone"], inside["context"]) == ("Europe/Helsinki", "Oct 10, 2026")
    across = by_case["a day across the change, four-hour steps"]
    assert (across["zone"], across["context"]) == (
        "Europe/Helsinki",
        "Oct 25 - 26, 2026",
    )
    year = by_case["across New Year in the zone: the span names both years"]
    assert year["context"] == "Dec 31, 2026 - Jan 1, 2027"
    month = by_case["clocks go back at 02:00 in New York: 01:00 twice"]
    assert month["context"] == "Oct 31 - Nov 1, 2026"


_NODE = textwrap.dedent(
    """
    const fs = require("fs");
    const source = fs.readFileSync(process.argv[1], "utf8");
    const M = new Function(source + "; return MascopeTimeTicks;")();
    const cases = JSON.parse(fs.readFileSync(process.argv[2], "utf8")).cases;
    const ticks = cases.map((c) =>
      M.ticks(Date.parse(c.start), Date.parse(c.end), c.zone, c.width).map((t) => ({
        at: new Date(t.at).toISOString().replace(".000Z", "Z"),
        label: t.label,
      }))
    );
    const contexts = cases.map((c) =>
      M.context(Date.parse(c.start), Date.parse(c.end), c.zone)
    );
    const read = ["2026-10-25 01:30:12.5", "2026-10-25", "2026-10-25T03:00", 1.5e12]
      .map((v) => M.iso(M.parse(v)));
    console.log(JSON.stringify({ ticks, contexts, read }));
    """
)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_pages_tick_rule_passes_the_fixture_cases_too():
    """``time_ticks.js``, which a saved figure ticks again by on zoom, is
    the Python rule line for line: it gives the fixture's ticks."""
    source = Path(common.__file__).with_name("time_ticks.js")
    done = subprocess.run(
        ["node", "-e", _NODE, str(source), str(TESTS / "fixtures" / "time_ticks.json")],
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(done.stdout)
    for case, ticks in zip(_TICK_CASES, result["ticks"]):
        assert ticks == case["ticks"], case["case"]
    assert result["contexts"] == [case["context"] for case in _TICK_CASES]
    # The ends of a range as plotly.js gives them, read back as UTC times.
    assert result["read"] == [
        "2026-10-25T01:30:12",
        "2026-10-25T00:00:00",
        "2026-10-25T03:00:00",
        "2017-07-14T02:40:00",
    ]


def test_a_saved_figure_ticks_again_on_zoom_and_a_returned_one_keeps_its_ticks(
    tmp_path,
):
    fig = _hourly(_BACK)
    page = render.save(fig, tmp_path / "a.html").read_text(encoding="utf-8")
    assert "var MascopeTimeTicks" in page
    assert 'MascopeTimeTicks.follow(document.getElementById("figure-p"));' in page
    # The figure render.plotly returns names its time axes for a page that
    # would, and keeps the ticks of its full range.
    plotted = render.plotly(fig)
    assert plotted.layout.meta["mascope_time_axes"] == {"xaxis": specs.ZONE}
    assert len(plotted.layout.xaxis.tickvals) == 6
    # A figure without a time axis names none.
    assert render.plotly(specs.scatter()).layout.meta is None


def test_a_saved_month_names_its_days_under_the_first_tick(tmp_path):
    """The issue's figure: a month, hourly, in Helsinki. Its saved page
    names the days the axis shows, and the PNG of it leaves them out: a
    static figure always shows its full range, and its subtitle names it."""
    t = pd.date_range("2026-10-01", periods=24 * 30, freq="1h", tz=specs.ZONE)
    fig = Figure(
        "p",
        "t",
        data=pd.DataFrame({"t": t, "v": np.arange(len(t), dtype=float)}),
        panels=[Panel("series", encodings={"x": "t", "y": "v"})],
    )
    page = render.save(fig, tmp_path / "month.html").read_text()
    # plotly writes the layout as JSON, with "<" and ">" escaped.
    assert "\\u003cbr\\u003eOct 1 - 30, 2026" in page
    assert render.plotly(fig).layout.xaxis.ticktext[0].endswith("<br>Oct 1 - 30, 2026")
    drawn = render.matplotlib(fig)
    drawn.canvas.draw()
    labels = [label.get_text() for label in drawn.axes[0].get_xticklabels()]
    assert labels and not any("2026" in label for label in labels)


_FOLLOW = textwrap.dedent(
    """
    const fs = require("fs");
    const source = fs.readFileSync(process.argv[1], "utf8");
    const given = JSON.parse(process.argv[2]);
    const patches = [];
    const Plotly = { relayout: (plot, patch) => patches.push(patch) };
    const M = new Function("Plotly", source + "; return MascopeTimeTicks;")(Plotly);
    const handlers = [];
    const plot = {
      layout: { meta: given.meta },
      _fullLayout: { xaxis: { range: given.ranges[0], _length: 880 } },
      on: (name, handler) => handlers.push(handler),
    };
    M.follow(plot);
    // Each further range is one the reader zoomed or panned to.
    given.ranges.slice(1).forEach((range) => {
      plot._fullLayout.xaxis.range = range;
      handlers.forEach((h) => h({ "xaxis.range[0]": "x" }));
    });
    console.log(JSON.stringify(patches.map((p) => p["xaxis.ticktext"])));
    """
)


def _follow(ranges: list[list[str]], reach: list[str] | None = None) -> list[list[str]]:
    """The tick texts a page writes on a Helsinki x axis, for each range
    plotly gives it in turn (UTC times); *reach*, the first and last
    instant the marks reach, as the renderer gives them."""
    meta: dict[str, object] = {"mascope_time_axes": {"xaxis": "Europe/Helsinki"}}
    if reach is not None:
        meta["mascope_time_reach"] = {
            "xaxis": [pd.Timestamp(t, tz="UTC").value // 10**6 for t in reach]
        }
    done = subprocess.run(
        [
            "node",
            "-e",
            _FOLLOW,
            str(Path(common.__file__).with_name("time_ticks.js")),
            json.dumps({"meta": meta, "ranges": ranges}),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(done.stdout)


_NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")


@_NEEDS_NODE
def test_a_page_names_the_days_again_as_the_reader_zooms_and_pans():
    first, panned, late, weeks = _follow(
        [
            ["2026-10-10 07:00", "2026-10-10 10:00"],
            # Across midnight in Helsinki (21:00 UTC).
            ["2026-10-10 19:00", "2026-10-11 01:00"],
            # Still Oct 10 in UTC, but Oct 11 in Helsinki: the axis' zone.
            ["2026-10-10 21:30", "2026-10-10 23:00"],
            # Weeks, whose ticks start after the first day and end before
            # the last.
            ["2026-10-03 07:00", "2026-10-30 07:00"],
        ]
    )
    assert first[0] == "10:00<br>Oct 10, 2026"
    assert "<br>" not in "".join(first[1:])
    assert panned[0].endswith("<br>Oct 10 - 11, 2026")
    assert "<br>" not in "".join(panned[1:])
    assert late[0].endswith("<br>Oct 11, 2026")
    assert weeks[0].endswith("<br>Oct 3 - 30, 2026")


@_NEEDS_NODE
def test_a_page_names_only_the_days_its_marks_reach():
    """plotly pads an autorange beyond the marks: a series from midnight
    in Helsinki starts its range on the evening before. The page names
    the days of the marks in view, as render.plotly does, those of the
    ticks beyond them when the reader zooms out or pans past an end, and
    the whole range once the reader pans off them."""
    t = pd.date_range("2026-10-10", periods=12, freq="1h", tz="Europe/Helsinki")
    fig = Figure(
        "m",
        "M",
        data=pd.DataFrame({"t": t, "v": np.arange(12.0)}),
        panels=[
            Panel("series", encodings={"x": "t", "y": "v"}, options={"markers": True})
        ],
    )
    plotted = render.plotly(fig)
    assert plotted.layout.xaxis.ticktext[0].endswith("<br>Oct 10, 2026")
    reach = ["2026-10-09 21:00", "2026-10-10 08:00"]
    assert plotted.layout.meta["mascope_time_reach"] == {
        "xaxis": [pd.Timestamp(r, tz="UTC").value // 10**6 for r in reach]
    }
    loaded, zoomed, before, after, off = _follow(
        [
            # The padded autorange: 23:20 on Oct 9 in Helsinki.
            ["2026-10-09 20:20", "2026-10-10 08:39"],
            ["2026-10-10 02:00", "2026-10-10 05:00"],
            # Past the first mark: 18:00 on Oct 9 to 05:00 in Helsinki.
            ["2026-10-09 15:00", "2026-10-10 02:00"],
            # Past the last mark: 06:00 to 03:00 on Oct 11 in Helsinki.
            ["2026-10-10 03:00", "2026-10-11 00:00"],
            # Panned a day on, off the marks.
            ["2026-10-11 07:00", "2026-10-11 10:00"],
        ],
        reach,
    )
    assert loaded[0].endswith("<br>Oct 10, 2026")
    assert zoomed[0].endswith("<br>Oct 10, 2026")
    assert before[0] == "18:00<br>Oct 9 - 10, 2026"
    assert after[0].endswith("<br>Oct 10 - 11, 2026")
    assert off[0].endswith("<br>Oct 11, 2026")


# --- groups, colours, labels ------------------------------------------------------------


def test_a_group_keeps_its_colour_in_every_panel_and_on_both_backends():
    fig = specs.everything()
    colours = common.colours(fig, theme.LIGHT)
    assert colours.groups["ion:1"] == theme.LIGHT.categorical[0]
    assert colours.groups["formula:C3H4O4|[M+I]-"] == theme.LIGHT.categorical[1]
    assert colours.name("ion:1") == "Malonic acid"
    drawn = render.matplotlib(fig)
    legend = drawn.legends[0]
    handles = dict(
        zip([t.get_text() for t in legend.get_texts()], legend.legend_handles)
    )
    from matplotlib.colors import to_hex

    assert to_hex(handles["Malonic acid"].get_color()) == theme.LIGHT.categorical[0]
    plotted = render.plotly(fig)
    named = {t.name: t for t in plotted.data if getattr(t, "showlegend", None)}
    assert named["Malonic acid"].line.color == theme.LIGHT.categorical[0]
    box = next(t for t in plotted.data if t.type == "box" and t.name == "Malonic acid")
    assert box.line.color == theme.LIGHT.categorical[0]


def test_a_group_is_one_legend_entry_on_both_backends():
    """One entry per group across the panels, under the group's display
    name, then one per mark, gap style, size and hollow style."""
    fig = specs.everything()
    plotted = render.plotly(fig)
    shown = [t.name for t in plotted.data if getattr(t, "showlegend", None)]
    assert shown == [
        "Malonic acid",
        "C3H4O4 $I$ &lt;b&gt;",
        "acquired, in no batch",
        "no samples",
        "50000",
        "10000",
        "assigned",
        "candidate",
        "fewer than 10 samples",
    ]
    malonic = [t for t in plotted.data if getattr(t, "legendgroup", None) == "ion:1"]
    assert {t.type for t in malonic} >= {"scatter", "box"}
    legend = render.matplotlib(fig).legends[0]
    assert [t.get_text() for t in legend.get_texts()] == [
        "Malonic acid",
        "C3H4O4 \\$I\\$ <b>",
        "acquired, in no batch",
        "no samples",
        "Median intensity",
        "50000",
        "10000",
        "assigned",
        "candidate",
        "fewer than 10 samples",
    ]


def test_stacked_bars_sit_on_the_group_before_on_both_backends():
    fig = specs.bars()
    plotted = render.plotly(fig)
    stacked = [t for t in plotted.data if t.type == "bar" and t.xaxis == "x2"]
    assert list(stacked[0].base) == [0.0, 0.0, 0.0]
    assert list(stacked[1].base) == list(stacked[0].y)
    drawn = render.matplotlib(fig)
    ax = [a for a in drawn.axes if a.get_label() != "<colorbar>"][1]
    bottoms = sorted(
        (round(c.get_x(), 6), c.get_y(), c.get_height())
        for c in ax.patches
        if isinstance(c, Rectangle)
    )
    # Each day's candidate bar starts where its assigned bar ends.
    for day in range(3):
        assigned, candidate = (b for b in bottoms if abs(b[0] + 0.4 - day) < 1e-6)
        first, second = sorted([assigned, candidate], key=lambda b: b[1])
        assert second[1] == pytest.approx(first[2])


def test_a_panel_draws_only_the_rows_where_keeps():
    fig = specs.sticks()
    frame = fig.frame(fig.panels[1])
    assert set(frame["part"]) == {"difference"} and len(frame) == 8
    assert list(frame.index) == list(range(8))
    assert fig.panels[1].columns() == ["mz", "intensity", "formula", "only"]


def test_a_colours_option_names_a_groups_colour_by_token():
    fig = specs.scatter()
    for name in theme.THEMES:
        palette = theme.get(name)
        colours = common.colours(fig, palette)
        assert colours.groups["CHOS"] == palette.warning
        entries = {t.name: t for t in render.plotly(fig, theme=name).data if t.name}
        assert entries["CHOS"].marker.color == palette.warning


def test_top_n_labels_the_largest_on_both_backends():
    fig = specs.scatter()
    labelled = common.labelled(fig, fig.panels[0])
    assert list(labelled["text"]) == ["C6HxOy", "C10HxOy", "C4HxOy"]
    ax = render.matplotlib(fig).axes[0]
    assert {t.get_text() for t in ax.texts} >= {"C6HxOy", "C10HxOy", "C4HxOy"}
    plotted = render.plotly(fig)
    texts = next(t for t in plotted.data if t.mode == "text")
    assert list(texts.text) == ["C6HxOy", "C10HxOy", "C4HxOy"]
    sticks = specs.sticks()
    assert list(common.labelled(sticks, sticks.panels[0])["text"]) == [
        "m126",
        "m62",
        "m190",
        "m97",
    ]
    # A difference spectrum's tallest are the largest either way from zero.
    assert list(common.labelled(sticks, sticks.panels[1])["text"]) == [
        "m126",
        "m190",
        "m62",
    ]


def test_names_are_drawn_as_written_on_both_backends():
    """A name is data: plotly gets it HTML-escaped, matplotlib with its
    dollar signs escaped, so neither reads it as markup or mathtext."""
    fig = Figure(
        "names",
        "a $\\notacommand$ title <i>",
        "<a href='x'>link</a> & more",
        panels=[
            Panel(
                "series",
                encodings={"x": "x", "y": "y", "group": "who"},
                options={"rules": [{"at": 1.0, "label": "$\\bad$"}]},
            )
        ],
        data=pd.DataFrame(
            {"x": [0.0, 1.0, 2.0], "y": [1.0, 2.0, 3.0], "who": "<b>$x$"}
        ),
    )
    texts = _texts(render.matplotlib(fig))
    assert "a \\$\\notacommand\\$ title <i>" in texts
    assert _png(fig).startswith(b"\x89PNG")
    plotted = render.plotly(fig)
    assert "a $\\notacommand$ title &lt;i&gt;" in plotted.layout.title.text
    assert "&lt;a href='x'&gt;link&lt;/a&gt; &amp; more" in plotted.layout.title.text
    assert plotted.data[0].name == "&lt;b&gt;$x$"


# --- the theme -------------------------------------------------------------------------------


@pytest.mark.parametrize("name", theme.THEMES)
def test_the_palettes_pass_the_contrast_check(name):
    palette = theme.get(name)
    assert theme.check(palette) == []
    for colour in palette.categorical:
        for ground in palette.grounds:
            assert theme.contrast(colour, ground) >= theme.GRAPHIC_CONTRAST


def test_the_contrast_check_finds_a_colour_that_misses():
    """The app's own Series 4 green reads 1.8:1 on the light ground: the
    check says so, which is why light darkens it."""
    from dataclasses import replace

    green = "#a6c33c"
    failing = replace(
        theme.LIGHT,
        categorical=(*theme.LIGHT.categorical[:3], green, *theme.LIGHT.categorical[4:]),
    )
    problems = theme.check(failing)
    assert problems and all("categorical 4" in p for p in problems)
    twin = replace(
        theme.DARK, categorical=(*theme.DARK.categorical, theme.DARK.categorical[0])
    )
    assert any("are 0.0 apart" in p for p in theme.check(twin))
    flat = replace(
        theme.LIGHT,
        sequential=theme.LIGHT.sequential[::-1][:3] + theme.LIGHT.sequential[3:],
    )
    assert any("monotonic" in p for p in theme.check(flat))


def test_the_first_five_are_the_apps_series_palette():
    """docs/dev/frontend_design_system.md, section 3: the accent, the info
    teal, then the guide's Series 3 to 5; light darkens Series 4."""
    assert theme.LIGHT.categorical[:3] == ("#a23f00", "#0b7e8e", "#8266ea")
    assert theme.DARK.categorical[:5] == (
        "#dd743b",
        "#16b0c4",
        "#8266ea",
        "#a6c33c",
        "#c93a82",
    )
    assert theme.LIGHT.categorical[4] == "#c93a82"


def test_the_renderers_draw_in_the_themes_values():
    for name in theme.THEMES:
        palette = theme.get(name)
        plotted = render.plotly(specs.series(), theme=name)
        assert plotted.layout.plot_bgcolor == palette.plot
        assert plotted.layout.font.color == palette.text
        assert list(plotted.layout.colorway) == list(palette.categorical)
        drawn = render.matplotlib(specs.series(), theme=name)
        from matplotlib.colors import to_hex

        assert to_hex(drawn.get_facecolor()) == palette.paper
        assert to_hex(drawn.axes[0].get_facecolor()) == palette.plot


# --- determinism and the document ---------------------------------------------------------------

_SAVE = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {tests!r})
    from fixtures import specs
    from mascope_viz import render
    for name in ("png", "svg", "pdf", "html"):
        render.save(specs.everything(), {out!r} + "/everything." + name, theme="dark")
    """
)


def test_a_saved_figure_is_the_same_bytes_on_every_run(tmp_path):
    env = dict(os.environ, SOURCE_DATE_EPOCH="1767225600", PYTHONHASHSEED="random")
    outputs = []
    for run in ("one", "two"):
        out = tmp_path / run
        out.mkdir()
        script = _SAVE.format(tests=str(TESTS), out=str(out))
        subprocess.run([sys.executable, "-c", script], check=True, env=env)
        outputs.append(out)
    for name in ("png", "svg", "pdf", "html"):
        first = (outputs[0] / f"everything.{name}").read_bytes()
        assert first == (outputs[1] / f"everything.{name}").read_bytes(), name


@pytest.mark.parametrize("name", ALL)
def test_a_spec_round_trips_through_json_and_renders_the_same(name):
    fig = _figure(name)
    document = fig.to_json()
    parsed = Figure.from_json(document)
    assert parsed.to_json() == document
    pd.testing.assert_frame_equal(parsed.data, fig.data, check_exact=True)
    assert parsed.data.dtypes.to_dict() == fig.data.dtypes.to_dict()
    assert _png(parsed) == _png(fig)
    assert render.plotly(parsed).to_json() == render.plotly(fig).to_json()


def test_the_document_says_what_each_panel_draws():
    document = json.loads(specs.series().to_json())
    assert document["figure_spec_version"] == FIGURE_SPEC_VERSION == 1
    panel = document["panels"][0]
    assert panel["primitive"] == "series"
    assert panel["encodings"] == {
        "x": "t",
        "y": "value",
        "group": "key",
        "name": "name",
        "lo": "lo",
        "hi": "hi",
    }
    assert panel["axes"]["y"] == {
        "label": "Intensity (counts)",
        "scale": "log",
        "range": None,
    }
    assert panel["options"]["mode"] == "marks"
    assert panel["options"]["spans"][0] == {
        "start": "2026-07-01T06:00:00+03:00",
        "end": "2026-07-01T10:00:00+03:00",
        "label": "Episode 1",
        "kind": "event",
    }
    columns = {c["name"]: c for c in document["data"]["columns"]}
    assert columns["t"]["type"] == "time" and columns["t"]["tz"] == specs.ZONE
    assert columns["t"]["values"][0] == "2026-07-01T00:00:00+03:00"
    assert columns["key"]["type"] == "category"
    assert columns["key"]["categories"] == specs.KEYS
    assert columns["value"]["values"][20] is None
    assert columns["n"]["type"] == "integer"
    colours = json.loads(specs.scatter().to_json())["panels"][1]["options"]["colours"]
    assert colours == {"CHOS": "warning"}


def test_every_column_type_round_trips():
    data = pd.DataFrame(
        {
            "utc": pd.to_datetime(["2026-07-01T00:00:00.000000001Z", None], utc=True),
            "naive": pd.to_datetime(["2026-07-01T12:00", "2026-07-02T12:00"]),
            "float": [1.5, np.nan],
            "inf": [np.inf, -1.0],
            "int": np.array([1, 2], dtype="int64"),
            "nullable": pd.array([1, None], dtype="Int64"),
            "flag": [True, False],
            "maybe": pd.array([True, None], dtype="boolean"),
            "objects": pd.Series([True, None], dtype=object),
            "text": ["a", None],
            "cat": pd.Categorical(["b", None], categories=["b", "a"], ordered=True),
        }
    )
    fig = Figure(
        "types",
        "Types",
        panels=[Panel("table", encodings={"columns": list(data.columns)})],
        data=data,
    )
    assert np.isnan(fig.data.loc[0, "inf"])
    assert str(fig.data["objects"].dtype) == "boolean"
    parsed = Figure.from_json(fig.to_json())
    pd.testing.assert_frame_equal(parsed.data, fig.data, check_exact=True)
    assert parsed.data["utc"].iloc[0].nanosecond == 1
    assert list(parsed.data["cat"].cat.categories) == ["b", "a"]
    assert parsed.data["cat"].cat.ordered


def test_the_summary_is_plain_json():
    fig = Figure(
        "s",
        "S",
        panels=[Panel("table", encodings={"columns": ["a"]})],
        summary={
            "n": np.int64(3),
            "median": np.float64(1.5),
            "missing": np.nan,
            "at": pd.Timestamp("2026-07-01", tz="UTC"),
            "keys": ("a", "b"),
        },
        data=pd.DataFrame({"a": [1]}),
    )
    assert fig.summary == {
        "n": 3,
        "median": 1.5,
        "missing": None,
        "at": "2026-07-01T00:00:00+00:00",
        "keys": ["a", "b"],
    }
    assert json.loads(fig.to_json())["summary"] == fig.summary


# --- the import boundary --------------------------------------------------------------------------

_WITHOUT_RENDERERS = textwrap.dedent(
    """
    import sys

    class Absent:
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in ("matplotlib", "plotly"):
                raise ModuleNotFoundError(f"No module named {{name!r}}")
            return None

    sys.meta_path.insert(0, Absent())
    sys.path.insert(0, {tests!r})
    import mascope_viz.data, mascope_viz.charts
    from fixtures import specs
    document = specs.everything().to_json()
    assert mascope_viz.charts.Figure.from_json(document).to_json() == document
    import mascope_viz.render
    assert mascope_viz.render.theme.check("dark") == []
    try:
        mascope_viz.render.plotly(specs.series())
    except ModuleNotFoundError as e:
        assert "plotly" in str(e)
    else:
        raise AssertionError("drew without plotly")
    loaded = sorted(n for n in sys.modules if n.split(".")[0] in ("matplotlib", "plotly"))
    assert not loaded, loaded
    print("ok")
    """
)


def test_the_data_layer_and_the_charts_import_without_the_renderers():
    """The server imports mascope_viz.data and mascope_viz.charts, never the
    renderers (docs/dev/visual_digest.md, section 2.8): both import, and
    build and read a spec, with matplotlib and plotly absent."""
    result = subprocess.run(
        [sys.executable, "-c", _WITHOUT_RENDERERS.format(tests=str(TESTS))],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


#: Drawing with each renderer missing, as an install without the render
#: extra has them, and the error saying how to install them.
_DRAWN_WITHOUT_RENDERERS = textwrap.dedent(
    """
    import sys, tempfile, pathlib
    sys.modules["matplotlib"] = None
    sys.modules["plotly"] = None
    sys.path.insert(0, {tests!r})
    from fixtures import specs
    import mascope_viz.render as render
    out = pathlib.Path(tempfile.mkdtemp())
    draws = (
        lambda: render.plotly(specs.series()),
        lambda: render.matplotlib(specs.series()),
        lambda: render.save(specs.series(), out / "figure.png"),
        lambda: render.save(specs.series(), out / "figure.html"),
    )
    for draw in draws:
        try:
            draw()
        except ModuleNotFoundError as e:
            assert 'pip install "mascope_viz[render]"' in str(e), str(e)
        else:
            raise AssertionError("drew without the renderers")
    print("ok")
    """
)


def test_drawing_without_the_renderers_names_their_extra():
    """matplotlib and plotly are the render extra: the package installs
    without them, and drawing then says how to install them."""
    result = subprocess.run(
        [sys.executable, "-c", _DRAWN_WITHOUT_RENDERERS.format(tests=str(TESTS))],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_the_render_functions_keep_their_names_after_the_modules_import():
    import mascope_viz.render.mpl  # noqa: F401
    import mascope_viz.render.plotly  # noqa: F401

    assert callable(render.plotly) and callable(render.matplotlib)
    assert render.plotly(specs.box()).layout.boxmode == "overlay"


# --- save -----------------------------------------------------------------------------------------


def test_save_writes_by_extension(tmp_path):
    fig = specs.series()
    assert render.save(fig, tmp_path / "a.png").read_bytes().startswith(b"\x89PNG")
    assert b"<svg" in render.save(fig, tmp_path / "a.svg").read_bytes()[:400]
    assert render.save(fig, tmp_path / "a.pdf").read_bytes().startswith(b"%PDF")
    page = render.save(fig, tmp_path / "a.html").read_text(encoding="utf-8")
    assert 'id="figure-species_series"' in page and "Plotly.newPlot" in page
    assert 'src="https://cdn.plot.ly/' not in page
    saved = render.save(fig, tmp_path / "b.html", plotlyjs="cdn")
    small = saved.read_text(encoding="utf-8")
    assert 'src="https://cdn.plot.ly/' in small and len(small) < len(page) / 10
    (tmp_path / "c").mkdir()
    saved = render.save(fig, tmp_path / "c" / "c.html", plotlyjs="directory")
    beside = saved.read_text(encoding="utf-8")
    assert '<script charset="utf-8" src="plotly.min.js"></script>' in beside
    assert len(beside) < len(page) / 10
    assert (tmp_path / "c" / "plotly.min.js").stat().st_size > len(page) / 2
    with pytest.raises(ValueError, match="none of inline, cdn, directory"):
        render.save(fig, tmp_path / "d.html", plotlyjs="local")
    document = render.save(fig, tmp_path / "a.json").read_text()
    assert Figure.from_json(document).to_json() == fig.to_json()
    with pytest.raises(ValueError, match="the formats are"):
        render.save(fig, tmp_path / "a.jpg")


# --- the raster mode, notes, tables ------------------------------------------------------------------


def test_the_raster_mode_falls_back_to_marks_and_says_so():
    fig = specs.heatmap()
    assert fig.panels[0].options["mode"] == "raster"
    assert common.drawn_mode(fig.panels[0]) == "marks"
    note = common.RASTER_NOTE.format(where="Panel 1 (Time by m/z)")
    assert common.notes(fig) == [note]
    drawn = render.matplotlib(fig)
    assert any(isinstance(c, QuadMesh) for c in drawn.axes[0].get_children())
    assert any("asks to be rasterised" in t for t in _texts(drawn))
    plotted = render.plotly(fig)
    assert plotted.data[0].type == "heatmap"
    assert any("asks to be rasterised" in a.text for a in plotted.layout.annotations)


def test_a_table_formats_its_columns_and_shows_max_rows():
    fig = specs.table()
    table = common.table(fig, fig.panels[0])
    assert table.headers == ["name", "Median", "Last / first", "n", "First seen", "new"]
    assert table.rows[0] == [
        "Malonic acid",
        "1.23e+04",
        "150%",
        "120",
        "2026-07-01 08:00",
        "no",
    ]
    assert table.rows[3][1] == ""
    assert len(table.rows) == 4 and table.total == 6
    assert "Panel 1 shows the first 4 of 6 rows." in common.notes(fig)
    cells = render.plotly(fig).data[0].cells.values
    assert list(cells[0]) == [
        "Malonic acid",
        "C3H4O4 $I$ &lt;b&gt;",
        "Nitrate",
        "Iodide",
    ]


def test_the_colour_scales_match_on_both_backends():
    fig = specs.heatmap()
    plotted = render.plotly(fig)
    spectrogram, weekly = (
        t for t in plotted.data if t.type == "heatmap" and t.showscale
    )
    scale = common.colour_scale(
        common.grid(fig, fig.panels[0]).values.ravel(), fig.panels[0], theme.LIGHT
    )
    assert spectrogram.zmin == pytest.approx(scale.low)
    assert list(spectrogram.colorbar.ticktext) == [text for _, text in scale.ticks]
    # The diverging scale stands evenly around its centre.
    assert weekly.zmin == pytest.approx(-weekly.zmax)
    meshes = [
        c
        for ax in render.matplotlib(fig).axes
        if ax.get_label() != "<colorbar>"
        for c in ax.get_children()
        if isinstance(c, QuadMesh) and c.get_cmap().name == "mascope_viz"
    ]
    assert len(meshes) == 2
    assert meshes[0].norm.vmin == pytest.approx(scale.low)
    assert meshes[1].norm.vmin == pytest.approx(-meshes[1].norm.vmax)


# --- the spec refuses what it cannot draw --------------------------------------------------------------


def _table_data() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "t": pd.date_range("2026-07-01", periods=3, freq="1h", tz="UTC"),
            "x": [1.0, 2.0, 3.0],
            "label": ["a", "b", "c"],
        }
    )


@pytest.mark.parametrize(
    "panel, message",
    [
        (dict(primitive="pie"), "is none of series"),
        (dict(primitive="series", encodings={"x": "t"}), "needs the encoding y"),
        (dict(primitive="series", encodings={"x": "t", "y": "nope"}), "does not have"),
        (
            dict(primitive="scatter", encodings={"x": "t", "y": "x"}),
            "draws a number column; 't' is time",
        ),
        (
            dict(primitive="series", encodings={"x": "t", "y": "x", "colour": "x"}),
            "takes no encoding colour",
        ),
        (
            dict(
                primitive="series",
                encodings={"x": "t", "y": "x"},
                options={"wobble": 1},
            ),
            "takes no option wobble",
        ),
        (
            dict(
                primitive="series",
                encodings={"x": "t", "y": "x"},
                options={"colours": {"a": "#ff0000"}},
            ),
            "is no colour token",
        ),
        (
            dict(
                primitive="series",
                encodings={"x": "t", "y": "x"},
                options={"mode": "pixels"},
            ),
            "is none of marks, raster",
        ),
        (
            dict(
                primitive="sticks",
                encodings={"x": "x", "y": "x"},
                axes={"y": {"scale": "log"}},
            ),
            "rise from zero",
        ),
        (
            dict(
                primitive="series",
                encodings={"x": "t", "y": "x"},
                axes={"x": {"range": (0, 1)}},
            ),
            "is time",
        ),
        (
            dict(
                primitive="series", encodings={"x": "t", "y": "x"}, where={"t": "2026"}
            ),
            "'t' is time",
        ),
        (
            dict(primitive="series", encodings={"x": "t", "y": "x", "lo": "x"}),
            "lo and hi come together",
        ),
        (
            dict(
                primitive="series",
                encodings={"x": "t", "y": ["x", "x"], "group": "label"},
            ),
            "a list of y",
        ),
        (
            dict(
                primitive="series",
                encodings={"x": "t", "y": "x"},
                options={"spans": [{"start": "2026-07-02", "end": "2026-07-01"}]},
            ),
            "not before its end",
        ),
        (
            dict(
                primitive="table",
                encodings={"columns": ["x"]},
                options={"formats": {"x": "%Y"}},
            ),
            "not a number format",
        ),
        (
            dict(
                primitive="bars",
                encodings={"x": "label", "y": "x", "lo": "x", "hi": "x"},
                options={"stack": True},
            ),
            "stacked bars",
        ),
    ],
)
def test_the_spec_refuses_what_it_cannot_draw(panel, message):
    with pytest.raises((ValueError, TypeError), match=message):
        Figure("bad", "Bad", panels=[Panel(**panel)], data=_table_data())


def test_panels_share_their_x_axis_on_both_backends():
    fig = specs.sticks()
    assert fig.share_x is True
    first, second = (
        ax for ax in render.matplotlib(fig).axes if ax.get_label() != "<colorbar>"
    )
    assert first.get_shared_x_axes().joined(first, second)
    plotted = render.plotly(fig)
    assert plotted.layout.xaxis.matches == "x2" or plotted.layout.xaxis2.matches == "x"
    with pytest.raises(ValueError, match="share_x='yes' is not true or false"):
        Figure("s", "S", panels=fig.panels, data=fig.data, share_x="yes")


def test_a_document_of_a_later_version_is_refused():
    document = json.loads(specs.box().to_json())
    document["figure_spec_version"] = FIGURE_SPEC_VERSION + 1
    with pytest.raises(ValueError, match="Upgrade mascope_viz"):
        Figure.from_dict(document)
    del document["figure_spec_version"]
    with pytest.raises(ValueError, match="not a figure spec"):
        Figure.from_dict(document)
    document = json.loads(specs.box().to_json())
    document["panels"][0]["escape_hatch"] = {"plotly": {"marker": "x"}}
    with pytest.raises(ValueError, match="has no field escape_hatch"):
        Figure.from_dict(document)
    document = json.loads(specs.box().to_json())
    document["data"]["columns"][0]["values"].append("W31")
    with pytest.raises(ValueError, match="the data has 8 rows"):
        Figure.from_dict(document)


def test_span_times_are_read_in_the_axis_zone():
    fig = Figure(
        "zone",
        "Zone",
        panels=[
            Panel(
                "series",
                encodings={"x": "t", "y": "x"},
                options={
                    "spans": [
                        {"start": "2026-07-01T00:30:00Z", "end": "2026-07-01 05:00"}
                    ]
                },
            )
        ],
        data=_table_data().assign(t=lambda f: f["t"].dt.tz_convert(specs.ZONE)),
    )
    span = fig.panels[0].options["spans"][0]
    assert span["start"].isoformat() == "2026-07-01T03:30:00+03:00"
    assert span["end"].isoformat() == "2026-07-01T05:00:00+03:00"


# --- the owner's notes of 2026-11-21: the reagent sum and the tier-1 charts -----------


def _subtitle_text(drawn):
    """The matplotlib figure's subtitle: the header text drawn in the
    muted colour."""
    from matplotlib.colors import to_hex

    muted = {theme.LIGHT.muted, theme.DARK.muted}
    return next(
        t for t in drawn.texts if t.get_text() and to_hex(t.get_color()) in muted
    )


def test_a_reagent_sum_round_trips_and_draws_on_both_backends():
    """The note's suggested check: a list for normalise, a three-member
    name, a '+'-joined key and two panels of different y scale round-trip
    through JSON and draw on both backends, the subtitle whole in each."""
    fig = specs.reagent_sum()
    document = json.loads(fig.to_json())
    assert document["context"]["normalise"] == specs.REAGENTS
    assert document["context"]["normalise_name"] == specs.SUM_NAME
    assert specs.SUM_KEY in document["data"]["columns"][1]["categories"]
    assert [p["axes"]["y"]["scale"] for p in document["panels"]] == ["linear", "log"]
    parsed = Figure.from_json(fig.to_json())
    assert parsed == fig
    assert _png(parsed) == _png(fig)
    assert render.plotly(parsed).to_json() == render.plotly(fig).to_json()
    assert specs.SUM_NAME in fig.subtitle

    drawn = render.matplotlib(fig)
    text = _subtitle_text(drawn)
    lines = text.get_text().split("\n")
    assert len(lines) > 1
    assert " ".join(lines) == fig.subtitle
    # Measured where the layout puts things, as a save would.
    drawn.draw_without_rendering()
    renderer = drawn._get_renderer()
    box = text.get_window_extent(renderer)
    legend = drawn.legends[0].get_window_extent(renderer)
    assert box.x1 < legend.x0, "the subtitle runs under the legend"
    assert box.x1 <= drawn.bbox.x1
    # The layout leaves the subtitle its room: it ends above every panel,
    # in a figure as tall as its header of that many lines makes it.
    tops = [ax.get_tightbbox(renderer).y1 for ax in drawn.axes]
    assert box.y0 > max(tops)
    total = common.arrange(fig, theme.LIGHT, subtitle=len(lines)).total
    assert drawn.get_size_inches()[1] * 96 == pytest.approx(total)
    assert len(lines) > len(common.subtitle_lines(fig, theme.LIGHT))
    axes = [ax for ax in drawn.axes if ax.get_label() != "<colorbar>"]
    assert ax_scales(axes) == ["linear", "log"]

    plotted = render.plotly(fig)
    title = plotted.layout.title.text
    parts = [
        part.split(">", 1)[1].rsplit("</span>", 1)[0]
        for part in title.split("<br>")[1:]
    ]
    assert len(parts) > 1
    assert " ".join(parts) == fig.subtitle.replace("<", "&lt;").replace(">", "&gt;")
    chars = int(
        (theme.LIGHT.layout.width - common.TEXT_MARGINS)
        / (theme.LIGHT.type.subtitle * common.CHAR_WIDTH)
    )
    assert all(len(part) <= chars for part in parts)
    assert plotted.layout.yaxis.type is None and plotted.layout.yaxis2.type == "log"
    assert plotted.layout.xaxis.matches == "x2" or plotted.layout.xaxis2.matches == "x"


def ax_scales(axes) -> list[str]:
    return [ax.get_yscale() for ax in axes]


def test_a_long_subtitle_grows_the_header_on_both_backends():
    short = specs.reagent_sum()
    short.subtitle = "one line"
    fig = specs.reagent_sum()
    lines = len(common.subtitle_lines(fig, theme.LIGHT))
    assert lines >= 2
    grown = (lines - 1) * theme.LIGHT.type.subtitle * common.LINE_HEIGHT
    assert common.arrange(fig, theme.LIGHT).header == pytest.approx(
        common.arrange(short, theme.LIGHT).header + grown
    )
    assert render.plotly(fig).layout.margin.t > render.plotly(short).layout.margin.t
    taller = render.matplotlib(fig).get_size_inches()[1]
    assert taller > render.matplotlib(short).get_size_inches()[1]
    # A word longer than a line is broken inside, never cut off.
    long = "x" * 300
    assert "".join(common.wrap(long, 13, theme.LIGHT)) == long


def test_a_legend_names_a_series_by_its_display_name_never_its_key():
    fig = specs.reagent_sum()
    legend = render.matplotlib(fig).legends[0]
    texts = [t.get_text() for t in legend.get_texts()]
    assert specs.SUM_NAME in texts
    assert not any(key in text for text in texts for key in specs.REAGENTS)
    plotted = render.plotly(fig)
    shown = {t.name: t for t in plotted.data if t.showlegend}
    assert shown[specs.SUM_NAME].legendgroup == specs.SUM_KEY
    assert not any(
        t.name and t.name.startswith(("ion:", "formula:")) for t in plotted.data
    )


def test_a_list_of_y_takes_its_names_from_the_option():
    data = pd.DataFrame({"t": [0.0, 1.0], "a": [1.0, 2.0], "b": [2.0, 1.0]})
    fig = Figure(
        "names",
        "Names",
        panels=[
            Panel(
                "series",
                encodings={"x": "t", "y": ["a", "b"]},
                options={"names": {"a": "First"}},
            )
        ],
        data=data,
    )
    legend = render.matplotlib(fig).legends[0]
    assert [t.get_text() for t in legend.get_texts()] == ["First", "b"]
    assert [t.name for t in render.plotly(fig).data if t.showlegend] == ["First", "b"]


def _categorical_figure() -> Figure:
    order = ["Mon", "Tue", "Wed"]
    days = pd.Categorical(["Wed", "Mon", "Tue"], categories=order, ordered=True)
    data = pd.DataFrame(
        {
            "day": days,
            "count": [3.0, 1.0, 2.0],
            "t": pd.date_range("2026-07-01", periods=3, freq="1h", tz="UTC"),
            "hour": [0, 1, 2],
        }
    )
    return Figure(
        "order",
        "Order",
        panels=[
            Panel("bars", encodings={"x": "day", "y": "count"}),
            Panel("strip", encodings={"x": "t", "y": "day"}),
            Panel("heatmap", encodings={"x": "hour", "y": "day", "value": "count"}),
        ],
        data=data,
    )


def test_the_renderers_draw_a_categoricals_values_in_their_order():
    fig = _categorical_figure()
    order = ["Mon", "Tue", "Wed"]
    assert common.places(fig, fig.panels[0], theme.LIGHT).categories == order
    assert common.strip(fig, fig.panels[1], theme.LIGHT).rows == order
    assert common.grid(fig, fig.panels[2]).ys == order
    bars, strip, heatmap = (
        ax for ax in render.matplotlib(fig).axes if ax.get_label() != "<colorbar>"
    )
    assert [t.get_text() for t in bars.get_xticklabels()] == order
    assert [t.get_text() for t in strip.get_yticklabels()] == order
    assert [t.get_text() for t in heatmap.get_yticklabels()] == order
    plotted = render.plotly(fig)
    assert list(plotted.layout.xaxis.ticktext) == order
    assert list(plotted.layout.yaxis2.categoryarray) == order
    assert list(plotted.layout.yaxis3.categoryarray) == order
    bar = next(t for t in plotted.data if t.type == "bar")
    # Wed, the frame's first row, stands third.
    assert list(bar.x) == [0.0, 1.0, 2.0] and list(bar.y) == [1.0, 2.0, 3.0]


def test_share_x_joins_every_plotted_panel_on_both_backends():
    fig = specs.reagent_sum()
    fig = Figure.from_dict({**fig.to_dict(), "columns": 2})
    first, second = (
        ax for ax in render.matplotlib(fig).axes if ax.get_label() != "<colorbar>"
    )
    assert first.get_shared_x_axes().joined(first, second)
    layout = render.plotly(fig).layout
    assert {layout.xaxis.matches, layout.xaxis2.matches} - {None} in ({"x"}, {"x2"})


# --- bugs of round 1 -----------------------------------------------------------------------


def test_a_float_count_formatted_d_draws_rounded():
    data = pd.DataFrame({"v": [1.0, 2.5, np.nan, 1234.0]})
    fig = Figure(
        "d",
        "D",
        panels=[
            Panel(
                "table",
                encodings={"columns": ["v", "v"]},
                options={"formats": {"v": ",d"}},
            )
        ],
        data=data,
    )
    table = common.table(fig, fig.panels[0])
    assert [row[0] for row in table.rows] == ["1", "2", "", "1,234"]
    assert list(render.plotly(fig).data[0].cells.values[0]) == ["1", "2", "", "1,234"]
    assert _png(fig).startswith(b"\x89PNG")


def test_an_interval_that_misses_the_bar_draws_the_same_on_both_backends():
    data = pd.DataFrame(
        {
            "x": ["a", "b", "c", "d"],
            "y": [1.0, 2.0, 1.0, 1.0],
            "lo": [1.5, 1.0, np.nan, 3.0],
            "hi": [2.0, 3.0, 2.0, 2.5],
        }
    )
    fig = Figure(
        "b",
        "B",
        panels=[Panel("bars", encodings={"x": "x", "y": "y", "lo": "lo", "hi": "hi"})],
        data=data,
    )
    spans = common.intervals(common.bars(fig, fig.panels[0], theme.LIGHT)[1])
    # c has no lo, so no interval; d's lo is above its hi.
    assert list(spans["middle"] - spans["half"]) == [1.5, 1.0, 2.5]
    assert list(spans["middle"] + spans["half"]) == [2.0, 3.0, 3.0]
    drawn = render.matplotlib(fig)
    segments = [
        sorted(y for _, y in segment)
        for c in drawn.axes[0].collections
        for segment in c.get_segments()
    ]
    assert segments == [[1.5, 2.0], [1.0, 3.0], [2.5, 3.0]]
    assert _png(fig).startswith(b"\x89PNG")
    error = next(t for t in render.plotly(fig).data if t.type == "scatter")
    ends = [(m - h, m + h) for m, h in zip(error.y, error.error_y.array, strict=True)]
    assert ends == [(1.5, 2.0), (1.0, 3.0), (2.5, 3.0)]
    assert error.error_y.symmetric is True


def test_a_bar_without_a_height_is_not_drawn():
    data = pd.DataFrame({"x": ["a", "b", "c"], "y": [1.0, np.nan, 3.0]})
    fig = Figure(
        "b", "B", panels=[Panel("bars", encodings={"x": "x", "y": "y"})], data=data
    )
    assert list(common.bars(fig, fig.panels[0], theme.LIGHT)[1]["category"]) == [
        "a",
        "c",
    ]
    assert list(render.plotly(fig).data[0].x) == [0.0, 2.0]
    assert len(render.matplotlib(fig).axes[0].patches) == 2


def test_whiskers_end_at_lo_and_hi_on_both_backends():
    fig = specs.box()
    place, boxes = common.boxes(fig, fig.panels[0], theme.LIGHT)
    ends = sorted(boxes["lo"]) + sorted(boxes["hi"])
    ax = render.matplotlib(fig).axes[0]
    whiskers = [
        line.get_ydata()
        for line in ax.get_lines()
        if len(line.get_ydata()) == 2 and line.get_ydata()[0] != line.get_ydata()[1]
    ]
    drawn = sorted(y[1] for y in whiskers if y[1] < y[0]) + sorted(
        y[1] for y in whiskers if y[1] > y[0]
    )
    assert drawn == pytest.approx(ends)
    traces = [t for t in render.plotly(fig).data if t.type == "box"]
    assert sorted(v for t in traces for v in t.lowerfence) == pytest.approx(
        sorted(boxes["lo"])
    )
    assert sorted(v for t in traces for v in t.upperfence) == pytest.approx(
        sorted(boxes["hi"])
    )


def test_a_box_with_few_samples_is_hollow_on_both_backends():
    from matplotlib.colors import to_rgba

    fig = specs.box()
    place, boxes = common.boxes(fig, fig.panels[0], theme.LIGHT)
    assert boxes["hollow"].tolist().count(True) == 1
    ax = render.matplotlib(fig).axes[0]
    fills = [
        to_rgba(c.get_facecolor())[3] for c in ax.patches if isinstance(c, PathPatch)
    ]
    assert fills.count(0.0) == 1 and len(fills) == 7
    plotted = render.plotly(fig)
    hollow = [
        t for t in plotted.data if t.type == "box" and t.fillcolor == "rgba(0,0,0,0)"
    ]
    assert len(hollow) == 1 and len(hollow[0].x) == 1
    assert hollow[0].showlegend is False
    shown = [t.name for t in plotted.data if t.showlegend]
    assert shown[-1] == "fewer than 10 samples"
    legend = render.matplotlib(fig).legends[0]
    assert legend.get_texts()[-1].get_text() == "fewer than 10 samples"


@pytest.mark.parametrize(
    "widest, slot, every",
    [
        # Level, they leave the gap: 96 + 4 fills a slot of 100
        (96.0, 100.0, None),
        (96.5, 100.0, 1),
        # Slanted, a 20 px line needs 20 / sin 45 = 28.3 px, and the gap
        (90.0, 32.3, 1),
        (90.0, 32.2, 2),
        (90.0, 10.0, 4),
    ],
)
def test_category_labels_slant_and_thin_to_fit_their_slots(widest, slot, every):
    from mascope_viz.render import mpl

    assert mpl.fitted(widest, 20.0, slot, 4.0) == every


def _labelled(labels: list[str], columns: int) -> Figure:
    """Bars of one value per category in *columns* panels."""
    data = pd.DataFrame(
        {"label": labels, "count": np.arange(len(labels), dtype=float) + 10}
    )
    panels = [
        Panel(
            "bars",
            axes={"y": {"label": "peaks"}},
            encodings={"x": "label", "y": "count"},
            title=f"panel {i}",
        )
        for i in range(columns)
    ]
    return Figure("labels", "Labels", panels=panels, data=data, columns=columns)


LONG = [f"a long category name {i:02d}" for i in range(5)]
TWO = ["a rather long category name one", "a rather long category name two"]


@pytest.mark.parametrize(
    "labels, columns, kept",
    [
        # Of different widths, the widest not first: slanted, every one
        (["a", *LONG], 3, ["a", *LONG]),
        # Two that overlap level: slanted, the first alone
        (TWO, 4, TWO[:1]),
    ],
)
def test_category_labels_fit_by_the_widest_from_two_labels_on(labels, columns, kept):
    """Labels of different widths fit by the widest, wherever it stands,
    and two labels are fitted as more are."""
    drawn = render.matplotlib(_labelled(labels, columns))

    assert label_clashes(drawn) == 0
    for ax in drawn.axes:
        shown = [t for t in ax.get_xticklabels() if t.get_text()]
        assert [t.get_text() for t in shown] == kept
        assert {t.get_rotation() for t in shown} == {45.0}


def test_category_labels_are_fitted_on_what_the_laid_out_figure_measures(
    monkeypatch,
):
    """Each panel's fit is asked of its widest and its tallest label, its
    width over its categories, and the gap in the figure's pixels: those
    measured on the same layout drawn without the fit."""
    from mascope_viz.render import mpl

    fig = _labelled(["a", "a long category name", "mid name"], 2)
    with monkeypatch.context() as patch:
        patch.setattr(
            mpl._Drawing, "_fit_categories", lambda self, d: d.draw_without_rendering()
        )
        bare = render.matplotlib(fig)
    asked: list[tuple[float, ...]] = []
    real = mpl.fitted
    monkeypatch.setattr(mpl, "fitted", lambda *a: asked.append(a) or real(*a))

    render.matplotlib(fig)

    gap = mpl.LABEL_GAP * theme.get("light").layout.scale
    # The gap in the figure's pixels is not the gap in CSS pixels
    assert gap != mpl.LABEL_GAP
    want = []
    for ax in bare.axes:
        boxes = [t.get_window_extent() for t in ax.get_xticklabels()]
        widest = max(box.width for box in boxes)
        # The first label is not the widest
        assert widest > boxes[0].width
        tallest = max(box.height for box in boxes)
        want.append((widest, tallest, ax.get_window_extent().width / 3, gap))
    assert len(asked) == len(want) == 2
    assert np.ravel(asked) == pytest.approx(np.ravel(want))


def test_a_heatmap_draws_a_gap_and_a_blank_cell_apart_on_both_backends():
    fig = specs.heatmap()
    # A gap cell is a gap whatever its value.
    fig.data.loc[fig.data["empty"], "intensity"] = 5.0
    fig = Figure.from_json(fig.to_json())
    cells = common.grid(fig, fig.panels[0])
    assert np.isnan(cells.values[cells.gaps]).all()
    gap_column = cells.gaps.any(axis=0)
    assert gap_column.sum() == 1 and cells.gaps[:, gap_column].all()
    blank = np.isnan(cells.values) & ~cells.gaps
    assert blank.sum() == 1
    ax = render.matplotlib(fig).axes[0]
    meshes = [c for c in ax.collections if isinstance(c, QuadMesh)]
    gap_mesh = next(m for m in meshes if m.get_cmap().name != "mascope_viz")
    drawn_gaps = ~np.ma.getmaskarray(gap_mesh.get_array()).reshape(cells.gaps.shape)
    assert (drawn_gaps == cells.gaps).all()
    plotted = render.plotly(fig)
    gap_trace = next(t for t in plotted.data if t.type == "heatmap" and not t.showscale)
    assert (np.array(gap_trace.z, dtype=float) == 1).sum() == cells.gaps.sum()
    assert "no samples" in [t.name for t in plotted.data if t.showlegend]


def test_sticks_by_sign_take_the_diverging_ends_on_both_backends():
    fig = specs.sticks()
    for name in theme.THEMES:
        palette = theme.get(name)
        sticks = common.sticks(
            fig, fig.panels[1], palette, common.colours(fig, palette)
        )
        up = sticks["y"] >= 0
        assert set(sticks.loc[up, "colour"]) == {palette.diverging[-1]}
        assert set(sticks.loc[~up, "colour"]) == {palette.diverging[0]}
        plotted = render.plotly(fig, theme=name)
        lines = [t for t in plotted.data if t.mode == "lines" and t.xaxis == "x2"]
        colours = {t.line.color: sum(v is not None for v in t.y) // 2 for t in lines}
        assert colours == {
            palette.diverging[-1]: int(up.sum()),
            palette.diverging[0]: int((~up).sum()),
        }
    from matplotlib.colors import to_hex

    light = common.sticks(
        fig, fig.panels[1], theme.LIGHT, common.colours(fig, theme.LIGHT)
    )
    ax = [a for a in render.matplotlib(fig).axes if a.get_label() != "<colorbar>"][1]
    drawn = [to_hex(c) for c in ax.collections[0].get_colors()]
    assert drawn == list(light["colour"])


def test_a_marked_stick_is_marked_at_its_tip_on_both_backends():
    fig = specs.sticks()
    tips = fig.frame(fig.panels[1]).query("only")[["mz", "intensity"]].to_numpy()
    ax = [a for a in render.matplotlib(fig).axes if a.get_label() != "<colorbar>"][1]
    marks = next(line for line in ax.get_lines() if line.get_marker() == "D")
    assert np.column_stack([marks.get_xdata(), marks.get_ydata()]) == pytest.approx(
        tips
    )
    plotted = render.plotly(fig)
    trace = next(t for t in plotted.data if t.mode == "markers" and t.name)
    assert trace.name == "only in one period" and trace.marker.symbol == "diamond"
    assert np.column_stack([trace.x, trace.y]) == pytest.approx(tips)


def test_a_markers_area_is_in_proportion_to_its_value():
    marks = theme.LIGHT.marks
    values = np.array([100.0, 25.0, 1.0, 0.0, np.nan, -3.0])
    sizes = common.sizes(values, theme.LIGHT)
    assert sizes[0] == marks.size_max
    assert sizes[1] == pytest.approx(marks.size_max / 2)
    # Too small to see, missing, zero or negative: the smallest size.
    assert list(sizes[2:]) == [marks.size_min] * 4
    legend = common.size_legend(np.array([80000.0, 3.0]), theme.LIGHT)
    assert [value for value, _ in legend] == [50000.0, 10000.0]
    assert legend[0][1] == pytest.approx(marks.size_max * np.sqrt(50000 / 80000))
    assert common.size_legend(np.array([np.nan, -1.0]), theme.LIGHT) == []


def test_scatter_draws_the_larger_behind_on_both_backends():
    fig = specs.scatter()
    points = common.points(
        fig, fig.panels[0], theme.LIGHT, common.colours(fig, theme.LIGHT)
    )
    diameters = points.points["diameter"].to_numpy()
    assert (np.diff(diameters) <= 0).all() and diameters[0] > diameters[-1]
    ax = render.matplotlib(fig).axes[0]
    drawn = ax.collections[0].get_sizes()
    assert (np.diff(drawn) <= 0).all()
    alphas = ax.collections[0].get_facecolors()[:, 3]
    assert alphas == pytest.approx([theme.LIGHT.marks.point_opacity] * len(alphas))
    trace = render.plotly(fig).data[0]
    assert list(trace.marker.size) == pytest.approx(list(diameters))
    assert all(
        c.endswith(f",{theme.LIGHT.marks.point_opacity})") for c in trace.marker.color
    )


def test_hollow_points_are_drawn_as_rings_on_both_backends():
    from matplotlib.colors import to_hex

    fig = specs.scatter()
    panel = fig.panels[1]
    points = common.points(fig, panel, theme.LIGHT, common.colours(fig, theme.LIGHT))
    hollow = points.points["hollow"].to_numpy()
    assert hollow.sum() == 3
    ax = [a for a in render.matplotlib(fig).axes if a.get_label() != "<colorbar>"][1]
    scatter = ax.collections[0]
    faces = scatter.get_facecolors()
    assert (faces[hollow][:, 3] == 0).all() and (faces[~hollow][:, 3] > 0).all()
    edges = [to_hex(e) for e in scatter.get_edgecolors()[hollow]]
    assert edges == list(points.points.loc[hollow, "colour"])
    rings = np.asarray(scatter.get_linewidths())
    assert (rings[hollow] > 0).all() and (rings[~hollow] == 0).all()
    trace = next(t for t in render.plotly(fig).data if t.xaxis == "x2")
    widths = np.array(trace.marker.line.width)
    assert (widths[hollow] > 0).all() and (widths[~hollow] == 0).all()
    assert [trace.marker.color[i] for i in np.flatnonzero(hollow)] == [
        "rgba(0,0,0,0)"
    ] * 3
    shown = [t.name for t in render.plotly(fig).data if t.showlegend]
    assert "candidate" in shown


def test_scatter_hover_names_the_point_and_its_group():
    fig = specs.scatter()
    trace = render.plotly(fig).data[0]
    labelled = common.points(
        fig, fig.panels[0], theme.LIGHT, common.colours(fig, theme.LIGHT)
    )
    assert list(trace.text) == list(labelled.points["text"])
    assert "C6HxOy" in trace.text and "x+y+text" == trace.hoverinfo
    second = next(
        t
        for t in render.plotly(fig).data
        if t.xaxis == "x2" and t.mode == "markers" and len(t.x) > 1
    )
    assert set(second.text) == {"CHO", "CHON", "CHOS"}


def test_a_strip_draws_no_cell_for_an_hour_without_samples():
    fig = specs.strip()
    strip = common.strip(fig, fig.panels[0], theme.LIGHT)
    samples = fig.frame(fig.panels[0])["samples"].to_numpy()
    drawn = strip.cells["colour"].notna().to_numpy()
    # The fixture's hours 10 to 13 have no samples in either row.
    assert (drawn == (samples > 0)).all() and (~drawn).sum() >= 8
    ax = render.matplotlib(fig).axes[0]
    cells = sum(
        len(c.get_paths()) for c in ax.collections if isinstance(c, PolyCollection)
    )
    assert cells == drawn.sum()
    bar = next(t for t in render.plotly(fig).data if t.type == "bar")
    assert len(bar.x) == drawn.sum()


def test_a_strips_rows_run_top_to_bottom_on_both_backends():
    fig = specs.strip()
    ax = render.matplotlib(fig).axes[0]
    bottom, top = ax.get_ylim()
    assert top < bottom
    assert ax.get_yticklabels()[0].get_text() == "negative / mode A"
    assert render.plotly(fig).layout.yaxis.autorange == "reversed"


def test_a_strip_cell_is_as_wide_as_the_smallest_step():
    times = pd.to_datetime(
        ["2026-07-01T00:00", "2026-07-01T03:00", "2026-07-01T03:30"], utc=True
    )
    fig = Figure(
        "w",
        "W",
        panels=[Panel("strip", encodings={"x": "t", "y": "row"})],
        data=pd.DataFrame({"t": times, "row": ["a", "a", "a"]}),
    )
    assert common.strip(fig, fig.panels[0], theme.LIGHT).width == pd.Timedelta("30min")


def test_a_colour_range_sets_the_scale_on_both_backends():
    fig = specs.heatmap()
    document = fig.to_dict()
    document["panels"][0]["axes"]["colour"]["range"] = [10.0, 1e5]
    document["panels"][1]["axes"]["colour"]["range"] = [-2.0, 2.0]
    fig = Figure.from_dict(document)
    plotted = render.plotly(fig)
    spectrogram, weekly = (
        t for t in plotted.data if t.type == "heatmap" and t.showscale
    )
    assert (spectrogram.zmin, spectrogram.zmax) == (1.0, 5.0)
    assert (weekly.zmin, weekly.zmax) == (-2.0, 2.0)
    meshes = [
        c
        for ax in render.matplotlib(fig).axes
        if ax.get_label() != "<colorbar>"
        for c in ax.get_children()
        if isinstance(c, QuadMesh) and c.get_cmap().name == "mascope_viz"
    ]
    assert [(m.norm.vmin, m.norm.vmax) for m in meshes] == [(1.0, 5.0), (-2.0, 2.0)]


def test_a_log_colour_scale_ticks_twice_and_five_times_its_powers_when_few():
    """Two powers of ten or more inside: the powers alone; fewer: 2 and 5
    times them too."""
    assert [text for _, text in common._log_ticks(0.0, 3.0)] == [
        "1",
        "10",
        "100",
        "1000",
    ]
    assert [text for _, text in common._log_ticks(1.0, 2.0)] == ["10", "100"]
    assert [text for _, text in common._log_ticks(1.0, 1.9)] == ["10", "20", "50"]
    assert [text for _, text in common._log_ticks(1.1, 1.9)] == ["20", "50"]


def test_a_top_point_without_a_label_is_passed_over():
    data = pd.DataFrame(
        {"x": [1.0, 2.0, 3.0], "y": [3.0, 2.0, 1.0], "who": [None, "b", "c"]}
    )
    fig = Figure(
        "l",
        "L",
        panels=[
            Panel(
                "scatter",
                encodings={"x": "x", "y": "y", "label": "who"},
                options={"top_n": 2},
            )
        ],
        data=data,
    )
    assert list(common.labelled(fig, fig.panels[0])["text"]) == ["b"]


# --- crowded labels (MAS-1127) ----------------------------------------------------------


def test_a_label_that_would_print_over_a_larger_marks_moves_out_then_drops():
    """Four sticks half an m/z apart at nearly one height: the tallest
    keeps its place, the next two move one and two lines up, the fourth
    is dropped. Three under the axis move down, and the far one stays."""
    fig = specs.crowded()
    places = common.label_places(fig, fig.panels[0], theme.LIGHT)
    labels = places.labels
    assert list(labels["text"]) == [
        "peak-1",
        "peak-2",
        "peak-3",
        "peak-4",
        "neg-1",
        "neg-2",
        "neg-3",
        "far",
    ]
    assert list(labels["line"]) == [0, 1, 2, common.DROPPED, 0, 1, 2, 0]
    assert list(labels["down"]) == [False] * 4 + [True] * 3 + [False]
    # The dropped mark is weaker than each whose label it met
    dropped = labels[labels["line"] == common.DROPPED]
    assert (dropped["y"].abs().max() < labels["y"].abs().iloc[:3]).all()
    points = common.label_places(fig, fig.panels[1], theme.LIGHT).labels
    assert list(points["line"]) == [0, 1, 2, 0]
    assert not points["down"].any()


def test_a_label_moves_out_from_its_mark_up_or_under_the_axis_down():
    assert common.label_shift(0, False, theme.LIGHT) == (common.LABEL_OFFSET, "bottom")
    # A stick under the axis keeps line 0 above its tip, as before
    assert common.label_shift(0, True, theme.LIGHT) == (common.LABEL_OFFSET, "bottom")
    line = theme.LIGHT.type.small * common.LINE_HEIGHT
    assert common.label_shift(2, False, theme.LIGHT) == pytest.approx(
        (common.LABEL_OFFSET + 2 * line, "bottom")
    )
    shift, edge = common.label_shift(1, True, theme.LIGHT)
    assert (shift, edge) == (-common.LABEL_OFFSET, "top")
    shift, edge = common.label_shift(2, True, theme.LIGHT)
    assert (shift, edge) == (pytest.approx(-common.LABEL_OFFSET - line), "top")


def test_crowded_labels_stand_on_the_same_lines_on_both_backends():
    fig = specs.crowded()
    drawn = render.matplotlib(fig)
    plotted = render.plotly(fig)
    for index in range(len(fig.panels)):
        lines = placed_lines(fig, index)
        assert max(line for _, line in lines) == common.LABEL_MOVES
        assert point_label_lines(drawn.axes[index]) == lines
        assert sorted(plotly_point_label_lines(plotted, index)) == sorted(lines)
    # Under the axis, a moved label hangs below its stick's tip
    ax = drawn.axes[0]
    moved = {t.get_text(): t for t in ax.texts}
    for name in ("neg-2", "neg-3"):
        assert moved[name].xyann[1] < 0
        assert moved[name].get_verticalalignment() == "top"
    notes = {a.text: a for a in plotted.layout.annotations}
    assert notes["neg-2"].yshift < 0 and notes["neg-2"].yanchor == "top"
    assert notes["peak-2"].yshift > 0 and notes["peak-2"].yanchor == "bottom"


def test_crowded_labels_neither_overlap_nor_are_cut_off():
    fig = specs.crowded()
    assert point_label_clashes(render.matplotlib(fig), fig) == (0, 0)
    # Each panel makes room for two more lines beyond its outermost mark,
    # and plotly takes the same range
    plotted = render.plotly(fig)
    for index, axis in enumerate(("yaxis", "yaxis2")):
        y_range = common.label_places(fig, fig.panels[index], theme.LIGHT).y_range
        assert tuple(plotted.layout[axis].range) == pytest.approx(y_range)
        assert render.matplotlib(fig).axes[index].get_ylim() == pytest.approx(y_range)
    low, high = common.label_places(fig, fig.panels[0], theme.LIGHT).y_range
    plot = theme.LIGHT.layout.panel * common.PLOT_HEIGHT_SHARE
    line = theme.LIGHT.type.small * common.LINE_HEIGHT
    assert (high - 1000) / (high - low) * plot == pytest.approx(
        common.LABEL_OFFSET + 3 * line
    )
    assert (-990 - low) / (high - low) * plot == pytest.approx(
        common.LABEL_OFFSET + 2 * line
    )


def test_a_dropped_label_keeps_its_name_in_the_hover_and_the_data():
    fig = specs.crowded()
    plotted = render.plotly(fig)
    drawn = [text for text, _ in plotly_point_label_lines(plotted, 0)]
    assert "peak-4" not in drawn
    assert "peak-4" not in {t.get_text() for t in render.matplotlib(fig).axes[0].texts}
    (sticks,) = [t for t in plotted.data if t.mode == "lines"]
    assert "the stick or point peak-4" in sticks.text
    assert "peak-4" in set(fig.data["name"])
    # A moved label keeps its mark's hover
    notes = {a.text: a for a in plotted.layout.annotations}
    assert notes["peak-2"].hovertext == "the stick or point peak-2"


def test_labels_that_do_not_collide_are_drawn_as_before():
    """Every label on its first line, as one plotly text trace 4 points
    above its mark, and the axis' own range on both backends."""
    for fig in (specs.sticks(), specs.scatter()):
        drawn = panel_axes(render.matplotlib(fig))
        plotted = render.plotly(fig)
        for index, panel in enumerate(fig.panels):
            places = common.label_places(fig, panel, theme.LIGHT)
            assert (places.labels["line"] == 0).all()
            assert places.y_range is None
            assert drawn[index].get_autoscaley_on()
            texts = [t for t in drawn[index].texts if t.get_text()]
            assert all(t.xyann == (0, 4) for t in texts)
            assert all(t.get_verticalalignment() == "bottom" for t in texts)
        assert not [a for a in plotted.layout.annotations if a.yref != "paper"]
        assert all(plotted.layout[a].range is None for a in ("yaxis", "yaxis2"))


def test_a_crowded_figure_is_the_same_bytes_on_every_run():
    fig = specs.crowded()
    assert _png(fig) == _png(fig)
    assert render.plotly(fig).to_json() == render.plotly(fig).to_json()


def test_a_point_label_on_log_axes_is_placed_by_the_logarithm():
    """On log axes the boxes are placed by the logarithm, the range is in
    log units, and plotly's annotation by the logarithm of its mark."""
    data = pd.DataFrame(
        {"x": [100.0, 100.5, 101.0, 1000.0], "y": [1e4, 9.99e3, 9.98e3, 10.0]}
    )
    data["name"] = ["one", "two", "three", "four"]
    fig = Figure(
        "log",
        "Log",
        panels=[
            Panel(
                "scatter",
                axes={"x": {"scale": "log"}, "y": {"scale": "log"}},
                encodings={"x": "x", "y": "y", "label": "name"},
                options={"top_n": 4},
            )
        ],
        data=data,
    )
    places = common.label_places(fig, fig.panels[0], theme.LIGHT)
    assert list(places.labels["line"]) == [0, 1, 2, 0]
    low, high = places.y_range
    assert low < 1 < 4 < high < 6
    plotted = render.plotly(fig)
    notes = {a.text: a for a in plotted.layout.annotations}
    assert (notes["two"].x, notes["two"].y) == pytest.approx(
        (np.log10(100.5), np.log10(9.99e3))
    )
    assert tuple(plotted.layout.yaxis.range) == pytest.approx((low, high))
    ax = render.matplotlib(fig).axes[0]
    assert ax.get_ylim() == pytest.approx((10**low, 10**high))


@pytest.mark.parametrize(
    ("gap", "lines"),
    [(common.MARK_GAP / 2, [0, 1, 1]), (common.MARK_GAP * 1.5, [0, 0, 0])],
)
def test_labels_side_by_side_keep_the_mark_gap_on_either_side(gap, lines):
    """Three labels at one height on one line, the middle mark the
    largest: a neighbour whose box would stand less than
    :data:`~mascope_viz.render.common.MARK_GAP` from the middle one, on
    its left or its right, moves a line out though the boxes do not
    touch; one further off keeps its line."""
    texts = ["left", "middle", "right"]

    def figure(x: list[float]) -> Figure:
        data = pd.DataFrame({"x": x, "y": [10.0, 10.001, 10.0], "name": texts})
        panel = Panel(
            "scatter",
            axes={"x": {"range": (0, 1)}, "y": {"range": (0, 20)}},
            encodings={"x": "x", "y": "y", "label": "name"},
            options={"top_n": 3},
        )
        return Figure("gap", "Gap", panels=[panel], data=data)

    fig = figure([0.0] * 3)
    low, scale, _ = common._x_pixels(fig, fig.panels[0], theme.LIGHT, [])
    half = [common.text_width(t, theme.LIGHT.type.small) / 2 for t in texts]
    middle = 0.5
    fig = figure(
        [
            middle - (half[1] + gap + half[0]) / scale,
            middle,
            middle + (half[1] + gap + half[2]) / scale,
        ]
    )
    places = common.label_places(fig, fig.panels[0], theme.LIGHT).labels
    assert dict(zip(places["text"], places["line"])) == dict(
        zip(["middle", "left", "right"], lines)
    )


def test_a_spec_range_is_kept_and_labels_are_placed_on_it():
    fig = specs.crowded()
    panel = fig.panels[0]
    ranged = Panel(
        panel.primitive,
        axes={"y": {"range": (-2000, 2000)}},
        encodings=panel.encodings,
        options=panel.options,
        where=panel.where,
    )
    fig = Figure("r", "R", panels=[ranged], data=fig.data)
    places = common.label_places(fig, ranged, theme.LIGHT)
    assert places.y_range is None
    assert (places.labels["line"] > 0).any()
    assert render.matplotlib(fig).axes[0].get_ylim() == (-2000, 2000)


def test_the_first_panel_to_name_a_groups_colour_wins():
    data = pd.DataFrame({"x": ["a", "b"], "y": [1.0, 2.0]})
    panels = [
        Panel(
            "bars",
            encodings={"x": "x", "y": "y", "group": "x"},
            options={"colours": {"a": "error"}},
        ),
        Panel(
            "bars",
            encodings={"x": "x", "y": "y", "group": "x"},
            options={"colours": {"a": "success"}},
        ),
    ]
    fig = Figure("c", "C", panels=panels, data=data)
    assert common.colours(fig, theme.LIGHT).groups["a"] == theme.LIGHT.error


def test_a_table_shows_seconds_when_a_time_has_them():
    data = pd.DataFrame(
        {"t": pd.to_datetime(["2026-07-01T08:00:00", "2026-07-01T08:00:30"], utc=True)}
    )
    fig = Figure(
        "s", "S", panels=[Panel("table", encodings={"columns": ["t"]})], data=data
    )
    assert [row[0] for row in common.table(fig, fig.panels[0]).rows] == [
        "2026-07-01 08:00:00",
        "2026-07-01 08:00:30",
    ]


def test_a_table_is_as_tall_as_the_rows_it_shows():
    fig = specs.table()
    height = common.arrange(fig, theme.LIGHT).heights[0]
    layout = theme.LIGHT.layout
    assert height == layout.table_row * (4 + 1) + 12


def test_a_marked_row_is_shaded_on_both_backends():
    fig = specs.table()
    table = common.table(fig, fig.panels[0])
    assert table.marked == [False, True, False, False]
    assert (
        "Panel 1 shades the rows read differently after the run change."
        in common.notes(fig)
    )
    shade = theme.blend(
        theme.LIGHT.warning, theme.LIGHT.paper, theme.LIGHT.marks.span_opacity
    )
    fills = render.plotly(fig).data[0].cells.fill.color
    assert all(
        list(column) == [theme.LIGHT.paper, shade, theme.LIGHT.paper, theme.LIGHT.paper]
        for column in fills
    )
    from matplotlib.colors import to_hex

    drawn = next(
        c for c in render.matplotlib(fig).axes[0].get_children() if isinstance(c, Table)
    )
    assert to_hex(drawn[2, 0].get_facecolor()) == shade
    assert to_hex(drawn[1, 0].get_facecolor()) == theme.LIGHT.paper


@pytest.mark.parametrize(
    "change, problem",
    [
        (
            lambda t: {"sequential": (*t.sequential[:-1], t.plot)},
            "the sequential ramp's high end",
        ),
        (
            lambda t: {"sequential": (t.paper, *t.sequential[1:])},
            "the sequential ramp's low end",
        ),
        (
            lambda t: {"diverging": (t.plot, *t.diverging[1:])},
            "the diverging ramp's low end",
        ),
        (
            lambda t: {"diverging": (*t.diverging[:-1], t.plot)},
            "the diverging ramp's high end",
        ),
        (
            lambda t: {"diverging": (*t.diverging[:4], t.paper, *t.diverging[5:])},
            "the diverging ramp's centre",
        ),
        (
            lambda t: {"diverging": (t.diverging[3], *t.diverging[1:])},
            "does not move away from its centre",
        ),
    ],
)
def test_the_contrast_check_finds_each_kind_of_miss(change, problem):
    from dataclasses import replace

    for name in theme.THEMES:
        palette = theme.get(name)
        problems = theme.check(replace(palette, **change(palette)))
        assert any(problem in p for p in problems), problems


def test_sticks_by_group_are_coloured_and_named_on_both_backends():
    data = pd.DataFrame(
        {
            "mz": [62.0, 97.0, 126.9, 145.0],
            "y": [3.0, -1.0, 2.0, 1.0],
            "key": ["ion:1", "ion:2", "ion:1", None],
            "name": ["Nitrate", "Iodide", "Nitrate", None],
        }
    )
    fig = Figure(
        "s",
        "S",
        panels=[
            Panel(
                "sticks",
                encodings={"x": "mz", "y": "y", "group": "key", "name": "name"},
                options={"colours": {"ion:2": "error"}},
            )
        ],
        data=data,
    )
    colours = common.colours(fig, theme.LIGHT)
    sticks = common.sticks(fig, fig.panels[0], theme.LIGHT, colours)
    assert list(sticks["colour"]) == [
        theme.LIGHT.categorical[0],
        theme.LIGHT.error,
        theme.LIGHT.categorical[0],
        theme.LIGHT.muted,
    ]
    from matplotlib.colors import to_hex

    drawn = render.matplotlib(fig)
    assert [to_hex(c) for c in drawn.axes[0].collections[0].get_colors()] == list(
        sticks["colour"]
    )
    assert [t.get_text() for t in drawn.legends[0].get_texts()] == ["Nitrate", "Iodide"]
    plotted = render.plotly(fig)
    shown = {t.name: t.line.color for t in plotted.data if t.showlegend}
    assert shown == {"Nitrate": theme.LIGHT.categorical[0], "Iodide": theme.LIGHT.error}
    unnamed = [t for t in plotted.data if t.line.color == theme.LIGHT.muted]
    assert len(unnamed) == 1 and unnamed[0].showlegend is False


def test_a_point_without_a_colour_group_is_drawn_muted():
    data = pd.DataFrame({"x": [1.0, 2.0], "y": [1.0, 2.0], "c": ["a", None]})
    fig = Figure(
        "p",
        "P",
        panels=[Panel("scatter", encodings={"x": "x", "y": "y", "colour": "c"})],
        data=data,
    )
    points = common.points(
        fig, fig.panels[0], theme.LIGHT, common.colours(fig, theme.LIGHT)
    )
    assert list(points.points["colour"]) == [
        theme.LIGHT.categorical[0],
        theme.LIGHT.muted,
    ]
    assert points.groups == ["a"]


def test_the_first_panel_to_name_a_group_names_it():
    data = pd.DataFrame(
        {"x": ["a", "a"], "y": [1.0, 2.0], "first": ["One", "Uno"], "part": [1, 2]}
    )
    fig = Figure(
        "n",
        "N",
        panels=[
            Panel(
                "bars",
                encodings={"x": "x", "y": "y", "group": "x", "name": "first"},
                where={"part": part},
            )
            for part in (1, 2)
        ],
        data=data,
    )
    assert common.colours(fig, theme.LIGHT).name("a") == "One"
    bar = render.plotly(fig).data[0]
    assert bar.name == "One" and bar.hovertemplate.endswith("<extra>One</extra>")


def test_the_size_legend_and_the_hollow_entry_on_both_backends():
    fig = specs.scatter()
    legend = render.matplotlib(fig).legends[0]
    texts = [t.get_text() for t in legend.get_texts()]
    assert texts == [
        "Median intensity",
        "50000",
        "10000",
        "CHO",
        "CHON",
        "CHOS",
        "candidate",
    ]
    plotted = render.plotly(fig)
    sizes = [t for t in plotted.data if t.legendgroup == "size:0"]
    assert [t.name for t in sizes] == ["50000", "10000"]
    assert sizes[0].legendgrouptitle.text == "Median intensity"
    assert [t.marker.size for t in sizes] == pytest.approx(
        [d for _, d in common.size_legend(fig.data["median"].to_numpy(), theme.LIGHT)]
    )


def test_blend_tints_a_colour_over_its_ground():
    assert theme.blend("#ffffff", "#000000", 0.5) == "#808080"
    assert theme.blend("#a23f00", "#ffffff", 0.0) == "#ffffff"
    assert theme.blend("#a23f00", "#ffffff", 1.0) == "#a23f00"


def test_a_flag_column_reads_a_missing_value_as_false():
    column = pd.Series([True, None, False], dtype="boolean")
    assert list(common.flags(column)) == [True, False, False]


def test_a_group_is_named_by_its_first_name_that_is_there():
    data = pd.DataFrame(
        {"x": ["a", "a", "b"], "y": [1.0, 2.0, 3.0], "name": [None, "Alpha", None]}
    )
    fig = Figure(
        "n",
        "N",
        panels=[
            Panel("bars", encodings={"x": "x", "y": "y", "group": "x", "name": "name"})
        ],
        data=data,
    )
    colours = common.colours(fig, theme.LIGHT)
    assert colours.name("a") == "Alpha"
    # A group without a name is called by its own value.
    assert colours.name("b") == "b"


def test_a_log_axis_range_is_drawn_in_its_powers_on_both_backends():
    data = pd.DataFrame({"x": [2.0, 20.0], "y": [1.0, 2.0]})
    fig = Figure(
        "r",
        "R",
        panels=[
            Panel(
                "scatter",
                axes={"x": {"scale": "log", "range": (1, 100)}},
                encodings={"x": "x", "y": "y"},
            )
        ],
        data=data,
    )
    assert list(render.plotly(fig).layout.xaxis.range) == [0.0, 2.0]
    assert render.matplotlib(fig).axes[0].get_xlim() == pytest.approx((1, 100))


# --- round 3: gap cells, y ranges, integer formats, NumPy times, the size legend, the header ----


def test_a_gap_cell_is_drawn_in_the_gap_cell_tint_on_both_backends():
    """A gap cell takes the gap token at the theme's gap cell opacity, which
    the contrast check holds apart from both ramps: on light grounds the
    span's light tint would read as the diverging ramp's "no change"."""
    fig = specs.heatmap()
    for name in theme.THEMES:
        palette = theme.get(name)
        ax = render.matplotlib(fig, theme=name).axes[0]
        meshes = [c for c in ax.collections if isinstance(c, QuadMesh)]
        gap_mesh = next(m for m in meshes if m.get_cmap().name != "mascope_viz")
        colour = gap_mesh.get_cmap().colors[0]
        assert theme.hex_colour(colour[:3]) == palette.token("gap")
        assert colour[3] == palette.marks.gap_cell_opacity
        plotted = render.plotly(fig, theme=name)
        gap_trace = next(
            t for t in plotted.data if t.type == "heatmap" and not t.showscale
        )
        r, g, b = (round(c * 255) for c in theme.rgb(palette.token("gap")))
        tint = f"rgba({r},{g},{b},{palette.marks.gap_cell_opacity})"
        assert [stop[1] for stop in gap_trace.colorscale] == [tint, tint]
    # The light theme's cell is not the span's tint, which would sit on the
    # diverging centre.
    assert theme.LIGHT.marks.gap_cell_opacity != theme.LIGHT.marks.gap_opacity
    centre = theme.LIGHT.diverging[len(theme.LIGHT.diverging) // 2]
    span_tint = theme.blend(
        theme.LIGHT.token("gap"), theme.LIGHT.plot, theme.LIGHT.marks.gap_opacity
    )
    assert theme.distance(span_tint, centre) < theme.APART
    assert theme.distance(theme.gap_cell(theme.LIGHT, theme.LIGHT.plot), centre) > 7


@pytest.mark.parametrize(
    "change, problem",
    [
        (
            lambda t: {
                "diverging": (
                    *t.diverging[:4],
                    theme.gap_cell(t, t.plot),
                    *t.diverging[5:],
                )
            },
            "from the diverging ramp's",
        ),
        (
            lambda t: {"sequential": (theme.gap_cell(t, t.plot), *t.sequential[1:])},
            "from the sequential ramp's",
        ),
        (
            lambda t: {"marks": theme.Marks(gap_cell_opacity=0.0)},
            "too close to tell from a blank cell",
        ),
    ],
)
def test_the_contrast_check_holds_a_gap_cell_apart(change, problem):
    from dataclasses import replace

    for name in theme.THEMES:
        palette = theme.get(name)
        problems = theme.check(replace(palette, **change(palette)))
        assert any(problem in p for p in problems), problems


def test_the_contrast_check_measures_a_gap_cell_along_a_ramp_not_at_its_stops():
    from dataclasses import replace

    cell = theme.gap_cell(theme.LIGHT, theme.LIGHT.plot)
    # Two stops each well apart from the cell, whose middle is the cell.
    low = theme.hex_colour(c - 24 / 255 for c in theme.rgb(cell))
    high = theme.hex_colour(c + 24 / 255 for c in theme.rgb(cell))
    assert min(theme.distance(cell, low), theme.distance(cell, high)) > theme.APART
    problems = theme.check(replace(theme.LIGHT, sequential=(low, high)))
    assert any(
        f"a gap cell {cell} on {theme.LIGHT.plot}" in p and "sequential" in p
        for p in problems
    ), problems
    assert len(theme.along(("#000000", "#ffffff"))) == theme.RAMP_SAMPLES
    assert theme.along(("#000000", "#ffffff"))[:: theme.RAMP_SAMPLES - 1] == [
        "#000000",
        "#ffffff",
    ]


def _y_range(fig: Figure) -> tuple[tuple[float, float], list[float] | None]:
    return (
        render.matplotlib(fig).axes[0].get_ylim(),
        render.plotly(fig).layout.yaxis.range,
    )


def test_a_y_range_holds_for_a_list_of_y_on_both_backends():
    data = pd.DataFrame(
        {"x": [1.0, 2.0, 3.0], "a": [1.0, 2.0, 4.0], "b": [2.0, 3.0, 1.0]}
    )
    for y in ("a", ["a", "b"]):
        fig = Figure(
            "r",
            "R",
            panels=[
                Panel(
                    "series",
                    axes={"y": {"range": (0, 100)}},
                    encodings={"x": "x", "y": y},
                )
            ],
            data=data,
        )
        ylim, yrange = _y_range(fig)
        assert ylim == pytest.approx((0, 100)), y
        assert list(yrange) == [0.0, 100.0], y


def test_a_y_range_holds_for_a_box_on_both_backends():
    fig = specs.box()
    panel = fig.panels[0]
    panel.axes.y.range = (0.0, 1e6)
    fig = Figure.from_json(fig.to_json())
    ylim, yrange = _y_range(fig)
    assert ylim == pytest.approx((0, 1e6))
    assert list(yrange) == [0.0, 1e6]


def test_a_precision_without_a_type_formats_an_integer_column():
    data = pd.DataFrame({"n": [1, 25, 1234], "m": [3, 4, 5]})
    fig = Figure(
        "p",
        "P",
        panels=[
            Panel(
                "table",
                encodings={"columns": ["n", "m"]},
                options={"formats": {"n": ".2", "m": ",.3"}},
            )
        ],
        data=data,
    )
    table = common.table(fig, fig.panels[0])
    assert [row[0] for row in table.rows] == ["1.0", "2.5e+01", "1.2e+03"]
    assert [row[1] for row in table.rows] == ["3.0", "4.0", "5.0"]
    cells = render.plotly(fig).data[0].cells.values
    assert list(cells[0]) == ["1.0", "2.5e+01", "1.2e+03"]
    table = next(
        c for c in render.matplotlib(fig).axes[0].get_children() if isinstance(c, Table)
    )
    drawn = {cell.get_text().get_text() for cell in table.get_celld().values()}
    assert {"1.0", "2.5e+01", "1.2e+03", "5.0"} <= drawn
    # A precision with a type formats the integer as Python does.
    typed = Figure(
        "q",
        "Q",
        panels=[
            Panel(
                "table", encodings={"columns": ["n"]}, options={"formats": {"n": ".1%"}}
            )
        ],
        data=data,
    )
    assert common.table(typed, typed.panels[0]).rows[1] == ["2500.0%"]


def test_numpy_times_in_the_summary_are_written_as_their_pandas_twins():
    zoned = pd.Series(pd.date_range("2026-07-01", periods=3, freq="1h", tz=specs.ZONE))
    fig = Figure(
        "s",
        "S",
        panels=[Panel("table", encodings={"columns": ["a"]})],
        summary={
            "first": zoned.to_numpy(dtype="datetime64[ns]").min(),
            "day": np.datetime64("2026-07-01", "D"),
            "never": np.datetime64("NaT", "ns"),
            "step": np.timedelta64(90, "m"),
            "no_step": np.timedelta64("NaT", "ns"),
        },
        data=pd.DataFrame({"a": [1]}),
    )
    first = zoned.min().tz_convert("UTC").isoformat()
    assert fig.summary == {
        "first": first,
        "day": "2026-07-01T00:00:00+00:00",
        "never": None,
        "step": pd.Timedelta("90min").isoformat(),
        "no_step": None,
    }
    assert pd.Timestamp(fig.summary["first"]) == zoned.min()
    assert Figure.from_json(fig.to_json()).summary == fig.summary


def test_the_size_legend_gives_three_rows_and_a_round_value_of_two():
    from dataclasses import replace

    fine = replace(theme.LIGHT, marks=replace(theme.LIGHT.marks, size_min=1.0))
    legend = common.size_legend(np.array([10.0, 1e5]), fine)
    assert [value for value, _ in legend] == [1e5, 2e4, 5e3]
    assert [diameter for _, diameter in legend] == pytest.approx(
        [18.0, 18.0 * np.sqrt(0.2), 18.0 * np.sqrt(0.05)]
    )
    # A round value too small to draw above the smallest size is left out.
    assert [value for value, _ in common.size_legend(np.array([9e4]), theme.LIGHT)] == [
        5e4,
        1e4,
    ]


def test_the_header_is_the_themes_for_one_line_of_subtitle():
    fig = specs.series()
    layout = theme.LIGHT.layout
    line = theme.LIGHT.type.subtitle * common.LINE_HEIGHT
    assert common.arrange(fig, theme.LIGHT, subtitle=1).header == layout.header
    assert common.arrange(fig, theme.LIGHT, subtitle=3).header == pytest.approx(
        layout.header + 2 * line
    )
    assert common.arrange(fig, theme.LIGHT, subtitle=0).header == (
        layout.header - theme.LIGHT.type.subtitle - 6
    )


def test_a_panel_draws_only_the_categories_its_rows_hold_on_both_backends():
    days = pd.CategoricalDtype(["Mon", "Tue", "Wed"], ordered=True)
    data = pd.DataFrame(
        {
            "day": pd.Series(["Wed", "Mon", "Tue"], dtype=days),
            "y": [3.0, 1.0, 2.0],
            "part": [1, 1, 2],
        }
    )
    fig = Figure(
        "c",
        "C",
        panels=[Panel("bars", encodings={"x": "day", "y": "y"}, where={"part": 1})],
        data=data,
    )
    assert common.ordered(fig.frame(fig.panels[0])["day"]) == ["Mon", "Wed"]
    ax = render.matplotlib(fig).axes[0]
    assert [t.get_text() for t in ax.get_xticklabels()] == ["Mon", "Wed"]
    assert list(render.plotly(fig).layout.xaxis.ticktext) == ["Mon", "Wed"]


def test_a_group_with_two_names_in_a_panel_takes_its_first():
    data = pd.DataFrame(
        {"x": ["a", "a", "b"], "y": [1.0, 2.0, 3.0], "name": ["One", "Uno", "Two"]}
    )
    fig = Figure(
        "n",
        "N",
        panels=[
            Panel("bars", encodings={"x": "x", "y": "y", "group": "x", "name": "name"})
        ],
        data=data,
    )
    assert common.colours(fig, theme.LIGHT).name("a") == "One"
    names = [t.name for t in render.plotly(fig).data if t.showlegend]
    assert names == ["One", "Two"]


# --- round 4: heatmap cells on a log axis, a lone cell ------------------------------


LOG = {"scale": "log"}


def _grid_figure(xs, ys, axes, gap_at=0) -> Figure:
    """A heatmap of one cell per x and y, numbered, the *gap_at*-th a gap."""
    cells = [(x, y) for y in ys for x in xs]
    data = pd.DataFrame(
        {
            "x": [x for x, _ in cells],
            "y": [y for _, y in cells],
            "v": np.arange(1.0, len(cells) + 1),
            "gap": [i == gap_at for i in range(len(cells))],
        }
    )
    panel = Panel(
        "heatmap",
        axes=axes,
        encodings={"x": "x", "y": "y", "value": "v", "gap": "gap"},
    )
    return Figure("h", "H", panels=[panel], data=data)


def _mesh_edges(fig: Figure) -> list[tuple[list[float], list[float]]]:
    """The x and y edges of each mesh matplotlib draws: the values', then
    the gap cells'."""
    ax = render.matplotlib(fig).axes[0]
    meshes = [c for c in ax.collections if isinstance(c, QuadMesh)]
    return [
        (
            np.asarray(m.get_coordinates()[0, :, 0]).tolist(),
            np.asarray(m.get_coordinates()[:, 0, 1]).tolist(),
        )
        for m in meshes
    ]


def _heatmaps(fig: Figure) -> list:
    return [t for t in render.plotly(fig).data if t.type == "heatmap"]


def test_a_heatmap_on_a_log_axis_meets_its_cells_halfway_in_log_space():
    """matplotlib draws the cells at the edges common.edges gives, which on
    a log axis are the geometric means of two centres; plotly is given the
    centres, which plotly.js places by the same rule (``makeBoundArray``).
    Read off a plotly.js page, its edges for these centres are the same."""
    fig = _grid_figure([1.0, 10.0, 100.0], [2.0, 200.0], {"x": LOG, "y": LOG})
    x_edges = [10**-0.5, 10**0.5, 10**1.5, 10**2.5]
    y_edges = [0.2, 20.0, 2000.0]
    assert common.edges(np.array([1.0, 10.0, 100.0]), "log") == pytest.approx(x_edges)
    meshes = _mesh_edges(fig)
    assert len(meshes) == 2
    for xs, ys in meshes:
        assert xs == pytest.approx(x_edges)
        assert ys == pytest.approx(y_edges)
    traces = _heatmaps(fig)
    assert len(traces) == 2
    for trace in traces:
        assert trace.x == (1.0, 10.0, 100.0) and trace.y == (2.0, 200.0)
    layout = render.plotly(fig).layout
    assert layout.xaxis.type == "log" and layout.yaxis.type == "log"
    # On a linear axis the edges stay halfway in linear space.
    linear = _grid_figure([1.0, 10.0, 100.0], [2.0, 200.0], {})
    assert _mesh_edges(linear)[0][0] == pytest.approx([-3.5, 5.5, 55.0, 145.0])


def test_a_heatmap_on_a_log_axis_has_no_cells_where_a_value_is_not_positive():
    fig = _grid_figure([-1.0, 0.0, 1.0, 10.0], [0.0, 5.0, 50.0], {"x": LOG, "y": LOG})
    cells = common.grid(fig, fig.panels[0])
    assert cells.xs == [1.0, 10.0] and cells.ys == [5.0, 50.0]
    ((xs, ys),) = _mesh_edges(fig)
    assert len(xs) == 3 and len(ys) == 3
    (trace,) = _heatmaps(fig)
    assert trace.x == (1.0, 10.0) and trace.y == (5.0, 50.0)
    # On a linear axis they are cells like any other.
    linear = _grid_figure([-1.0, 0.0, 1.0, 10.0], [0.0, 5.0, 50.0], {})
    cells = common.grid(linear, linear.panels[0])
    assert cells.xs == [-1.0, 0.0, 1.0, 10.0] and cells.ys == [0.0, 5.0, 50.0]


def test_a_lone_heatmap_cell_is_as_wide_on_both_backends():
    """A lone cell has no neighbour to meet: it is one unit wide on a linear
    axis, a day on a time axis and as wide as its value on a log axis,
    where plotly.js would make it one unit wide too and put a cell at 0.5 or
    under off the axis."""
    fig = _grid_figure([0.2], [3.0, 4.0], {"x": LOG})
    for xs, ys in _mesh_edges(fig):
        assert xs == pytest.approx([0.1, 0.3])
        assert ys == pytest.approx([2.5, 3.5, 4.5])
    for trace in _heatmaps(fig):
        assert trace.x is None and trace.x0 == 0.2 and trace.dx == pytest.approx(0.2)
        assert trace.y == (3.0, 4.0) and trace.y0 is None
    # Both axes lone: a log y and a linear x.
    fig = _grid_figure([7.0], [40.0], {"y": LOG}, gap_at=None)
    ((xs, ys),) = _mesh_edges(fig)
    assert xs == pytest.approx([6.5, 7.5]) and ys == pytest.approx([20.0, 60.0])
    (trace,) = _heatmaps(fig)
    assert (trace.x, trace.x0, trace.dx) == (None, 7.0, 1.0)
    assert (trace.y, trace.y0, trace.dy) == (None, 40.0, 40.0)
    # A lone category stays a category.
    fig = _grid_figure([1.0, 2.0], ["a"], {}, gap_at=None)
    (trace,) = _heatmaps(fig)
    assert trace.y == ("a",) and trace.y0 is None and trace.dy is None


def test_a_lone_heatmap_cell_on_a_time_axis_is_a_day_wide_on_both_backends():
    moment = pd.Timestamp("2026-07-01T00:00", tz="UTC")
    fig = _grid_figure([moment], [3.0, 4.0], {})
    day = pd.Timedelta(days=1)
    for xs, _ in _mesh_edges(fig):
        # matplotlib's date numbers: days since 1970.
        assert xs == pytest.approx(
            [(moment - day / 2).value / day.value, (moment + day / 2).value / day.value]
        )
    for trace in _heatmaps(fig):
        assert trace.x is None and trace.x0 == "2026-07-01T00:00:00"
        assert trace.dx == day / pd.Timedelta(milliseconds=1)


def test_a_heatmaps_hover_shows_a_cells_value_not_its_log():
    """On a log colour scale a cell's z is its value's log10, which the
    colour bar labels; the hover says the value itself."""
    fig = specs.heatmap()
    cells = common.grid(fig, fig.panels[0])
    trace = next(t for t in render.plotly(fig).data if t.type == "heatmap")
    assert "%{customdata}" in trace.hovertemplate
    assert "%{z}" not in trace.hovertemplate
    i, j = np.unravel_index(np.nanargmax(cells.values), cells.values.shape)
    peak = cells.values[i, j]
    assert peak > 1000
    assert trace.customdata[i][j] == f"{peak:.4g}"
    assert trace.z[i][j] == pytest.approx(np.log10(peak))
    blank = np.argwhere(np.isnan(cells.values))
    assert len(blank) and all(trace.customdata[a][b] is None for a, b in blank)
    # On a linear scale the value is z, and the hover says it alike.
    weekly = next(
        t for t in render.plotly(fig).data if t.type == "heatmap" and t.xaxis == "x2"
    )
    change = common.grid(fig, fig.panels[1]).values
    k, m = np.argwhere(np.isfinite(change))[0]
    assert weekly.customdata[k][m] == f"{change[k, m]:.4g}"
    # Four significant digits.
    data = pd.DataFrame(
        {"x": [1.0, 2.0], "y": ["a", "a"], "v": [1234.5678, 1.23456e-4]}
    )
    panel = Panel("heatmap", encodings={"x": "x", "y": "y", "value": "v"})
    (trace,) = _heatmaps(Figure("h", "H", panels=[panel], data=data))
    assert list(trace.customdata[0]) == ["1235", "0.0001235"]


# --- the composition snapshots (MAS-229): a heatmap's rules, a stick's hover -----------


def _spectrogram_with_a_rule() -> Figure:
    fig = specs.heatmap()
    at = pd.Timestamp("2026-07-01T06:00", tz=specs.ZONE)
    panels = [
        Panel(
            "heatmap",
            axes=fig.panels[0].axes,
            encodings=fig.panels[0].encodings,
            options={"rules": [{"at": at, "label": "engine run changes"}]},
            where=fig.panels[0].where,
        ),
        fig.panels[1],
    ]
    return Figure("spectrogram", fig.title, panels=panels, data=fig.data)


def test_a_heatmap_marks_a_moment_over_its_cells_on_both_backends():
    fig = _spectrogram_with_a_rule()
    at = pd.Timestamp("2026-07-01T06:00", tz=specs.ZONE)

    ax = render.matplotlib(fig).axes[0]
    rules = [line for line in ax.get_lines() if line.get_zorder() == 1.5]
    assert len(rules) == 1
    assert rules[0].get_xdata()[0] == pytest.approx(
        at.as_unit("ns").value / 86400e9, abs=1e-9
    )
    mesh = next(c for c in ax.collections if isinstance(c, QuadMesh))
    assert rules[0].get_zorder() > mesh.get_zorder()
    assert "engine run changes" in [t.get_text().strip() for t in ax.texts]
    plotted = render.plotly(fig)
    (rule,) = [s for s in plotted.layout.shapes if s.type == "line"]
    # 06:00 in Helsinki, at its instant: 03:00 UTC.
    assert rule.x0 == rule.x1 == "2026-07-01T03:00:00"
    assert rule.layer == "above" and rule.xref == "x"
    assert "engine run changes" in {a.text for a in plotted.layout.annotations}
    parsed = Figure.from_json(fig.to_json())
    assert parsed == fig
    assert parsed.panels[0].options["rules"][0]["at"] == at
    # A heatmap without rules draws none
    assert not [s for s in render.plotly(specs.heatmap()).layout.shapes]


def test_a_rule_on_a_heatmap_of_categories_is_refused():
    data = pd.DataFrame({"x": ["a", "b"], "y": [1.0, 2.0], "v": [1.0, 2.0]})
    with pytest.raises(ValueError, match="a rule marks a moment of a time or number"):
        Figure(
            "h",
            "H",
            panels=[
                Panel(
                    "heatmap",
                    encodings={"x": "x", "y": "y", "value": "v"},
                    options={"rules": [{"at": 1.0}]},
                )
            ],
            data=data,
        )


def _sticks_with_hover() -> Figure:
    fig = specs.sticks()
    data = fig.data.assign(
        hover=[
            f"{f}: seen in {i * 10} % of the samples"
            for i, f in enumerate(fig.data["formula"])
        ]
    )
    data.loc[3, "hover"] = None
    panel = fig.panels[0]
    return Figure(
        "period_spectrum",
        fig.title,
        panels=[
            Panel(
                "sticks",
                axes=panel.axes,
                encodings={**panel.encodings, "hover": "hover"},
                options={"top_n": 4},
                where=panel.where,
            )
        ],
        data=data,
    )


def test_a_sticks_hover_says_its_text_on_the_stick_and_its_label():
    fig = _sticks_with_hover()
    mean = fig.frame(fig.panels[0])

    plotted = render.plotly(fig)

    (lines,) = [t for t in plotted.data if t.mode == "lines"]
    assert lines.hoverinfo == "x+y+text"
    texts = [t for t in lines.text if t is not None]
    want = [h if isinstance(h, str) else "" for h in mean["hover"]]
    assert texts == [h for h in want for _ in range(2)]
    (labels,) = [t for t in plotted.data if t.mode == "text"]
    tallest = mean.sort_values("intensity", ascending=False).head(4)
    assert list(labels.text) == list(tallest["formula"])
    assert list(labels.hovertext) == [
        h if isinstance(h, str) else "" for h in tallest["hover"]
    ]
    assert labels.hoverinfo == "text"
    # A static renderer has no hover: matplotlib draws the same sticks
    ax = render.matplotlib(fig).axes[0]
    assert len(ax.collections[0].get_segments()) == len(mean)
    assert Figure.from_json(fig.to_json()) == fig
    # Without a hover column the sticks and labels say no text
    plain = render.plotly(specs.sticks())
    assert all(t.text is None for t in plain.data if t.mode == "lines")
    assert all(t.hoverinfo == "skip" for t in plain.data if t.mode == "text")


def test_a_grouped_sticks_hover_keeps_its_groups_name():
    """A hover text replaces plotly's default hover, which named the trace:
    the sticks of a group, such as a mirror's two periods, still say whose
    they are."""
    fig = _sticks_with_hover()
    data = fig.data.assign(
        side=["night" if i % 2 else "day" for i in range(len(fig.data))],
        side_name=["Night" if i % 2 else "Day" for i in range(len(fig.data))],
    )
    panel = fig.panels[0]
    grouped = Figure(
        fig.id,
        fig.title,
        panels=[
            Panel(
                "sticks",
                axes=panel.axes,
                encodings={**panel.encodings, "group": "side", "name": "side_name"},
                options=panel.options,
                where=panel.where,
            )
        ],
        data=data,
    )

    plotted = render.plotly(grouped)

    lines = [t for t in plotted.data if t.mode == "lines"]
    assert sorted(t.name for t in lines) == ["Day", "Night"]
    assert all(t.hoverinfo == "x+y+text+name" for t in lines)
    # plotly cuts a name in the hover to 15 characters unless told not to:
    # two periods of one day would read the same
    assert all(t.hoverlabel.namelength == -1 for t in lines)
    # Sticks without a group have no name to show and keep plotly's default
    plain = [t for t in render.plotly(fig).data if t.mode == "lines"]
    assert all(t.hoverlabel.namelength is None for t in plain)


def test_a_hover_text_is_drawn_as_written():
    fig = _sticks_with_hover()
    fig.data.loc[0, "hover"] = "<b>C2H4O2</b> & co"
    fig = Figure.from_json(fig.to_json())
    (lines,) = [t for t in render.plotly(fig).data if t.mode == "lines"]
    assert "&lt;b&gt;C2H4O2&lt;/b&gt; &amp; co" in lines.text


def test_a_heatmap_without_a_cell_draws_on_both_backends():
    """A spectrogram of a store without a formula: a time axis with no
    cell draws an empty panel, not an error."""
    data = pd.DataFrame(
        {
            "t": pd.DatetimeIndex([], tz=specs.ZONE).as_unit("ns"),
            "mz": pd.Series([], dtype="float64"),
            "v": pd.Series([], dtype="float64"),
        }
    )
    fig = Figure(
        "h",
        "H",
        panels=[Panel("heatmap", encodings={"x": "t", "y": "mz", "value": "v"})],
        data=data,
    )
    ax = render.matplotlib(fig).axes[0]
    assert not [c for c in ax.collections if isinstance(c, QuadMesh)]
    assert not [t for t in render.plotly(fig).data if t.type == "heatmap"]


# --- a narrow table, staggered labels ----------------------------------------------------------


def _three_tables() -> Figure:
    """Three tables in a row, as the top species chart draws them."""
    one = specs.table()
    panel = one.panels[0]
    return Figure(
        "three",
        "Three tables",
        panels=[
            Panel(
                "table",
                encodings=panel.encodings,
                options=panel.options,
                title=title,
            )
            for title in ("Gained", "Lost", "Steady")
        ],
        data=one.data,
        columns=3,
    )


def _drawn_tables(drawn) -> list:
    return [
        child
        for ax in drawn.axes
        for child in ax.get_children()
        if isinstance(child, Table)
    ]


def _check_tables(fig: Figure) -> list[str]:
    """Check every matplotlib table of *fig* fits its panel, and give the
    texts it cut."""
    drawn = render.matplotlib(fig)
    drawn.draw_without_rendering()
    renderer = drawn._get_renderer()
    tables = _drawn_tables(drawn)
    panels = [p for p in fig.panels if p.primitive == "table"]
    assert len(tables) == len(panels)
    small = render._mpl.px(theme.LIGHT.type.small)
    pad = render._mpl.CELL_PAD * theme.LIGHT.layout.scale
    cut = []
    for table, panel in zip(tables, panels):
        text = common.table(fig, panel)
        cells = table.get_celld()
        panel_box = table.axes.get_window_extent(renderer)
        header = [
            cells[0, c].get_window_extent(renderer) for c in range(len(text.headers))
        ]
        # As wide as its panel, the columns side by side
        assert header[0].x0 == pytest.approx(panel_box.x0, abs=0.5)
        assert header[-1].x1 == pytest.approx(panel_box.x1, abs=0.5)
        for left, right in zip(header, header[1:]):
            assert left.x1 == pytest.approx(right.x0, abs=0.5)
        for row, line in enumerate([text.headers, *text.rows]):
            for column, whole in enumerate(line):
                cell = cells[row, column]
                shown = cell.get_text()
                assert shown.get_fontsize() == pytest.approx(small)
                drawn_text = shown.get_text().replace(r"\$", "$")
                if drawn_text:
                    # Inside its cell, its padding kept
                    box = shown.get_window_extent(renderer)
                    edges = cell.get_window_extent(renderer)
                    assert box.x0 >= edges.x0 + pad - 0.5, (row, column, drawn_text)
                    assert box.x1 <= edges.x1 - pad + 0.5, (row, column, drawn_text)
                if row and text.numeric[column]:
                    # A number is whole, or not shown as a number at all
                    assert drawn_text in (whole, common.HIDDEN_NUMBER)
                elif drawn_text != whole:
                    assert drawn_text == "" or drawn_text.endswith(common.ELLIPSIS)
                    assert whole.startswith(drawn_text.rstrip(common.ELLIPSIS))
                    cut.append(drawn_text)
    return cut


def test_a_narrow_table_fits_its_panel_on_matplotlib():
    fig = specs.everything()
    cut = _check_tables(fig)
    assert any(text.endswith(common.ELLIPSIS) for text in cut)
    # Its numbers are whole at this width
    table = _drawn_tables(render.matplotlib(fig))[0]
    whole = common.table(fig, fig.panels[-1])
    shown = [table[1, c].get_text().get_text() for c in range(len(whole.headers))]
    assert [s for s, n in zip(shown, whole.numeric) if n] == [
        v for v, n in zip(whole.rows[0], whole.numeric) if n
    ]


def test_three_narrow_tables_in_a_row_fit_their_panels():
    fig = _three_tables()
    cut = _check_tables(fig)
    assert cut
    for table in _drawn_tables(render.matplotlib(fig)):
        # No number hidden at a third of the width
        assert common.HIDDEN_NUMBER not in {
            cell.get_text().get_text() for cell in table.get_celld().values()
        }


def test_a_wide_table_cuts_nothing():
    one = specs.table()
    assert _check_tables(one) == []


def test_a_cut_table_keeps_every_cell_whole_in_the_spec():
    fig = _three_tables()
    before = fig.to_json()
    render.matplotlib(fig)
    assert fig.to_json() == before
    assert "Malonic acid" in before
    assert common.table(fig, fig.panels[0]).rows[0][0] == "Malonic acid"
    # plotly clips its cells itself: its table keeps the whole text
    cells = render.plotly(fig).data[0].cells.values
    assert "Malonic acid" in list(cells[0])


@pytest.mark.parametrize(
    ("needs", "floors", "numeric", "width", "widths"),
    [
        # Room for all: a share in proportion to each need
        ([10, 30], [0, 30], [False, True], 80, [20, 60]),
        # Numbers first, then what each needs beyond its floor
        (
            [60, 30, 10],
            [10, 20, 10],
            [False, True, False],
            60,
            [pytest.approx(10 + 20 * 50 / 60), pytest.approx(20 + 20 * 10 / 60), 10],
        ),
        # The floors do not fit: the numbers whole, text sharing the rest
        ([60, 30], [10, 30], [False, True], 35, [5, 30]),
        # The numbers alone do not fit: all in proportion to need
        (
            [60, 30],
            [10, 30],
            [False, True],
            20,
            [pytest.approx(40 / 3), pytest.approx(20 / 3)],
        ),
    ],
)
def test_column_widths_give_numbers_their_width_first(
    needs, floors, numeric, width, widths
):
    got = common.column_widths(needs, floors, numeric, width)
    assert sum(got) == pytest.approx(width)
    assert got == widths


def test_cut_ends_a_text_that_does_not_fit_in_an_ellipsis():
    def fits(room):
        return lambda text: len(text) <= room

    assert common.cut("Malonic acid", fits(20)) == "Malonic acid"
    assert common.cut("Malonic acid", fits(8)) == "Malonic" + common.ELLIPSIS
    assert common.cut("Malonic acid", fits(1)) == common.ELLIPSIS
    assert common.cut("Malonic acid", fits(0)) == ""


def _series_labels(fig: Figure, index: int = 0):
    """The span and rule labels of panel *index*: matplotlib's texts and
    plotly's annotations, by their text."""
    drawn = render.matplotlib(fig)
    drawn.draw_without_rendering()
    ax = drawn.axes[index]
    texts = {t.get_text().strip(): t for t in ax.texts}
    plotted = render.plotly(fig)
    notes = {a.text: a for a in plotted.layout.annotations}
    return drawn, ax, texts, notes


def _mpl_line(ax, text) -> int:
    top = ax.get_window_extent().y1
    step = theme.LIGHT.type.small * common.LINE_HEIGHT * theme.LIGHT.layout.scale
    return round((top - text.get_window_extent().y1) / step)


def _plotly_line(annotation) -> int:
    return round(
        -(annotation.yshift or 0) / (theme.LIGHT.type.small * common.LINE_HEIGHT)
    )


def test_close_span_and_rule_labels_stand_on_lines_of_their_own():
    fig = specs.everything()
    _, ax, texts, notes = _series_labels(fig)
    labels = ["Episode 1", "no samples", "run changes"]
    boxes = {name: texts[name].get_window_extent() for name in labels}
    for a in labels:
        for b in labels:
            if a < b:
                assert not boxes[a].overlaps(boxes[b]), (a, b)
    lines = {name: _mpl_line(ax, texts[name]) for name in labels}
    assert lines == {name: _plotly_line(notes[name]) for name in labels}
    assert lines["no samples"] == 1
    assert lines["Episode 1"] == 0


def test_labels_far_apart_stay_on_the_first_line():
    fig = specs.series()
    panel = fig.panels[0]
    options = dict(panel.options)
    t = pd.Timestamp
    options["spans"] = [
        {
            "start": t("2026-07-01T00:00", tz=specs.ZONE),
            "end": t("2026-07-01T02:00", tz=specs.ZONE),
            "label": "A",
            "kind": "event",
        },
        {
            "start": t("2026-07-01T20:00", tz=specs.ZONE),
            "end": t("2026-07-01T22:00", tz=specs.ZONE),
            "label": "B",
            "kind": "gap",
        },
    ]
    options["rules"] = [{"at": t("2026-07-02T18:00", tz=specs.ZONE), "label": "C"}]
    fig = Figure(
        fig.id,
        fig.title,
        panels=[
            Panel(
                panel.primitive,
                axes=panel.axes,
                encodings=panel.encodings,
                options=options,
            )
        ],
        data=fig.data,
    )
    assert common.mark_lines(fig, fig.panels[0], theme.LIGHT) == ([0, 0], [0])
    _, ax, texts, notes = _series_labels(fig)
    for name in "ABC":
        assert _mpl_line(ax, texts[name]) == 0
        assert notes[name].yshift is None


def test_more_colliding_labels_than_lines_reuse_the_line_that_ends_first():
    fig = specs.series()
    panel = fig.panels[0]
    options = dict(panel.options)
    at = pd.Timestamp("2026-07-01T12:00", tz=specs.ZONE)
    names = ["a long label", "b", "a middle one", "d"]
    options["spans"] = []
    options["rules"] = [{"at": at, "label": name} for name in names]
    fig = Figure(
        fig.id,
        fig.title,
        panels=[
            Panel(
                panel.primitive,
                axes=panel.axes,
                encodings=panel.encodings,
                options=options,
            )
        ],
        data=fig.data,
    )
    _, rules = common.mark_lines(fig, fig.panels[0], theme.LIGHT)
    assert common.MARK_LINES == 3
    # The fourth goes under the shortest of the three before it
    assert rules == [0, 1, 2, 1]
    # A rule's label stands on its line on both renderers
    _, ax, texts, notes = _series_labels(fig)
    for name, line in zip(names, rules):
        assert _mpl_line(ax, texts[name]) == line
        assert _plotly_line(notes[name]) == line


def _inside(ax, text) -> bool:
    box, axes = text.get_window_extent(), ax.get_window_extent()
    return axes.x0 <= box.x0 and box.x1 <= axes.x1


def test_a_label_past_the_right_edge_turns_to_end_at_its_mark():
    fig = specs.everything()
    panel = fig.panels[0]
    spans, rules = common.mark_anchors(fig, panel, theme.LIGHT)
    assert (spans, rules) == (["left", "left"], ["right"])
    _, ax, texts, notes = _series_labels(fig)
    # matplotlib clips at the axes: the turned label is drawn whole
    assert texts["run changes"].get_text() == "run changes "
    assert texts["run changes"].get_ha() == "right"
    assert _inside(ax, texts["run changes"])
    # The same side on both renderers, for every label
    for name in ("Episode 1", "no samples", "run changes"):
        assert notes[name].xanchor == texts[name].get_ha()
    assert texts["Episode 1"].get_text() == " Episode 1"


@pytest.mark.parametrize(
    ("at", "anchor"),
    [
        # 0 to 100 widened by a twentieth each side over 768 * 0.55 px: a
        # label of 4 characters and its space starting at 98 passes the
        # edge, one at 90 fits
        (98, "right"),
        (90, "left"),
    ],
)
def test_a_lone_label_turns_only_where_it_would_pass_the_edge(at, anchor):
    fig = _numeric_labels([at], {"a": [0, 100]})
    assert common.mark_anchors(fig, fig.panels[0], theme.LIGHT) == ([], [anchor])
    assert common.mark_lines(fig, fig.panels[0], theme.LIGHT) == ([], [0])
    _, ax, texts, notes = _series_labels(fig)
    assert texts["abcd"].get_ha() == notes["abcd"].xanchor == anchor
    assert _inside(ax, texts["abcd"])


_LOG_X = {"a": [1, 10, 100, 1000]}


@pytest.mark.parametrize("at", [100, 300, 500, 600, 700, 750, 800, 850, 900, 1000])
def test_a_label_on_a_log_axis_is_placed_where_the_axis_draws_its_mark(at):
    # Estimated linearly, a rule at 700 or 800 of 1 to 1000 starts well
    # inside the panel; a log axis draws it near the right edge
    fig = _numeric_labels([at], _LOG_X, labels=["run changes"], scale="log")
    _, ax, texts, notes = _series_labels(fig)
    assert _inside(ax, texts["run changes"])
    assert texts["run changes"].get_ha() == notes["run changes"].xanchor
    (anchor,) = common.mark_anchors(fig, fig.panels[0], theme.LIGHT)[1]
    assert texts["run changes"].get_ha() == anchor


@pytest.mark.parametrize(
    ("at", "lines"),
    [
        # 300 and 450 are 150 apart of 1 to 1000, a label and a half on a
        # linear axis, but a sixth of a decade on the log axis: they collide
        ([300, 450], [0, 1]),
        # 1 and 10 are 9 apart, but a whole decade on the log axis
        ([1, 10], [0, 0]),
    ],
)
def test_labels_on_a_log_axis_collide_by_their_log_distance(at, lines):
    fig = _numeric_labels(at, _LOG_X, scale="log")
    panel = fig.panels[0]
    assert common.mark_lines(fig, panel, theme.LIGHT) == ([], lines)
    assert common.mark_anchors(fig, panel, theme.LIGHT) == ([], ["left", "left"])
    # Both labels read "abcd": take them in order, not by their text
    _, ax, _, _ = _series_labels(fig)
    drawn = [t for t in ax.texts if t.get_text().strip() == "abcd"]
    assert [_mpl_line(ax, t) for t in drawn] == lines
    plotly_lines = [
        _plotly_line(a)
        for a in render.plotly(fig).layout.annotations
        if a.text == "abcd"
    ]
    assert plotly_lines == lines


def test_a_log_axis_estimates_its_spec_range_in_log_units():
    # 2000 of 1 to 10000: a fifth of the way linearly, so it would stay
    # left; four fifths of the way on the log axis, where it passes the edge
    fig = _numeric_labels(
        [2000], _LOG_X, x_range=(1, 10000), labels=["run changes"], scale="log"
    )
    assert common.mark_anchors(fig, fig.panels[0], theme.LIGHT) == ([], ["right"])
    _, ax, texts, notes = _series_labels(fig)
    assert texts["run changes"].get_ha() == notes["run changes"].xanchor == "right"
    assert _inside(ax, texts["run changes"])


def test_a_mark_a_log_axis_cannot_draw_keeps_line_0_and_the_left():
    # The rule at 0 takes no line: the label at 1.5 would collide with it
    # were it placed, and still stands on line 0. Nor does it widen the
    # range: the long label at 1.5 starts near the left edge and stays left
    long = "the first of the changes"
    fig = _numeric_labels(
        [0, 1.5, 1000], _LOG_X, labels=["zero", long, "end"], scale="log"
    )
    panel = fig.panels[0]
    assert common.mark_lines(fig, panel, theme.LIGHT) == ([], [0, 0, 0])
    assert common.mark_anchors(fig, panel, theme.LIGHT) == (
        [],
        ["left", "left", "right"],
    )
    _, ax, texts, notes = _series_labels(fig)
    for name in (long, "end"):
        assert texts[name].get_ha() == notes[name].xanchor
        assert _inside(ax, texts[name])


@pytest.mark.parametrize("data", [[0, 1, 10, 100, 1000], [-5, 1, 10, 100, 1000]])
@pytest.mark.parametrize("at", [700, 800])
def test_a_value_a_log_axis_cannot_draw_takes_no_part_in_its_range(data, at):
    # A 0 or a negative value is a gap on the log axis: taken into the
    # range, it would make the range infinite and leave the label left,
    # where matplotlib cuts it
    fig = _numeric_labels([at], {"a": data}, labels=["run changes"], scale="log")
    assert common.mark_anchors(fig, fig.panels[0], theme.LIGHT) == ([], ["right"])
    _, ax, texts, notes = _series_labels(fig)
    assert texts["run changes"].get_ha() == notes["run changes"].xanchor == "right"
    assert _inside(ax, texts["run changes"])


def test_a_span_label_past_the_right_edge_turns_on_both_renderers():
    fig = _numeric_labels([], {"a": [0, 100]})
    panel = fig.panels[0]
    panel.options["spans"] = [
        {"start": 98, "end": 100, "label": "abcd", "kind": "event"},
        {"start": 10, "end": 20, "label": "efgh", "kind": "gap"},
    ]
    assert common.mark_anchors(fig, panel, theme.LIGHT) == (["right", "left"], [])
    _, ax, texts, notes = _series_labels(fig)
    for name, anchor in (("abcd", "right"), ("efgh", "left")):
        assert texts[name].get_ha() == notes[name].xanchor == anchor
    assert _inside(ax, texts["abcd"])


def test_a_label_wider_than_its_panel_keeps_its_side():
    text = "x" * 80
    fig = _numeric_labels([98], {"a": [0, 100]}, labels=[text])
    assert common.mark_anchors(fig, fig.panels[0], theme.LIGHT) == ([], ["left"])
    _, _, texts, notes = _series_labels(fig)
    assert texts[text].get_ha() == notes[text].xanchor == "left"


def test_a_turned_label_takes_a_line_of_its_own_where_it_is_drawn():
    # Set left at 100, "late" would start after "erly" ends; turned, it
    # ends at 100 and runs back over "erly"
    fig = _numeric_labels([85, 100], {"a": [0, 100]}, labels=["erly", "late"])
    panel = fig.panels[0]
    assert common.mark_anchors(fig, panel, theme.LIGHT) == ([], ["left", "right"])
    assert common.mark_lines(fig, panel, theme.LIGHT) == ([], [0, 1])
    _, ax, texts, notes = _series_labels(fig)
    assert (
        not texts["erly"]
        .get_window_extent()
        .overlaps(texts["late"].get_window_extent())
    )
    for name, line in (("erly", 0), ("late", 1)):
        assert _mpl_line(ax, texts[name]) == _plotly_line(notes[name]) == line


def _long_table(columns: dict, figure_columns: int = 1) -> Figure:
    data = pd.DataFrame(columns)
    return Figure(
        "t",
        "T",
        panels=[Panel("table", encodings={"columns": list(data.columns)})]
        * figure_columns,
        data=data,
        columns=figure_columns,
    )


def test_numbers_too_wide_for_the_panel_are_hidden_not_cut():
    numbers = {f"n{i}": [123456789.123 + i, 987654321.5] for i in range(12)}
    fig = _long_table({"name": ["Malonic acid", "Iodide"], **numbers})
    _check_tables(fig)
    table = _drawn_tables(render.matplotlib(fig))[0]
    shown = {cell.get_text().get_text() for cell in table.get_celld().values()}
    assert common.HIDDEN_NUMBER in shown
    assert not any(
        text.endswith(common.ELLIPSIS) for text in shown if text[:1].isdigit()
    )


def test_a_narrow_text_column_keeps_room_for_its_ellipsis():
    fig = _long_table({"long": ["x" * 400, "y" * 400], "short": ["abcdef", "ghijkl"]})
    _check_tables(fig)
    table = _drawn_tables(render.matplotlib(fig))[0]
    for row in (1, 2):
        assert table[row, 1].get_text().get_text().endswith(common.ELLIPSIS)


def _numeric_labels(
    at: list[float],
    xs: dict[str, list[float]],
    x_range=None,
    share_x=False,
    columns=1,
    labels=None,
    scale=None,
) -> Figure:
    """Rules labelled ``abcd``, or by *labels*, at *at* over series on a
    number x, a panel per part of *xs*, on an x axis of *scale*."""
    frames = [pd.DataFrame({"x": v, "y": 1.0, "part": k}) for k, v in xs.items()]
    x_axis = {"range": x_range} if x_range else {}
    if scale:
        x_axis["scale"] = scale
    axes = {"x": x_axis} if x_axis else {}
    return Figure(
        "n",
        "N",
        panels=[
            Panel(
                "series",
                axes=axes,
                encodings={"x": "x", "y": "y"},
                options={
                    "rules": [
                        {"at": x, "label": label}
                        for x, label in zip(at, labels or ["abcd"] * len(at))
                    ]
                },
                where={"part": part},
            )
            for part in xs
        ],
        data=pd.concat(frames, ignore_index=True),
        share_x=share_x,
        columns=columns,
    )


@pytest.mark.parametrize(
    ("at", "xs", "x_range", "share_x", "columns", "lines"),
    [
        # 0 to 100 widened by a twentieth each side, 768 * 0.55 px: a label
        # of 4 characters and its space and gap is 9.92 units wide
        ([0, 10], {"a": [0, 100]}, None, False, 1, [0, 0]),
        ([0, 9.5], {"a": [0, 100]}, None, False, 1, [0, 1]),
        # The axis' own range, not the values'
        ([0, 50], {"a": [0, 100]}, (0, 1000), False, 1, [0, 1]),
        # A shared x spans every plotted panel's values
        ([0, 50], {"a": [0, 100], "b": [0, 1000]}, None, True, 1, [0, 1]),
        ([0, 50], {"a": [0, 100], "b": [0, 1000]}, None, False, 1, [0, 0]),
        # A label takes the first free line: the third clears both before it
        ([0, 1, 50], {"a": [0, 100]}, None, False, 1, [0, 1, 0]),
        # A lone panel in a two-column figure is laid out as wide as the
        # figure, not as one column of it
        ([0, 10], {"a": [0, 100]}, None, False, 2, [0, 0]),
    ],
)
def test_where_labels_collide_is_estimated_from_the_axis_and_the_text(
    at, xs, x_range, share_x, columns, lines
):
    fig = _numeric_labels(at, xs, x_range, share_x, columns)
    assert common.mark_lines(fig, fig.panels[0], theme.LIGHT) == ([], lines)


@pytest.mark.parametrize("share_x", [False, True])
def test_a_time_panel_with_no_rows_keeps_far_labels_on_the_first_line(share_x):
    times = pd.date_range("2026-07-01", periods=50, freq="h", tz=specs.ZONE)
    data = pd.DataFrame({"time": times, "y": 1.0, "part": "full"})
    rules = [
        {"at": times[0], "label": "one"},
        {"at": times[45], "label": "two"},
    ]
    fig = Figure(
        "e",
        "E",
        panels=[
            Panel(
                "series",
                encodings={"x": "time", "y": "y"},
                options={"rules": rules},
                where={"part": part},
            )
            for part in ("full", "empty")
        ],
        data=data,
        share_x=share_x,
    )
    for panel in fig.panels:
        assert common.mark_lines(fig, panel, theme.LIGHT) == ([], [0, 0])


def test_a_sticks_panel_makes_room_from_zero_where_its_sticks_stand():
    """Sticks all above the axis rise from zero: the range a moved label
    makes room in holds zero, widened a twentieth as the renderers widen
    it, and grows upwards only."""
    fig = specs.crowded()
    rows = fig.data[(fig.data["part"] == "mirror") & (fig.data["y"] > 0)]
    fig = Figure("up", "Up", panels=[fig.panels[0]], data=rows)
    low, high = common.label_places(fig, fig.panels[0], theme.LIGHT).y_range
    assert low == pytest.approx(-1000 / 20)
    plot = theme.LIGHT.layout.panel * common.PLOT_HEIGHT_SHARE
    line = theme.LIGHT.type.small * common.LINE_HEIGHT
    assert (high - 1000) / (high - low) * plot == pytest.approx(
        common.LABEL_OFFSET + 3 * line
    )
