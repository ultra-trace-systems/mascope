"""What both renderers compute alike, so a spec draws the same in each.

The colour and the display name of each group, the order of categories,
where a line breaks, which points carry labels and in which order they are
drawn, how big a marker is, how a number maps to a colour, which cells are
gaps, where a bar, its interval or a box stands, how a table cell reads,
where the subtitle and the notes wrap and which notes a figure prints: each
is decided here once, from the spec alone, and each renderer only draws the
result. A primitive that drifts between the backends is a bug (the note's
section 5); keeping the decisions here is what keeps them from drifting.

A time axis too: both renderers place a time at its instant, on an axis
where an hour is always as long, and take its ticks, their labels and the
hover's time texts from :func:`time_ticks` and :func:`time_texts`, written
in the column's zone; an axis a reader zooms, plotly's, also names the days
it shows (:func:`time_context`). ``time_ticks.js`` beside this module is
the same tick rule for a page, where a saved plotly figure ticks again on
zoom.

Pandas and NumPy only.
"""

import datetime
import math
import re
import textwrap
import zoneinfo
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from ..charts.spec import Figure, Panel, axis_kind
from . import theme as themes


#: The note a figure carries for a panel that asked for the raster mode.
RASTER_NOTE = (
    "{where} asks to be rasterised, which needs the [big] extra's datashader "
    "path; this version has none and draws it as marks."
)

#: A line of text's height, in multiples of its type size.
LINE_HEIGHT = 1.3

#: A character's mean width, in multiples of its type size, as the header
#: and the footer wrap: wide enough that a line of digits and capitals
#: still fits on either renderer.
CHAR_WIDTH = 0.62

#: CSS pixels the header's and the footer's text keep from the figure's
#: edges: plotly's left and right margins.
TEXT_MARGINS = 88.0


# --- groups and their colours ---------------------------------------------------


def label(value: Any) -> str:
    """A group's or a category's value as the text that names it."""
    if isinstance(value, (bool, np.bool_)):
        return "true" if value else "false"
    if isinstance(value, (float, np.floating)) and float(value).is_integer():
        return str(int(value))
    return str(value)


def ordered(column: pd.Series) -> list[Any]:
    """*column*'s distinct values in the order a renderer draws them: a
    categorical's categories in their order, those it holds; any other
    column's in the order they first appear. Missing values left out."""
    present = column.dropna()
    if isinstance(column.dtype, pd.CategoricalDtype):
        held = set(present.tolist())
        return [c for c in column.dtype.categories if c in held]
    return list(pd.unique(present))


def _grouping(fig: Figure, panel: Panel) -> list[str]:
    """The group names *panel* colours, in the order it draws them."""
    encodings = panel.encodings
    frame = fig.frame(panel)
    if panel.primitive == "series" and not isinstance(encodings["y"], str):
        return list(encodings["y"])
    column = None
    if panel.primitive in ("series", "sticks", "bars", "box"):
        column = encodings.get("group")
    elif panel.primitive == "scatter":
        colour = encodings.get("colour")
        if colour is not None and fig.kinds()[colour] != "number":
            column = colour
    if column is None:
        return []
    return [label(value) for value in ordered(frame[column])]


def _display(fig: Figure, panel: Panel) -> dict[str, str]:
    """The display names *panel* gives its groups: its ``name`` column's
    first value for each group, or for the lines of a list of y the option
    ``names``."""
    encodings = panel.encodings
    if panel.primitive == "series" and not isinstance(encodings["y"], str):
        return dict(panel.options.get("names") or {})
    name = encodings.get("name")
    if name is None:
        return {}
    column = encodings["colour" if panel.primitive == "scatter" else "group"]
    frame = fig.frame(panel)
    names: dict[str, str] = {}
    for group, display in zip(frame[column], frame[name]):
        if not (_missing(group) or _missing(display)):
            names.setdefault(label(group), str(display))
    return names


@dataclass(frozen=True)
class Colours:
    """The colour and the display name of every group of a figure: the
    same group, the same colour and the same name, in every panel.

    :ivar groups: Each group's colour, in the order the groups first
        appear.
    :ivar single: The colour of a panel that draws no groups.
    :ivar names: Each group's display name, where a panel gives one.
    """

    groups: dict[str, str]
    single: str
    names: dict[str, str]

    def of(self, group: str | None) -> str:
        return self.single if group is None else self.groups[group]

    def name(self, group: str) -> str:
        """What a legend or a hover text calls *group*: its display name,
        else the group's own value."""
        return self.names.get(group, group)


def colours(fig: Figure, theme: themes.Theme) -> Colours:
    """Each group's colour across *fig*: the colour a panel's ``colours``
    option names for it (the first panel that names one), else the next
    categorical colour, in the order the groups first appear panel by
    panel; and its display name, the first panel's that gives one."""
    named: dict[str, str] = {}
    names: dict[str, str] = {}
    order: list[str] = []
    for panel in fig.panels:
        tokens = panel.options.get("colours") or {}
        for group in _grouping(fig, panel):
            if group not in order:
                order.append(group)
            if group in tokens and group not in named:
                named[group] = theme.token(tokens[group])
        for group, display in _display(fig, panel).items():
            names.setdefault(group, display)
    groups = {}
    palette = theme.categorical
    index = 0
    for group in order:
        if group in named:
            groups[group] = named[group]
        else:
            groups[group] = palette[index % len(palette)]
            index += 1
    return Colours(groups=groups, single=palette[0], names=names)


# --- numbers --------------------------------------------------------------------


def numbers(column: pd.Series) -> np.ndarray:
    """A number column as floats, a missing value NaN: a copy, which a
    caller may write."""
    values = pd.to_numeric(column, errors="coerce")
    return np.array(values.to_numpy(dtype="float64", na_value=np.nan), copy=True)


def on_scale(values: np.ndarray, scale: str) -> np.ndarray:
    """*values* as an axis of *scale* draws them: on a log axis a value that
    is not positive is a gap."""
    if scale != "log":
        return values
    out = values.astype("float64", copy=True)
    with np.errstate(invalid="ignore"):
        out[~(out > 0)] = np.nan
    return out


def runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """The ``[start, stop)`` of every run of True in *mask*."""
    mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        return []
    padded = np.concatenate([[False], mask, [False]])
    change = np.flatnonzero(padded[1:] != padded[:-1])
    return list(zip(change[::2].tolist(), change[1::2].tolist()))


def isolated(values: np.ndarray) -> np.ndarray:
    """Where a value stands alone between gaps: a line through it would
    draw nothing, so it is drawn as a point."""
    finite = np.isfinite(values)
    before = np.concatenate([[False], finite[:-1]])
    after = np.concatenate([finite[1:], [False]])
    return finite & ~before & ~after


def top(values: np.ndarray, n: int) -> np.ndarray:
    """The positions of the *n* largest finite *values*, largest first, a
    tie in the order the values come."""
    if n <= 0:
        return np.array([], dtype=int)
    finite = np.flatnonzero(np.isfinite(values))
    ranked = finite[np.argsort(-values[finite], kind="stable")]
    return ranked[:n]


def sizes(values: np.ndarray, theme: themes.Theme) -> np.ndarray:
    """Marker diameters in CSS pixels, each marker's area in proportion to
    its value: the largest value at the theme's largest size, the rest by
    the square root of their share of it. A value whose marker would be
    smaller than the theme's smallest, and a missing, zero or negative
    one, is drawn at the smallest."""
    low = theme.marks.size_min
    positive = np.isfinite(values) & (values > 0)
    out = np.full(len(values), low, dtype="float64")
    if positive.any():
        out[positive] = _diameters(values[positive], values[positive].max(), theme)
    return out


def _diameters(values: np.ndarray, peak: float, theme: themes.Theme) -> np.ndarray:
    marks = theme.marks
    return np.maximum(marks.size_min, marks.size_max * np.sqrt(values / peak))


def size_legend(values: np.ndarray, theme: themes.Theme) -> list[tuple[float, float]]:
    """The size legend of *values*: up to three round values (1, 2 or 5
    times a power of ten), the largest at or under the largest value, then
    the round values at or under a quarter and a sixteenth of it, each with
    its diameter. A round value too small to draw above the smallest size
    is left out."""
    positive = values[np.isfinite(values) & (values > 0)]
    if not positive.size:
        return []
    peak = float(positive.max())
    top = _round_under(peak)
    out: list[tuple[float, float]] = []
    for share in (1, 4, 16):
        value = _round_under(top / share)
        diameter = float(_diameters(np.array([value]), peak, theme)[0])
        if diameter > theme.marks.size_min:
            out.append((value, diameter))
    return out


def _round_under(value: float) -> float:
    """The largest of 1, 2 and 5 times a power of ten at or under
    *value*."""
    power = 10.0 ** math.floor(math.log10(value))
    for multiple in (5, 2, 1):
        if multiple * power <= value * (1 + 1e-9):
            return multiple * power
    return power / 2  # pragma: no cover - floor(log10) puts 1x at or under


def number_text(value: float) -> str:
    """A number as a legend shows it: ``50000``, ``2e7``, ``0.001``."""
    return _power_text(value)


# --- colour scales --------------------------------------------------------------


@dataclass(frozen=True)
class ColourScale:
    """A number's colour: the values on the scale (log10 of them on a log
    scale), the scale's ends, the colour stops, and the ticks of a log
    scale's bar as ``(position, text)``."""

    values: np.ndarray
    low: float
    high: float
    stops: tuple[str, ...]
    ticks: tuple[tuple[float, str], ...]
    title: str

    def colour(self, value: float) -> str | None:
        """The colour of a value on the scale; None for a gap."""
        if not math.isfinite(value):
            return None
        share = (value - self.low) / (self.high - self.low)
        return themes.interpolate(self.stops, share)


def colour_scale(
    values: np.ndarray,
    panel: Panel,
    theme: themes.Theme,
    palette: str = "sequential",
) -> ColourScale:
    """The colour scale of *values* as *panel*'s ``colour`` axis says: its
    scale, its range, and for a diverging palette its centre (the option
    ``centre``; 0, or 1 on a log scale, without it), which the scale's ends
    stand around evenly."""
    axis = panel.axes.colour
    log = axis.scale == "log"
    scaled = np.log10(on_scale(values, "log")) if log else values.astype("float64")
    finite = scaled[np.isfinite(scaled)]
    if axis.range is not None:
        low, high = (math.log10(end) if log else end for end in axis.range)
    elif palette == "diverging":
        centre = panel.options.get("centre")
        if centre is None:
            centre = 1.0 if log else 0.0
        if log and centre <= 0:
            centre = 1.0
        middle = math.log10(centre) if log else centre
        reach = float(np.max(np.abs(finite - middle))) if finite.size else 0.0
        reach = reach or 1.0
        low, high = middle - reach, middle + reach
    elif finite.size:
        low, high = float(finite.min()), float(finite.max())
    else:
        low, high = 0.0, 1.0
    if not high > low:
        low, high = low - 0.5, high + 0.5
    ticks = _log_ticks(low, high) if log else ()
    return ColourScale(
        values=scaled,
        low=low,
        high=high,
        stops=theme.palette(palette),
        ticks=ticks,
        title=axis.label,
    )


def _log_ticks(low: float, high: float) -> tuple[tuple[float, str], ...]:
    """Ticks of a log scale from *low* to *high* (log10): the powers of ten,
    and 2 and 5 times them when fewer than two powers fall inside."""
    decades = range(math.ceil(low - 1e-9), math.floor(high + 1e-9) + 1)
    multiples = (1,) if len(decades) >= 2 else (1, 2, 5)
    ticks = []
    for k in range(math.floor(low) - 1, math.ceil(high) + 1):
        for m in multiples:
            at = k + math.log10(m)
            if low - 1e-9 <= at <= high + 1e-9:
                ticks.append((at, _power_text(m * 10.0**k)))
    return tuple(ticks)


def _power_text(value: float) -> str:
    if 1e-3 <= value < 1e6:
        return f"{value:g}"
    exponent = math.floor(math.log10(value) + 1e-9)
    mantissa = value / 10**exponent
    return f"{mantissa:g}e{exponent}"


# --- grids -----------------------------------------------------------------------


@dataclass(frozen=True)
class Grid:
    """A heatmap's cells: the x and y values in drawing order (times and
    numbers ascending, categories in :func:`ordered`'s order), the value of
    each cell, NaN where the frame has none, and which cells are gaps. A
    cell the frame repeats keeps its last row.

    Two kinds of empty cell draw differently: a gap (the ``gap`` column is
    true: no samples there) in the theme's gap style, whatever its value;
    a cell with samples and no value, or with no row at all, blank.

    On a log axis a value that is not positive is no row or column of the
    grid, as it is a gap in a series: its cells are not drawn."""

    xs: list[Any]
    ys: list[Any]
    values: np.ndarray
    gaps: np.ndarray


def grid(fig: Figure, panel: Panel) -> Grid:
    frame = fig.frame(panel)
    kinds = fig.kinds()
    x, y, value = (panel.encodings[name] for name in ("x", "y", "value"))
    xs, x_at = _axis_values(frame[x], kinds[x], panel.axes.x.scale)
    ys, y_at = _axis_values(frame[y], kinds[y], panel.axes.y.scale)
    values = np.full((len(ys), len(xs)), np.nan)
    present = (x_at >= 0) & (y_at >= 0)
    values[y_at[present], x_at[present]] = numbers(frame[value])[present]
    gaps = np.zeros(values.shape, dtype=bool)
    if "gap" in panel.encodings:
        flagged = present & flags(frame[panel.encodings["gap"]])
        gaps[y_at[flagged], x_at[flagged]] = True
        values[gaps] = np.nan
    return Grid(xs=xs, ys=ys, values=values, gaps=gaps)


def flags(column: pd.Series) -> np.ndarray:
    """A boolean column as a mask, a missing value false."""
    return (
        column.astype(object)
        .map(lambda v: v is True or v is np.True_)
        .to_numpy(dtype=bool)
    )


def _axis_values(
    column: pd.Series, kind: str, scale: str
) -> tuple[list[Any], np.ndarray]:
    if kind in ("time", "number"):
        distinct = column.dropna().drop_duplicates().sort_values()
        if scale == "log":
            distinct = distinct[distinct > 0]
    else:
        distinct = pd.Series(ordered(column), dtype=object)
    index = pd.Index(distinct.tolist())
    at = index.get_indexer(column.tolist())
    return distinct.tolist(), np.asarray(at)


def edges(centres: np.ndarray, scale: str = "linear") -> np.ndarray:
    """The edges of cells centred on *centres* (ascending), as plotly.js
    places a heatmap's cells (``makeBoundArray``): halfway between two
    centres, and half a step out at the ends. On a log axis (*centres* all
    positive) halfway is in log space, the geometric mean of the two.

    A lone cell is :func:`lone_width` wide, centred on its value."""
    centres = np.asarray(centres, dtype="float64")
    if len(centres) == 1:
        half = lone_width(centres[0], scale) / 2
        return np.array([centres[0] - half, centres[0] + half])
    if scale == "log":
        return 10.0 ** edges(np.log10(centres))
    if len(centres) == 0:
        return np.array([0.0, 1.0])
    middle = (centres[:-1] + centres[1:]) / 2
    first = centres[0] - (middle[0] - centres[0])
    last = centres[-1] + (centres[-1] - middle[-1])
    return np.concatenate([[first], middle, [last]])


def lone_width(centre: float, scale: str) -> float:
    """The width of a lone cell, which has no neighbour to share an edge
    with: one unit on a linear axis, plotly.js's default, and on a log axis
    its centre, so that it runs from half its centre to one and a half
    times it, wholly on the axis."""
    return float(centre) if scale == "log" else 1.0


# --- strips ------------------------------------------------------------------------


@dataclass(frozen=True)
class Strip:
    """A strip's rows, top to bottom, and its cells: ``row`` (its index),
    ``start`` and ``end`` (times), ``colour`` (None where the row has no
    value there, which is drawn as no cell) and ``marked``."""

    rows: list[str]
    cells: pd.DataFrame
    scale: ColourScale | None
    width: pd.Timedelta


def strip(fig: Figure, panel: Panel, theme: themes.Theme) -> Strip:
    """A strip's cells: one per row of the frame, as wide as the ``width``
    option, else the smallest step between two of the frame's times (an
    hour when it has one time). A row with a ``value`` has a cell where the
    value is positive, shaded on the sequential palette; without one, every
    row of the frame is a cell in the first categorical colour."""
    frame = fig.frame(panel)
    x, y = panel.encodings["x"], panel.encodings["y"]
    rows = [label(value) for value in ordered(frame[y])]
    width = _strip_width(frame[x], panel.options.get("width"))
    keep = frame[y].notna().to_numpy() & frame[x].notna().to_numpy()
    frame = frame[keep]
    row = pd.Index(rows).get_indexer([label(value) for value in frame[y]])
    scale = None
    if "value" in panel.encodings:
        values = numbers(frame[panel.encodings["value"]])
        present = np.isfinite(values) & (values > 0)
        scale = colour_scale(np.where(present, values, np.nan), panel, theme)
        cell_colours = [scale.colour(v) for v in scale.values]
    else:
        cell_colours = [theme.categorical[0]] * len(frame)
    marked = (
        frame[panel.encodings["mark"]].fillna(False).to_numpy(dtype=bool)
        if "mark" in panel.encodings
        else np.zeros(len(frame), dtype=bool)
    )
    start = frame[x].reset_index(drop=True)
    cells = pd.DataFrame(
        {
            "row": row,
            "start": start,
            "end": start + width,
            "colour": pd.Series(cell_colours, dtype=object),
            "marked": marked,
        }
    )
    return Strip(rows=rows, cells=cells, scale=scale, width=width)


def _strip_width(times: pd.Series, option: str | None) -> pd.Timedelta:
    if option is not None:
        return pd.Timedelta(pd.tseries.frequencies.to_offset(option))
    distinct = times.dropna().drop_duplicates().sort_values()
    steps = distinct.diff().dropna()
    steps = steps[steps > pd.Timedelta(0)]
    return steps.min() if len(steps) else pd.Timedelta("1h")


# --- bars and boxes ------------------------------------------------------------------


@dataclass(frozen=True)
class Places:
    """Where a categorical panel's marks stand: the categories in order
    (their position is their index), the groups in order (one None for a
    panel without), and each group's offset from its category and width."""

    categories: list[str]
    groups: list[str | None]
    offsets: list[float]
    width: float


def places(fig: Figure, panel: Panel, theme: themes.Theme) -> Places:
    """Categories side by side, the groups of one category side by side in
    the theme's bar width, or on one another for stacked bars."""
    frame = fig.frame(panel)
    categories = [label(v) for v in ordered(frame[panel.encodings["x"]])]
    group = panel.encodings.get("group")
    groups: list[str | None] = (
        [label(v) for v in ordered(frame[group])] if group else [None]
    )
    total = theme.marks.bar_width
    if panel.options.get("stack") or len(groups) == 1:
        return Places(categories, groups, [0.0] * len(groups), total)
    width = total / len(groups)
    offsets = [(i - (len(groups) - 1) / 2) * width for i in range(len(groups))]
    return Places(categories, groups, offsets, width)


def rows_of(frame: pd.DataFrame, panel: Panel, group: str | None) -> pd.DataFrame:
    """The rows of *frame* in *group* (every row for None)."""
    column = panel.encodings.get("group")
    if group is None or column is None:
        return frame
    return frame[[label(v) == group for v in frame[column]]]


def bars(fig: Figure, panel: Panel, theme: themes.Theme) -> tuple[Places, pd.DataFrame]:
    """Every bar: its ``group``, ``position`` (category index plus the
    group's offset), ``category``, ``bottom``, ``height``, and the ends of
    its interval, ``lo`` and ``hi`` (NaN without them). A category's last
    row in a group gives its bar, a bar without a height none; a stacked
    bar sits on the group before it on its side of zero."""
    place = places(fig, panel, theme)
    frame = fig.frame(panel)
    x = panel.encodings["x"]
    stack = panel.options.get("stack")
    up = np.zeros(len(place.categories))
    down = np.zeros(len(place.categories))
    records = []
    for group, offset in zip(place.groups, place.offsets):
        rows = rows_of(frame, panel, group)
        by_category = {label(v): i for i, v in enumerate(rows[x])}
        values = numbers(rows[panel.encodings["y"]])
        lo = numbers(rows[panel.encodings["lo"]]) if "lo" in panel.encodings else None
        hi = numbers(rows[panel.encodings["hi"]]) if "hi" in panel.encodings else None
        for c, category in enumerate(place.categories):
            if category not in by_category:
                continue
            i = by_category[category]
            height = values[i]
            if not math.isfinite(height):
                continue
            bottom = 0.0
            if stack:
                if height >= 0:
                    bottom, up[c] = up[c], up[c] + height
                else:
                    bottom, down[c] = down[c], down[c] + height
            records.append(
                {
                    "group": group,
                    "category": category,
                    "position": c + offset,
                    "bottom": bottom,
                    "height": height,
                    "lo": lo[i] if lo is not None else np.nan,
                    "hi": hi[i] if hi is not None else np.nan,
                }
            )
    columns = ["group", "category", "position", "bottom", "height", "lo", "hi"]
    return place, pd.DataFrame(records, columns=columns)


def intervals(bars: pd.DataFrame) -> pd.DataFrame:
    """The intervals of *bars* (:func:`bars`) both renderers draw: from lo
    to hi wherever both are numbers, whether or not the interval holds the
    bar's top, as ``position``, ``middle`` and ``half`` (its half width,
    never negative)."""
    lo, hi = bars["lo"].to_numpy(dtype=float), bars["hi"].to_numpy(dtype=float)
    drawn = np.isfinite(lo) & np.isfinite(hi)
    return pd.DataFrame(
        {
            "position": bars["position"].to_numpy(dtype=float)[drawn],
            "middle": (lo[drawn] + hi[drawn]) / 2,
            "half": np.abs(hi[drawn] - lo[drawn]) / 2,
        }
    )


#: The statistics of a box, by encoding.
BOX_STATS = ("q1", "median", "q3", "lo", "hi")


def boxes(
    fig: Figure, panel: Panel, theme: themes.Theme
) -> tuple[Places, pd.DataFrame]:
    """Every box: its ``group``, ``category``, ``position``, its
    statistics (``q1``, ``median``, ``q3``, ``lo``, ``hi``, ``mean``, NaN
    without one) and whether it is ``hollow``. A box missing any of the
    five is not drawn."""
    place = places(fig, panel, theme)
    frame = fig.frame(panel)
    x = panel.encodings["x"]
    records = []
    for group, offset in zip(place.groups, place.offsets):
        rows = rows_of(frame, panel, group)
        stats = {name: numbers(rows[panel.encodings[name]]) for name in BOX_STATS}
        mean = (
            numbers(rows[panel.encodings["mean"]])
            if "mean" in panel.encodings
            else None
        )
        hollow = (
            flags(rows[panel.encodings["hollow"]])
            if "hollow" in panel.encodings
            else np.zeros(len(rows), dtype=bool)
        )
        by_category = {label(v): i for i, v in enumerate(rows[x])}
        for c, category in enumerate(place.categories):
            if category not in by_category:
                continue
            i = by_category[category]
            values = {name: stats[name][i] for name in BOX_STATS}
            if not all(math.isfinite(v) for v in values.values()):
                continue
            records.append(
                {
                    "group": group,
                    "category": category,
                    "position": c + offset,
                    **values,
                    "mean": mean[i] if mean is not None else np.nan,
                    "hollow": bool(hollow[i]),
                }
            )
    columns = ["group", "category", "position", *BOX_STATS, "mean", "hollow"]
    return place, pd.DataFrame(records, columns=columns)


# --- lines -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    """One line of a series panel, in x order: its group (None for a panel
    without), its x, its y and its band (None without one), each value a
    gap where the axis cannot draw it."""

    group: str | None
    x: pd.Series
    y: np.ndarray
    lo: np.ndarray | None
    hi: np.ndarray | None


def lines(fig: Figure, panel: Panel) -> list[Line]:
    """A series panel's lines: one per column of a list of y, else one per
    group, else one."""
    frame = fig.frame(panel)
    encodings = panel.encodings
    x = encodings["x"]
    scale = panel.axes.y.scale
    frame = frame.sort_values(x, kind="stable")
    if not isinstance(encodings["y"], str):
        return [
            Line(
                group=column,
                x=frame[x].reset_index(drop=True),
                y=on_scale(numbers(frame[column]), scale),
                lo=None,
                hi=None,
            )
            for column in encodings["y"]
        ]
    if "group" in encodings:
        column = frame[encodings["group"]]
        names = [label(v) if not _missing(v) else None for v in column]
        parts = [
            (name, frame[[n == name for n in names]])
            for name in (label(v) for v in ordered(column))
        ]
    else:
        parts = [(None, frame)]
    out = []
    for name, rows in parts:
        band = "lo" in encodings
        out.append(
            Line(
                group=name,
                x=rows[x].reset_index(drop=True),
                y=on_scale(numbers(rows[encodings["y"]]), scale),
                lo=on_scale(numbers(rows[encodings["lo"]]), scale) if band else None,
                hi=on_scale(numbers(rows[encodings["hi"]]), scale) if band else None,
            )
        )
    return out


def _missing(value: Any) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


# --- points and sticks ------------------------------------------------------------------


@dataclass(frozen=True)
class Points:
    """A scatter panel's points and what explains them.

    :ivar points: One row per point both of whose axes can draw it, in
        drawing order: with a ``size``, the largest first, so that it lies
        behind the smaller. ``x``, ``y``, ``diameter`` (CSS pixels),
        ``colour``, ``hollow``, ``group`` (its colour group, None without)
        and ``text`` (its hover text: its label, then its group's name).
    :ivar scale: The colour scale of a colour by number, else None.
    :ivar groups: The colour groups the panel draws, in legend order.
    :ivar sizes: The size legend (:func:`size_legend`), empty without a
        size.
    """

    points: pd.DataFrame
    scale: ColourScale | None
    groups: list[str]
    sizes: list[tuple[float, float]]


def points(fig: Figure, panel: Panel, theme: themes.Theme, colours: Colours) -> Points:
    frame = fig.frame(panel)
    encodings = panel.encodings
    n = len(frame)
    x = on_scale(numbers(frame[encodings["x"]]), panel.axes.x.scale)
    y = on_scale(numbers(frame[encodings["y"]]), panel.axes.y.scale)
    legend: list[tuple[float, float]] = []
    if "size" in encodings:
        values = numbers(frame[encodings["size"]])
        diameters = sizes(values, theme)
        legend = size_legend(values, theme)
    else:
        diameters = np.full(n, theme.marks.marker, dtype="float64")
    colour = encodings.get("colour")
    scale = None
    groups: list[str] = []
    group_of: list[str | None] = [None] * n
    if colour is not None and fig.kinds()[colour] == "number":
        scale = colour_scale(
            numbers(frame[colour]), panel, theme, panel.options["palette"]
        )
        tints = [scale.colour(v) or theme.muted for v in scale.values]
    elif colour is not None:
        group_of = [None if _missing(v) else label(v) for v in frame[colour]]
        groups = [label(v) for v in ordered(frame[colour])]
        tints = [theme.muted if g is None else colours.of(g) for g in group_of]
    else:
        tints = [colours.single] * n
    hollow = (
        flags(frame[encodings["hollow"]])
        if "hollow" in encodings
        else np.zeros(n, dtype=bool)
    )
    labels = (
        [None if _missing(v) else label(v) for v in frame[encodings["label"]]]
        if "label" in encodings
        else [None] * n
    )
    texts = [
        " \u00b7 ".join(part for part in (text, g and colours.name(g)) if part)
        for text, g in zip(labels, group_of)
    ]
    table = pd.DataFrame(
        {
            "x": x,
            "y": y,
            "diameter": diameters,
            "colour": pd.Series(tints, dtype=object),
            "hollow": hollow,
            "group": pd.Series(group_of, dtype=object),
            "text": pd.Series(texts, dtype=object),
        }
    )
    table = table[np.isfinite(x) & np.isfinite(y)]
    if "size" in encodings:
        table = table.sort_values("diameter", ascending=False, kind="stable")
    return Points(
        points=table.reset_index(drop=True), scale=scale, groups=groups, sizes=legend
    )


def sticks(
    fig: Figure, panel: Panel, theme: themes.Theme, colours: Colours
) -> pd.DataFrame:
    """A sticks panel's sticks, each a line from zero to its y: ``x``,
    ``y``, ``colour``, ``group`` (None without), ``marked`` and ``hover``
    (its ``hover`` text, None without). A stick takes its group's colour;
    with ``by_sign`` one at or above zero takes the diverging ramp's high
    end and one below it its low end. A stick without an x or a y is not
    drawn."""
    frame = fig.frame(panel)
    encodings = panel.encodings
    x = numbers(frame[encodings["x"]])
    y = numbers(frame[encodings["y"]])
    group_of: list[str | None] = [None] * len(frame)
    if panel.options.get("by_sign"):
        high, low = theme.token("diverging.high"), theme.token("diverging.low")
        tints = [high if v >= 0 else low for v in y]
    elif "group" in encodings:
        group_of = [
            None if _missing(v) else label(v) for v in frame[encodings["group"]]
        ]
        tints = [theme.muted if g is None else colours.of(g) for g in group_of]
    else:
        tints = [colours.single] * len(frame)
    marked = (
        flags(frame[encodings["mark"]])
        if "mark" in encodings
        else np.zeros(len(frame), dtype=bool)
    )
    table = pd.DataFrame(
        {
            "x": x,
            "y": y,
            "colour": pd.Series(tints, dtype=object),
            "group": pd.Series(group_of, dtype=object),
            "marked": marked,
            "hover": pd.Series(_hovers(frame, panel), dtype=object),
        }
    )
    return table[np.isfinite(x) & np.isfinite(y)].reset_index(drop=True)


def _hovers(frame: pd.DataFrame, panel: Panel) -> list[str | None]:
    """Each row's ``hover`` text, None where it has none or the panel no
    such encoding."""
    column = panel.encodings.get("hover")
    if column is None:
        return [None] * len(frame)
    return [None if _missing(v) else str(v) for v in frame[column]]


# --- labels -------------------------------------------------------------------------------


def labelled(fig: Figure, panel: Panel) -> pd.DataFrame:
    """The points a scatter or sticks panel labels: the ``top_n`` largest,
    by size where it has one, by |y| for sticks, else by y; ``x``, ``y``,
    ``text`` and ``hover`` (the row's ``hover`` text, None without)."""
    n = panel.options.get("top_n", 0)
    encodings = panel.encodings
    if not n or "label" not in encodings:
        return pd.DataFrame({"x": [], "y": [], "text": [], "hover": []})
    frame = fig.frame(panel)
    x = on_scale(numbers(frame[encodings["x"]]), panel.axes.x.scale)
    y = on_scale(numbers(frame[encodings["y"]]), panel.axes.y.scale)
    if "size" in encodings:
        by = numbers(frame[encodings["size"]])
    elif panel.primitive == "sticks":
        by = np.abs(y)
    else:
        by = y.copy()
    by[~(np.isfinite(x) & np.isfinite(y))] = np.nan
    texts = frame[encodings["label"]]
    chosen = [i for i in top(by, n) if not _missing(texts.iloc[i])]
    hovers = _hovers(frame, panel)
    return pd.DataFrame(
        {
            "x": x[chosen],
            "y": y[chosen],
            "text": [label(texts.iloc[i]) for i in chosen],
            "hover": pd.Series([hovers[i] for i in chosen], dtype=object),
        }
    )


#: The lines a point's label may move out from its first place, when it
#: would print over a label placed before it.
LABEL_MOVES = 2

#: The line of a label that is not drawn (:func:`label_places`).
DROPPED = -1

#: CSS pixels between a mark and its label's first line: 4 points.
LABEL_OFFSET = 16 / 3

#: CSS pixels two labels' line boxes may share upright: less than the
#: leading a line's height keeps above its text.
LABEL_SLACK = 1.0

#: The share of a panel's height its plot is estimated to take: the rest
#: goes to its title and its x axis' ticks and title. Low, so that two
#: labels the estimate keeps apart are apart when drawn.
PLOT_HEIGHT_SHARE = 0.7


@dataclass(frozen=True)
class LabelPlaces:
    """Where a scatter or sticks panel's labels stand.

    :ivar labels: :func:`labelled`'s rows in its order, each with its
        ``line`` (0 at its mark, as far as :data:`LABEL_MOVES` out, or
        :data:`DROPPED`) and whether it moves ``down``: a label of a stick
        under the axis, whose further lines are below its tip.
    :ivar y_range: The y range the panel takes so that a moved label is not
        cut off, in the axis' units (``log10`` of them on a log axis), or
        None to keep the renderer's own: no label moved, or the spec sets
        the range.
    """

    labels: pd.DataFrame
    y_range: tuple[float, float] | None


def label_shift(line: int, down: bool, theme: themes.Theme) -> tuple[float, str]:
    """How far a label on *line* stands from its mark, in CSS pixels up
    (down when negative), and the edge of its text there, ``"bottom"`` or
    ``"top"``. Line 0 stands :data:`LABEL_OFFSET` above its mark; each
    further line a line's height further out: up, or for a label that
    moves *down* below its mark."""
    height = theme.type.small * LINE_HEIGHT
    if not down or line == 0:
        return LABEL_OFFSET + line * height, "bottom"
    return -(LABEL_OFFSET + (line - 1) * height), "top"


def label_places(fig: Figure, panel: Panel, theme: themes.Theme) -> LabelPlaces:
    """The line each of :func:`labelled`'s labels is drawn on, or that it
    is dropped, alike for both renderers.

    Labels are placed in :func:`labelled`'s order, the largest mark first.
    A label whose box would print over one already placed moves a line
    further from its mark (:func:`label_shift`), up to :data:`LABEL_MOVES`
    lines; if it still would, it is dropped: the weaker mark gives way. A
    label keeps its mark's x. Its box is estimated as a span's label's is
    (:func:`text_width`, the plot's width from :func:`_x_pixels`), and the
    plot's height as :data:`PLOT_HEIGHT_SHARE` of the panel's.

    The boxes are placed on the y range that leaves room for
    :data:`LABEL_MOVES` more lines beyond the outermost labelled mark; a
    panel where a label moves takes that range, one where none does keeps
    its own, on which its labels stand further apart still."""
    labels = labelled(fig, panel).reset_index(drop=True)
    down = (
        labels["y"].to_numpy(dtype=float) < 0
        if panel.primitive == "sticks"
        else np.zeros(len(labels), dtype=bool)
    )
    labels["down"] = down
    labels["line"] = 0
    if len(labels) < 2:
        return LabelPlaces(labels, None)
    size = theme.type.small
    x = labels["x"].to_numpy(dtype=float)
    y = labels["y"].to_numpy(dtype=float)
    if panel.axes.x.scale == "log":
        x = np.log10(x)
    if panel.axes.y.scale == "log":
        y = np.log10(y)
    low, scale, _ = _x_pixels(fig, panel, theme, [])
    height = theme.layout.panel * PLOT_HEIGHT_SHARE
    spec = panel.axes.y.range
    if spec is not None:
        y_low, y_high = (float(end) for end in spec)
        if panel.axes.y.scale == "log":
            y_low, y_high = math.log10(y_low), math.log10(y_high)
        room = None
    else:
        y_low, y_high = room = _label_room(fig, panel, y, down, height, theme)
    y_scale = height / (y_high - y_low) if y_high > y_low else 0.0
    placed: list[tuple[float, float, float, float]] = []
    lines = []
    for at, tip, text, lower in zip(x, y, labels["text"], down):
        centre = (at - low) * scale
        half = text_width(text, size) / 2
        line = DROPPED
        for move in range(LABEL_MOVES + 1):
            box = _label_box(centre, half, (tip - y_low) * y_scale, move, lower, theme)
            if not any(_overlap(box, other) for other in placed):
                placed.append(box)
                line = move
                break
        lines.append(line)
    labels["line"] = lines
    moved = any(line > 0 for line in lines)
    return LabelPlaces(labels, room if moved else None)


def _label_box(
    centre: float, half: float, tip: float, line: int, down: bool, theme: themes.Theme
) -> tuple[float, float, float, float]:
    """A label's estimated box, ``(left, right, bottom, top)`` in CSS
    pixels, centred on *centre*, on *line* from its mark at *tip*."""
    height = theme.type.small * LINE_HEIGHT
    shift, edge = label_shift(line, down, theme)
    bottom = tip + shift if edge == "bottom" else tip + shift - height
    return (centre - half, centre + half, bottom, bottom + height)


def _overlap(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    """Whether two label boxes print over one another, or stand less than
    :data:`MARK_GAP` apart side by side. Boxes a line's height tall that
    share less than :data:`LABEL_SLACK` of it do not: a line's leading
    holds no text, so two labels on neighbouring lines of marks of nearly
    one height stand apart."""
    return (
        a[0] < b[1] + MARK_GAP
        and b[0] < a[1] + MARK_GAP
        and a[2] < b[3] - LABEL_SLACK
        and b[2] < a[3] - LABEL_SLACK
    )


def _label_room(
    fig: Figure,
    panel: Panel,
    tips: np.ndarray,
    down: np.ndarray,
    height: float,
    theme: themes.Theme,
) -> tuple[float, float]:
    """The y range, in the axis' units, that holds *panel*'s marks as the
    renderers widen them (a twentieth each side) and leaves room beyond
    each labelled mark at *tips* for its label's first line and
    :data:`LABEL_MOVES` more: above the mark, and below it too for one
    that moves *down*, on a plot *height* CSS pixels tall."""
    values = fig.frame(panel)[panel.encodings["y"]]
    values = on_scale(numbers(values), panel.axes.y.scale)
    if panel.axes.y.scale == "log":
        values = np.log10(values)
    values = values[np.isfinite(values)]
    ends = [float(values.min()), float(values.max())] if values.size else []
    if panel.primitive == "sticks":
        ends.append(0.0)  # a stick stands on zero, on a linear axis
    ends += [float(t) for t in tips]
    low, high = min(ends), max(ends)
    pad = (high - low) / 20 if high > low else 0.5
    low, high = low - pad, high + pad
    line = theme.type.small * LINE_HEIGHT
    up_share = (LABEL_OFFSET + (LABEL_MOVES + 1) * line) / height
    down_share = (LABEL_OFFSET + LABEL_MOVES * line) / height
    ups, downs = tips[~down], tips[down]
    if up_share + (down_share if downs.size else 0.0) >= 0.9:
        return low, high  # a panel too short to make room in
    span = high - low
    for _ in range(200):
        top = max([high, *(float(t) + up_share * span for t in ups)])
        bottom = min([low, *(float(t) - down_share * span for t in downs)])
        if top - bottom <= span * (1 + 1e-12):
            break
        span = top - bottom
    return bottom, top


# --- tables ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Table:
    """A table panel as text: its headers, its rows, which columns are
    numbers (set to the right), which rows are marked (shaded), and how
    many rows the frame had."""

    headers: list[str]
    rows: list[list[str]]
    numeric: list[bool]
    total: int
    marked: list[bool]


def table(fig: Figure, panel: Panel) -> Table:
    """A table's cells: each column formatted by its ``formats`` entry
    (numbers ``g``, integers ``d`` without one; a number formatted ``d``
    rounded to a whole one first), a time to the minute in its zone (to
    the second when one has seconds), a boolean ``yes`` or ``no``, a
    missing value empty; at most ``max_rows`` rows when it is not 0."""
    frame = fig.frame(panel)
    columns = panel.encodings["columns"]
    headers = panel.options.get("headers") or {}
    formats = panel.options.get("formats") or {}
    limit = panel.options.get("max_rows") or 0
    shown = frame.iloc[:limit] if limit else frame
    kinds = fig.kinds()
    cells = [
        _cells(shown[column], kinds[column], formats.get(column)) for column in columns
    ]
    marked = (
        flags(shown[panel.encodings["mark"]]).tolist()
        if "mark" in panel.encodings
        else [False] * len(shown)
    )
    return Table(
        headers=[headers.get(column, column) for column in columns],
        rows=[list(row) for row in zip(*cells)] if cells else [],
        numeric=[kinds[column] == "number" for column in columns],
        total=len(frame),
        marked=marked,
    )


def _cells(column: pd.Series, kind: str, spec: str | None) -> list[str]:
    if kind == "time":
        seconds = any(
            v is not pd.NaT and (v.second or v.microsecond or v.nanosecond)
            for v in column
        )
        pattern = "%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M"
        return ["" if v is pd.NaT else v.strftime(pattern) for v in column]
    out = []
    for value in column.astype(object):
        if _missing(value):
            out.append("")
        elif kind == "boolean":
            out.append("yes" if value else "no")
        elif kind == "number":
            integer = isinstance(value, (int, np.integer))
            spec = spec or ("d" if integer else "g")
            if spec.endswith("d") and not integer:
                # A count with a gap in it is a float column.
                value = round(value)
            elif integer and spec[-1].isdigit():
                # A precision without a type: Python takes none on an
                # integer, so it is written as the float it equals.
                value = float(value)
            out.append(format(value, spec))
        else:
            out.append(str(value))
    return out


def column_widths(
    needs: list[float], floors: list[float], numeric: list[bool], width: float
) -> list[float]:
    """The widths a table's columns take in a panel *width* wide: together
    exactly *width*. Each column *needs* the width of its widest text, and
    has a *floor*: a numeric column's numbers whole, a text column's
    ellipsis.

    When every column fits, each takes a share in proportion to its need.
    When they do not, each column first takes its floor, since a cut
    number reads as another number, and the room left goes to every
    column in proportion to what it needs beyond its floor: the text
    columns' cells and the numeric columns' headers are cut. When the
    floors do not fit, the numeric columns still take theirs and the text
    columns share what is left, down to nothing. Only when the numbers
    alone do not fit does every column take a share in proportion to its
    need, and a number wider than its cell is drawn as
    :data:`HIDDEN_NUMBER`."""
    if not needs:
        return []
    total = sum(needs)
    if total <= 0:
        return [width / len(needs)] * len(needs)
    if total <= width:
        return [width * need / total for need in needs]
    floor = sum(floors)
    if floor <= width:
        beyond = [need - low for need, low in zip(needs, floors)]
        rest = sum(beyond)
        if rest > 0:
            return [
                low + (width - floor) * more / rest for low, more in zip(floors, beyond)
            ]
    numbers = sum(low for low, num in zip(floors, numeric) if num)
    texts = sum(low for low, num in zip(floors, numeric) if not num)
    if numbers <= width and texts > 0:
        left = width - numbers
        return [low if num else left * low / texts for low, num in zip(floors, numeric)]
    return [width * need / total for need in needs]


#: What a table cell shows for a number wider than its cell: a mark that
#: cannot be read as a number, as a spreadsheet shows one.
HIDDEN_NUMBER = "#"

#: The ellipsis a cut cell ends in.
ELLIPSIS = "\u2026"


def cut(text: str, fits: Any) -> str:
    """*text* as it fits a cell, where *fits(text)* says whether a text
    does: whole, else its longest start that fits with
    :data:`ELLIPSIS` after it, else the ellipsis alone, or nothing."""
    if fits(text):
        return text
    low, high = 0, len(text)
    # The longest start that fits: fits() is monotone in the length.
    while low < high:
        middle = (low + high + 1) // 2
        if fits(text[:middle].rstrip() + ELLIPSIS):
            low = middle
        else:
            high = middle - 1
    if low:
        return text[:low].rstrip() + ELLIPSIS
    return ELLIPSIS if fits(ELLIPSIS) else ""


# --- span and rule labels ---------------------------------------------------------------------

#: The lines a span's or a rule's label can stand on, at the panel's top.
MARK_LINES = 3

#: CSS pixels kept between two labels on one line.
MARK_GAP = 4.0

#: The share of a figure's width, divided among its columns, that a
#: panel's plot is estimated to take: the rest goes to the axes' ticks and
#: titles, colour bars and the legend. Low, so that a label the estimate
#: keeps on its line does not run into the next on a narrow panel.
PLOT_SHARE = 0.55


def mark_lines(
    fig: Figure, panel: Panel, theme: themes.Theme
) -> tuple[list[int], list[int]]:
    """The line each span's and each rule's label stands on, 0 the panel's
    top line, for the spans and the rules in their order (an unlabelled
    one on line 0).

    Labels are taken in the order of their x, each placed where it is
    drawn (after its x, or before it when :func:`mark_anchors` turns it),
    as wide as :data:`CHAR_WIDTH` estimates (plotly cannot measure text).
    A label takes the first line on which it starts after the last label
    there ends; a label that collides on no line goes on the line whose
    last label ends first, of :data:`MARK_LINES`, and overlaps it the
    least.
    The places are estimated alike for both renderers, so a label stands
    on the same line in each."""
    places = _mark_places(fig, panel, theme)
    return (
        [places[("span", i)][0] for i in range(len(panel.options.get("spans", [])))],
        [places[("rule", i)][0] for i in range(len(panel.options.get("rules", [])))],
    )


def mark_anchors(
    fig: Figure, panel: Panel, theme: themes.Theme
) -> tuple[list[str], list[str]]:
    """The end of each span's and each rule's label that is set at its x,
    ``"left"`` or ``"right"``, for the spans and the rules in their order.

    A label is set left, running right from its x, unless its estimated
    end (:func:`mark_lines`' estimate) passes the panel's right edge:
    then it is set right, ending at its x, so matplotlib does not cut it
    and plotly does not draw it past the plot. A label wider than the
    whole panel stays left: turning it would cut its start instead."""
    places = _mark_places(fig, panel, theme)
    return (
        [places[("span", i)][1] for i in range(len(panel.options.get("spans", [])))],
        [places[("rule", i)][1] for i in range(len(panel.options.get("rules", [])))],
    )


def _mark_places(
    fig: Figure, panel: Panel, theme: themes.Theme
) -> dict[tuple[str, int], tuple[int, str]]:
    """Each span's and rule's label's line and anchor, by ``("span", i)``
    or ``("rule", i)``: :func:`mark_lines` and :func:`mark_anchors`."""
    spans = panel.options.get("spans", [])
    rules = panel.options.get("rules", [])
    marks = [(_at(s["start"]), s["label"], ("span", i)) for i, s in enumerate(spans)]
    marks += [(_at(r["at"]), r["label"], ("rule", i)) for i, r in enumerate(rules)]
    places = {key: (0, "left") for _, _, key in marks}
    if panel.axes.x.scale == "log":
        # Placed as the axis draws them: by the logarithm of their x. A
        # mark a log axis cannot draw keeps line 0, left, and takes no
        # line from the others.
        marks = [(math.log10(at), text, key) for at, text, key in marks if at > 0]
    labelled = sorted(
        ((at, text, key) for at, text, key in marks if text), key=lambda m: m[0]
    )
    if not labelled:
        return places
    low, scale, plot = _x_pixels(fig, panel, theme, [at for at, _, _ in marks])
    size = theme.type.small
    drawn = []
    for at, text, key in labelled:
        start = (at - low) * scale
        width = text_width(" " + text, size)
        if plot < start + width and width <= plot:
            drawn.append((start - width, start, "right", key))
        else:
            drawn.append((start, start + width, "left", key))
    ends: list[float] = []
    for left, right, anchor, key in drawn:
        free = [i for i, last in enumerate(ends) if left >= last]
        if free:
            line = free[0]
        elif len(ends) < MARK_LINES:
            line = len(ends)
            ends.append(-math.inf)
        else:
            line = min(range(len(ends)), key=lambda i: (ends[i], i))
        ends[line] = right + MARK_GAP
        places[key] = (line, anchor)
    return places


def text_width(text: str, size: float) -> float:
    """The width *text* is estimated to take at type of *size*, in CSS
    pixels: :data:`CHAR_WIDTH` a character, as plotly cannot measure
    text."""
    return len(text) * size * CHAR_WIDTH


def _x_pixels(
    fig: Figure, panel: Panel, theme: themes.Theme, marks: list[float]
) -> tuple[float, float, float]:
    """Where *panel*'s x axis is estimated to put a value, in CSS pixels
    from the plot's left edge: the low end of :func:`_x_extent` and the
    pixels per unit, with the plot's estimated width, :data:`PLOT_SHARE`
    of the figure's divided among its columns."""
    low, high = _x_extent(fig, panel, marks)
    plot = theme.layout.width * PLOT_SHARE / min(fig.columns, len(fig.panels))
    return low, (plot / (high - low) if high > low else 0.0), plot


def _at(value: Any) -> float:
    """A place on an x axis as a number: a time as its instant, in
    nanoseconds."""
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return float(pd.Timestamp(value).value)
    return float(value)


def _x_extent(fig: Figure, panel: Panel, marks: list[float]) -> tuple[float, float]:
    """The x range a panel is estimated to draw: its spec's, else its
    values' and its marks', or every plotted panel's when the figure
    shares x, widened by a twentieth each side as matplotlib widens it.

    On a log x axis the range is in ``log10`` units, as the axis draws
    it: *marks* are already logarithms, values that are not positive take
    no part, and the widening is in log units too."""
    log = panel.axes.x.scale == "log"
    spec = panel.axes.x.range
    if spec is not None and not time_kind(fig, panel, "x"):
        low, high = float(spec[0]), float(spec[1])
        # A spec refuses a log range that reaches 0
        return (math.log10(low), math.log10(high)) if log else (low, high)
    shared = [
        p
        for p in fig.panels
        if fig.share_x
        and p.primitive != "table"
        and isinstance(p.encodings.get("x"), str)
    ] or [panel]
    values = list(marks)
    for each in shared:
        column = fig.frame(each)[each.encodings["x"]].dropna()
        if log and pd.api.types.is_numeric_dtype(column.dtype):
            column = np.log10(column[column > 0])
        if not len(column):
            continue
        if pd.api.types.is_datetime64_any_dtype(column.dtype):
            values += [float(column.min().value), float(column.max().value)]
        elif pd.api.types.is_numeric_dtype(column.dtype):
            values += [float(column.min()), float(column.max())]
    low, high = min(values), max(values)
    pad = (high - low) / 20
    return low - pad, high + pad


# --- notes ------------------------------------------------------------------------------------


def notes(fig: Figure) -> list[str]:
    """What a renderer prints under the figure: its notes, then a line for
    each panel that asked for the raster mode and was drawn as marks, and
    for each table that shows only its first rows or shades rows."""
    out = list(fig.notes)
    for index, panel in enumerate(fig.panels):
        where = where_label(index, panel)
        if panel.options.get("mode") == "raster":
            out.append(RASTER_NOTE.format(where=where))
        if panel.primitive == "table":
            limit = panel.options.get("max_rows") or 0
            total = len(fig.frame(panel))
            if limit and total > limit:
                out.append(f"{where} shows the first {limit} of {total} rows.")
            if any(table(fig, panel).marked):
                out.append(f"{where} shades the rows {panel.options['mark_label']}.")
    return out


def wrap(text: str, size: float, theme: themes.Theme, room: float = 0.0) -> list[str]:
    """*text* in lines that fit the header's and the footer's width, less
    *room* CSS pixels (what a legend beside it takes), at type of *size*:
    broken at spaces, a word longer than a line broken inside, nothing cut
    off."""
    width = theme.layout.width - TEXT_MARGINS - room
    chars = max(20, int(width / (size * CHAR_WIDTH)))
    return textwrap.wrap(text, width=chars, break_on_hyphens=False) or [""]


def subtitle_lines(fig: Figure, theme: themes.Theme, room: float = 0.0) -> list[str]:
    """The subtitle as a renderer draws it, beside *room* CSS pixels of
    legend; no lines without one."""
    if not fig.subtitle:
        return []
    return wrap(fig.subtitle, theme.type.subtitle, theme, room)


def note_lines(fig: Figure, theme: themes.Theme) -> list[str]:
    """:func:`notes` as the lines a renderer prints, each note wrapped at
    the theme's small type."""
    lines = []
    for note in notes(fig):
        lines.extend(wrap(note, theme.type.small, theme))
    return lines


def drawn_mode(panel: Panel) -> str:
    """The mode a renderer of this version draws *panel* in: always marks
    (:data:`RASTER_NOTE`)."""
    return "marks"


# --- layout ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Arrangement:
    """Where each panel goes, ``(row, column)`` from 0, and each row's
    height and the header's and footer's, in CSS pixels."""

    cells: list[tuple[int, int]]
    rows: int
    columns: int
    heights: list[float]
    header: float
    footer: float

    @property
    def total(self) -> float:
        return self.header + sum(self.heights) + self.footer


def arrange(
    fig: Figure, theme: themes.Theme, subtitle: int | None = None
) -> Arrangement:
    """Panels in reading order, :attr:`Figure.columns` to a row; a row as
    tall as its tallest panel: a plot the theme's panel height, a table
    its rows' (as many as it shows, its header and its title). The header
    grows with the subtitle's lines (*subtitle* of them, or as many as
    :func:`subtitle_lines` gives), the footer with the notes'."""
    columns = min(fig.columns, len(fig.panels))
    rows = math.ceil(len(fig.panels) / columns)
    cells = [(i // columns, i % columns) for i in range(len(fig.panels))]
    layout = theme.layout
    heights = [0.0] * rows
    for (row, _), panel in zip(cells, fig.panels):
        if panel.primitive == "table":
            shown = len(fig.frame(panel))
            limit = panel.options.get("max_rows") or 0
            if limit:
                shown = min(shown, limit)
            height = layout.table_row * (shown + 1) + (32 if panel.title else 12)
        else:
            height = layout.panel
        heights[row] = max(heights[row], height)
    footer = layout.note * len(note_lines(fig, theme))
    # The header holds the title and one line of subtitle; a longer
    # subtitle grows it by a line at a time.
    lines = len(subtitle_lines(fig, theme)) if subtitle is None else subtitle
    if lines:
        header = layout.header + (lines - 1) * theme.type.subtitle * LINE_HEIGHT
    else:
        header = layout.header - theme.type.subtitle - 6
    return Arrangement(
        cells, rows, columns, heights, header, footer + (8 if footer else 0)
    )


def where_label(index: int, panel: Panel) -> str:
    """How a note names a panel: ``Panel 2 (its title)``."""
    return f"Panel {index + 1}" + (f" ({panel.title})" if panel.title else "")


def time_kind(fig: Figure, panel: Panel, axis: str) -> bool:
    column = panel.encodings.get(axis)
    return isinstance(column, str) and fig.kinds()[column] == "time"


def kind_of(fig: Figure, panel: Panel, axis: str) -> str:
    """What *panel*'s *axis* draws, as the spec reads it: ``time``,
    ``number`` or ``category`` (:func:`~mascope_viz.charts.spec.axis_kind`)."""
    return axis_kind(panel, fig.kinds(), axis)


# --- time axes ----------------------------------------------------------------------------
#
# The rule, which time_ticks.js follows line for line and the fixture
# tests/fixtures/time_ticks.json pins for both:
#
# 1. A time is placed at its instant: an hour is always as long.
# 2. The finest step of TIME_STEPS that makes at most
#    max(3, length // TICK_SPACING) ticks over the range.
# 3. A tick stands at every round time of that step on the zone's wall
#    clock that falls in the range, at each instant that wall-clock time
#    names: twice where clocks go back, never where they go forward.
# 4. Its label is its wall-clock time, read as matplotlib's concise
#    formatter reads one: a year, a month (its year in January), a day
#    (its month on the 1st), an hour and minute or a second (the date at
#    midnight).
# 5. An axis a reader can zoom also names the days its range shows, as
#    plotly's own date axis did under its first tick: the day the range
#    starts on, in the zone (``Oct 25, 2026``), or the span of days when
#    the range crosses midnight (``Oct 24 - 25, 2026``).

#: CSS pixels of an axis' length for each tick on a time axis.
TICK_SPACING = 110

#: The steps a time axis ticks at, finest first: a unit and a count of it.
TIME_STEPS: tuple[tuple[str, int], ...] = (
    *(("second", n) for n in (1, 2, 5, 10, 15, 30)),
    *(("minute", n) for n in (1, 2, 5, 10, 15, 30)),
    *(("hour", n) for n in (1, 2, 3, 4, 6, 12)),
    *(("day", n) for n in (1, 2, 7, 14)),
    *(("month", n) for n in (1, 2, 3, 6)),
    *(("year", n) for n in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)),
)

_SECOND = 1000
_DAY = 86_400_000

#: A unit's length in milliseconds, a month and a year on average: a step
#: whose ticks would plainly be too many is passed over by it.
UNIT_MS = {
    "second": _SECOND,
    "minute": 60 * _SECOND,
    "hour": 3600 * _SECOND,
    "day": _DAY,
    "month": _DAY * 365.25 / 12,
    "year": _DAY * 365.25,
}

#: Month names as the labels write them, whatever the locale.
MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

_EPOCH = datetime.datetime(1970, 1, 1)
_FIXED = re.compile(r"^([+-])(\d\d):(\d\d)$")


def zone_name(tz: Any) -> str:
    """A column's zone as the tick rule and a page take it: an IANA name,
    ``UTC``, or a fixed offset ``+05:30``. A time without a zone is
    UTC."""
    if tz is None:
        return "UTC"
    for name in ("key", "zone"):
        if isinstance(getattr(tz, name, None), str):
            return getattr(tz, name)
    if isinstance(tz, datetime.timezone):
        offset = tz.utcoffset(None)
        if not offset:
            return "UTC"
        minutes = round(offset.total_seconds() / 60)
        sign = "-" if minutes < 0 else "+"
        return f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    return str(tz)


def zone_of(name: str) -> datetime.tzinfo:
    """The zone *name* names (:func:`zone_name`)."""
    if name == "UTC":
        return datetime.timezone.utc
    fixed = _FIXED.match(name)
    if fixed:
        minutes = int(fixed[2]) * 60 + int(fixed[3])
        sign = -1 if fixed[1] == "-" else 1
        return datetime.timezone(datetime.timedelta(minutes=sign * minutes))
    return zoneinfo.ZoneInfo(name)


def instant_ms(value: Any) -> int:
    """A time as milliseconds since 1970 UTC; a time without a zone is
    UTC."""
    moment = pd.Timestamp(value)
    if moment.tz is not None:
        moment = moment.tz_convert("UTC").tz_localize(None)
    return int(moment.as_unit("ns").value // 1_000_000)


def _offset(zone: datetime.tzinfo, ms: int) -> int:
    """*zone*'s UTC offset at the instant *ms*, in milliseconds."""
    # Not fromtimestamp, which on Windows refuses a time more than 12 hours
    # before 1970: matplotlib leaves an axis with nothing on it at 1970's first
    # day, and its ticks ask for the offset a day before that.
    moment = _fields(ms).replace(tzinfo=datetime.timezone.utc).astimezone(zone)
    return round(moment.utcoffset().total_seconds()) * _SECOND


def _fields(wall: int) -> datetime.datetime:
    """A wall-clock time held as milliseconds, as if it were UTC."""
    return _EPOCH + datetime.timedelta(milliseconds=wall)


def _wall(year: int, month: int, day: int = 1) -> int:
    return (datetime.datetime(year, month, day) - _EPOCH) // datetime.timedelta(
        milliseconds=1
    )


def _instants(zone: datetime.tzinfo, wall: int) -> list[int]:
    """The instants at which *zone*'s clock reads *wall*: two where clocks
    go back, none where they go forward."""
    offsets = dict.fromkeys((_offset(zone, wall - _DAY), _offset(zone, wall + _DAY)))
    found = [wall - o for o in offsets if _offset(zone, wall - o) == o]
    return sorted(found)


def _rounds(start: int, end: int, unit: str, count: int) -> list[int]:
    """The round wall-clock times of a step from *start* to *end*: a
    multiple of a step under a day from midnight; a day of the month
    ``1 + k * count`` whose next step still starts in the month; the 1st
    of a month ``1 + k * count``; New Year of a year ``k * count``."""
    if unit in ("second", "minute", "hour"):
        size = int(UNIT_MS[unit]) * count
        return list(range(-(-start // size) * size, end + 1, size))
    first, last = _fields(start), _fields(end)
    walls: list[int] = []
    if unit == "day":
        day = first.date()
        while day <= last.date():
            if (day.day - 1) % count == 0 and day.day + count <= 32:
                walls.append(_wall(day.year, day.month, day.day))
            day += datetime.timedelta(days=1)
    elif unit == "month":
        year, month = first.year, first.month
        while (year, month) <= (last.year, last.month):
            if (month - 1) % count == 0:
                walls.append(_wall(year, month))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    else:
        for year in range(first.year, last.year + 1):
            if year % count == 0:
                walls.append(_wall(year, 1))
    return [w for w in walls if start <= w <= end]


def _tick_label(wall: int, unit: str) -> str:
    t = _fields(wall)
    if unit == "year":
        return str(t.year)
    if unit == "month":
        return str(t.year) if t.month == 1 else MONTHS[t.month - 1]
    if unit == "day":
        return MONTHS[t.month - 1] if t.day == 1 else f"{t.day:02d}"
    if (t.hour, t.minute, t.second) == (0, 0, 0):
        return f"{MONTHS[t.month - 1]}-{t.day:02d}"
    if unit == "second":
        return f"{t.hour:02d}:{t.minute:02d}:{t.second:02d}"
    return f"{t.hour:02d}:{t.minute:02d}"


def _ticks_by(
    low: int, high: int, tz: datetime.tzinfo, unit: str, count: int
) -> list[int]:
    """The instants from *low* to *high* of the round times of a step on
    *tz*'s wall clock: each wall-clock time at each instant it names."""
    lows, highs = low + _offset(tz, low), high + _offset(tz, high)
    # The wall clock runs back over a fold: widen its range by as much.
    if high - low > _DAY:
        margin = _DAY
    else:
        margin = abs(highs - lows - (high - low)) + int(UNIT_MS[unit] * count)
    ticks: set[int] = set()
    for wall in _rounds(
        min(lows, highs) - margin, max(lows, highs) + margin, unit, count
    ):
        ticks.update(t for t in _instants(tz, wall) if low <= t <= high)
    return sorted(ticks)


def time_ticks_ms(
    low: int, high: int, zone: str, length: float
) -> list[tuple[int, str]]:
    """:func:`time_ticks` in milliseconds since 1970 UTC."""
    low, high = sorted((int(low), int(high)))
    tz = zone_of(zone)
    most = max(3, int(length // TICK_SPACING))
    ticks: list[int] = []
    unit = TIME_STEPS[-1][0]
    for unit, count in TIME_STEPS:
        # A step whose ticks would number twice too many, by its length,
        # is passed over without counting them.
        if high - low > UNIT_MS[unit] * count * (2 * most - 1):
            continue
        ticks = _ticks_by(low, high, tz, unit, count)
        if len(ticks) <= most:
            break
    return [(t, _tick_label(t + _offset(tz, t), unit)) for t in ticks]


def _day_text(day: datetime.date, year: bool = True) -> str:
    text = f"{MONTHS[day.month - 1]} {day.day}"
    return f"{text}, {day.year}" if year else text


def time_context_ms(low: int, high: int, zone: str) -> str:
    """:func:`time_context` in milliseconds since 1970 UTC."""
    low, high = sorted((int(low), int(high)))
    tz = zone_of(zone)
    first, last = sorted(_fields(t + _offset(tz, t)).date() for t in (low, high))
    if first == last:
        return _day_text(first)
    if first.year != last.year:
        return f"{_day_text(first)} - {_day_text(last)}"
    if first.month != last.month:
        return f"{_day_text(first, year=False)} - {_day_text(last)}"
    return f"{_day_text(first, year=False)} - {last.day}, {last.year}"


def time_context(low: Any, high: Any, zone: "str | datetime.tzinfo | None") -> str:
    """The days a time axis from *low* to *high* shows, on *zone*'s wall
    clock, for an axis a reader zooms (rule 5 above :func:`time_ticks`):
    ``Oct 25, 2026`` for a range inside one day, else the span of days,
    ``Oct 24 - 25, 2026``, ``Oct 31 - Nov 1, 2026`` or
    ``Dec 31, 2026 - Jan 1, 2027``. A time without a zone is UTC."""
    name = zone if isinstance(zone, str) else zone_name(zone)
    return time_context_ms(instant_ms(low), instant_ms(high), name)


def time_ticks(
    low: Any, high: Any, zone: "str | datetime.tzinfo | None", length: float
) -> list[tuple[pd.Timestamp, str]]:
    """The ticks of a time axis from *low* to *high*, *length* CSS pixels
    long, in *zone*: each its instant (UTC) and its label, the wall-clock
    time in *zone* (the rule above this function). A time without a zone
    is UTC."""
    name = zone if isinstance(zone, str) else zone_name(zone)
    return [
        (pd.Timestamp(ms, unit="ms", tz="UTC"), text)
        for ms, text in time_ticks_ms(instant_ms(low), instant_ms(high), name, length)
    ]


def _utc_naive(column: pd.Series) -> pd.Series:
    column = pd.Series(column)
    if column.dt.tz is not None:
        column = column.dt.tz_convert("UTC").dt.tz_localize(None)
    return column


def instants(column: pd.Series) -> list[Any]:
    """Times as a renderer without zones places them: each instant as its
    UTC time, ISO 8601 without an offset, a gap None."""
    return [None if v is pd.NaT else v.isoformat() for v in _utc_naive(column)]


def _offsets(utc: pd.Series, zone: datetime.tzinfo) -> pd.Series:
    """*zone*'s UTC offset at each instant of *utc* (UTC, without a
    zone)."""
    local = utc.dt.tz_localize("UTC").dt.tz_convert(zone).dt.tz_localize(None)
    return local - utc


def _offset_text(offset: pd.Timedelta) -> str:
    minutes = round(offset.total_seconds() / 60)
    sign = "-" if minutes < 0 else "+"
    return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def time_texts(column: pd.Series) -> list[str | None]:
    """Times as a hover gives them: the wall-clock time in their zone
    (``2026-10-25 03:00``, its seconds when it has any), and inside an
    hour clocks repeat its UTC offset too (``03:00 (UTC+02:00)``), so the
    two readings of the hour can be told apart. A gap None."""
    column = pd.Series(column).reset_index(drop=True)
    tz = column.dt.tz
    utc = _utc_naive(column)
    repeated = pd.Series(False, index=column.index)
    offsets = pd.Series(pd.Timedelta(0), index=column.index)
    if tz is not None:
        zone = zone_of(zone_name(tz))
        offsets = _offsets(utc, zone)
        walls = utc + offsets
        day = pd.Timedelta(days=1)
        for around in (walls - day, walls + day):
            other = _offsets(around, zone)
            twin = walls - other
            repeated |= (other != offsets) & (_offsets(twin, zone) == other)
    else:
        walls = utc
    texts = walls.dt.strftime("%Y-%m-%d %H:%M")
    seconds = walls.dt.second != 0
    texts = texts.where(~seconds, walls.dt.strftime("%Y-%m-%d %H:%M:%S"))
    out: list[str | None] = []
    for text, gap, again, offset in zip(texts, column.isna(), repeated, offsets):
        if gap:
            out.append(None)
        elif again:
            out.append(f"{text} ({_offset_text(offset)})")
        else:
            out.append(text)
    return out
