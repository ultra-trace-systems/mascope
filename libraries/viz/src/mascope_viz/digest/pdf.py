"""A digest's report: ``report.pdf``, A4, drawn with matplotlib's
``PdfPages`` (``docs/dev/visual_digest.md``, sections 1.4 and 2.6).

:func:`build` follows peaky's spine: the context is loaded once from the
:class:`~mascope_viz.digest.build.Bundle` (its manifest, its summary, its
figures and the findings), then an ordered list of sections each draws
its pages. A section that raises becomes one error page, and the next
section is drawn all the same: one bad section never kills the report. A
section draws all its pages before any is written, so a section is either
whole or an error page, never half of one.

The pages, in order:

1. the cover: the digest's title, its recipe and parameters, the scope,
   the store's provenance and the cover's chart (the scope summary);
2. the findings, when the digest has them, headed "Authored findings" and
   naming who wrote them (:mod:`.findings`);
3. each other section of the recipe, in its order: the chart fit to the
   page, its caption under it; a chart that failed or that this version
   does not have, a page that says so;
4. the methods: cadence, normalisation, gap handling, time zone, engine
   runs and versions;
5. the appendix: the bundle's data files.

A chart is drawn at the page's width and embedded as a raster of a fixed
resolution (:data:`DPI`, or the ``dpi`` given, to shrink the file). A tall
one, small multiples over many species, is split across pages at its
panel rows; a wide one, whose panels side by side would be narrower than
:data:`PANEL_WIDTH` on a portrait page, is drawn on a landscape page.

The report is byte-deterministic: the date it records is the digest's,
the manifest's ``generated_utc`` (the moment ``SOURCE_DATE_EPOCH`` would
name, given to ``PdfPages`` itself rather than through the process's
environment), its fonts are embedded (TrueType, ``pdf.fonttype`` 42), and
it carries no other time. No PyMuPDF (AGPL) and no WeasyPrint (system
libraries): matplotlib alone.

Text from the data, a sample's or a species' name, is drawn as written: a
``$`` is not mathtext.
"""

import dataclasses
import datetime
import io
import math
import re
import textwrap
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from ..charts.spec import Figure
from ..render import common
from ..render import mpl as _mpl
from ..render import theme as _themes
from . import findings as _findings


if TYPE_CHECKING:
    from .build import Bundle


#: The report's file in a bundle, which its appendix does not list: the
#: reader holds it, and a report written again from the bundle, under any
#: name, is the same bytes.
REPORT = "report.pdf"

#: The page, portrait, in inches: A4.
A4 = (210 / 25.4, 297 / 25.4)

#: The page's margin on every side, in inches.
MARGIN = 15 / 25.4

#: The least height the cover's chart takes under the cover's text, in
#: inches: with less room left, it goes on a page of its own.
COVER_CHART = 3.0

#: The resolution a chart is embedded at, in dots per inch.
DPI = 200

#: The resolutions a report may be asked for: a chart is still legible at
#: the least, and the most keeps a report under a few tens of megabytes.
DPI_RANGE = (50, 600)

#: The least width a panel keeps, in CSS pixels: a chart whose panels side
#: by side would be narrower on a portrait page is drawn on a landscape one.
PANEL_WIDTH = 300.0

#: Type sizes, in points.
TITLE = 20.0
HEADING = 13.0
BODY = 9.0
SMALL = 7.5

#: A line's height, in multiples of its type size.
LEADING = 1.4

#: A character's mean width, in multiples of its type size, as the page's
#: text wraps.
CHAR_WIDTH = 0.55

#: The space between a chart and its caption, in inches.
GAP = 0.12

#: What a height may pass the room left by and still fit, in inches: the
#: sums of line heights round.
FIT = 1e-6

#: The page's kinds (:attr:`Page.kind`).
KINDS = (
    "cover",
    "findings",
    "section",
    "failed",
    "unavailable",
    "error",
    "methods",
    "appendix",
)

#: What a report says of the gaps: the package's rule
#: (``libraries/viz/README.md``, "Gaps stay gaps").
GAPS = (
    "A time bin without a sample is a gap: it is drawn as a break in a line "
    "or as a grey cell, never interpolated and never 0. A value below "
    "detection, or an ion with no match, is missing, never 0, and a "
    "statistic is over the detected values only: where a chart gives n, "
    "it gives n_samples beside it, the samples that could have held a value."
)


@dataclass(frozen=True)
class Page:
    """One page of a report.

    :ivar kind: What it is (:data:`KINDS`): ``failed`` a section whose chart
        failed when the bundle was drawn, ``unavailable`` one of a chart
        kind this version does not have, ``error`` a page the report could
        not draw.
    :ivar section: The section it draws, the cover's or a chart's id, or
        the name of the report's own page (``findings``, ``methods``,
        ``appendix``).
    :ivar part: Which of the section's pages it is, from 1.
    :ivar parts: How many pages the section has.
    :ivar landscape: Whether the page is turned.
    """

    kind: str
    section: str
    part: int = 1
    parts: int = 1
    landscape: bool = False

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class Report:
    """A report written.

    :ivar path: The PDF.
    :ivar pages: Its pages, in order.
    :ivar errors: The report's own sections that raised, each the section's
        name with its error's type and message: each is an ``error`` page.
    :ivar dpi: The resolution its charts are embedded at.
    """

    path: Path
    pages: list[Page]
    errors: list[dict[str, Any]] = field(default_factory=list)
    dpi: int = DPI

    def to_dict(self) -> dict[str, Any]:
        """What a manifest records of the report: its file, its resolution,
        its pages and errors; not its path on this machine."""
        return {
            "file": self.path.name,
            "dpi": self.dpi,
            "n_pages": len(self.pages),
            "pages": [page.to_dict() for page in self.pages],
            "errors": self.errors,
        }


@dataclass
class _Context:
    """What every section reads, loaded once."""

    manifest: Mapping[str, Any]
    figures: Mapping[str, Figure]
    findings: str | None
    author: str | None
    theme: _themes.Theme
    dpi: int
    title: str

    def entry(self, section_id: str) -> Mapping[str, Any]:
        for entry in self.manifest["sections"]:
            if entry["id"] == section_id:
                return entry
        raise KeyError(f"the manifest has no section {section_id!r}")

    def figure(self, section_id: str) -> Figure:
        try:
            return self.figures[section_id]
        except KeyError:
            raise KeyError(
                f"section {section_id} is drawn, but its figure is not in the "
                "bundle: build the report from the Bundle digest.build returns"
            ) from None


#: A section: what it is called, and the function that draws its pages.
Section = tuple[str, Callable[[_Context], list[tuple[Page, Any]]]]


# --- the page ------------------------------------------------------------------


def _size(landscape: bool) -> tuple[float, float]:
    return (A4[1], A4[0]) if landscape else A4


def _page(theme: _themes.Theme, landscape: bool = False) -> Any:
    from matplotlib.figure import Figure as MplFigure

    return MplFigure(figsize=_size(landscape), facecolor=theme.paper)


def _content(landscape: bool) -> tuple[float, float]:
    """The page's width and height inside its margins, in inches."""
    width, height = _size(landscape)
    return width - 2 * MARGIN, height - 2 * MARGIN


def _line(size: float) -> float:
    """A line of type *size* points, in inches."""
    return size * LEADING / 72


def _wrap(text: str, size: float, width: float) -> list[str]:
    """*text* wrapped to *width* inches at type *size*: each of its lines
    on its own, a blank line kept."""
    chars = max(20, int(width * 72 / (size * CHAR_WIDTH)))
    lines: list[str] = []
    for line in text.splitlines() or [""]:
        lines.extend(
            textwrap.wrap(line, chars, break_long_words=True, break_on_hyphens=False)
            or [""]
        )
    return lines


class _Writer:
    """Text set line by line down a page, from its top margin: a page that
    fills continues on the next, which :attr:`pages` holds in order."""

    def __init__(self, theme: _themes.Theme, landscape: bool = False):
        self.theme = theme
        self.landscape = landscape
        self.width, self.height = _content(landscape)
        self.pages: list[Any] = []
        self._new()

    def _new(self) -> None:
        self.page = _page(self.theme, self.landscape)
        self.pages.append(self.page)
        self.y = _size(self.landscape)[1] - MARGIN

    @property
    def room(self) -> float:
        """The height left on the page, in inches."""
        return self.y - MARGIN

    def need(self, height: float) -> None:
        """A new page unless *height* inches fit on this one."""
        top = _size(self.landscape)[1] - MARGIN
        if height > self.room + FIT and self.y < top:
            self._new()

    def text(
        self,
        text: str,
        size: float = BODY,
        *,
        bold: bool = False,
        colour: str | None = None,
        indent: float = 0.0,
        hanging: str = "",
        after: float = 0.0,
    ) -> None:
        """*text*, wrapped, from the left margin plus *indent* inches; its
        first line led by *hanging* (a bullet), the others indented under
        it."""
        lead = len(hanging) * size * CHAR_WIDTH / 72
        lines = _wrap(text, size, self.width - indent - lead)
        page_width = _size(self.landscape)[0]
        for index, line in enumerate(lines):
            self.need(_line(size))
            x = MARGIN + indent
            if hanging and index == 0:
                self._put(x, hanging, size, bold, colour, page_width)
            self._put(x + lead, line, size, bold, colour, page_width)
            self.y -= _line(size)
        self.y -= after

    def pairs(self, pairs: Sequence[tuple[str, str]], size: float = BODY) -> None:
        """Names and their values, a pair to a line: the values wrapped in
        a column of their own, as far right as the longest name needs and
        a third of the width at most."""
        widest = max((len(name) for name, _ in pairs), default=0)
        # A bold name is wider than the mean: the renderers' wider measure
        column = min(
            self.width / 3, (widest * common.CHAR_WIDTH + 2 * CHAR_WIDTH) * size / 72
        )
        for name, value in pairs:
            self.pair(name, value, size, column)

    def pair(
        self, name: str, value: str, size: float = BODY, column: float = 1.7
    ) -> None:
        """A name and its value on one line, the value wrapped in a column
        *column* inches from the margin."""
        name = _wrap(name, size, column - size * CHAR_WIDTH / 72)[0]
        lines = _wrap(value, size, self.width - column)
        page_width = _size(self.landscape)[0]
        for index, line in enumerate(lines):
            self.need(_line(size))
            if index == 0:
                self._put(MARGIN, name, size, True, self.theme.muted, page_width)
            self._put(MARGIN + column, line, size, False, None, page_width)
            self.y -= _line(size)

    def gap(self, height: float) -> None:
        self.y -= height

    def _put(
        self,
        x: float,
        text: str,
        size: float,
        bold: bool,
        colour: str | None,
        page_width: float,
    ) -> None:
        self.page.text(
            x / page_width,
            self.y / _size(self.landscape)[1],
            _mpl.escape(text),
            ha="left",
            va="top",
            fontsize=size,
            fontweight="bold" if bold else "normal",
            color=colour or self.theme.text,
        )

    def image(self, image: np.ndarray, width: float, height: float) -> None:
        """*image*, *width* by *height* inches, at the left margin under the
        text so far."""
        page_width, page_height = _size(self.landscape)
        ax = self.page.add_axes(
            (
                MARGIN / page_width,
                (self.y - height) / page_height,
                width / page_width,
                height / page_height,
            )
        )
        # Unsampled: the PDF holds the raster's own pixels, at its dpi
        ax.imshow(image, interpolation="none", aspect="auto")
        ax.set_axis_off()
        self.y -= height


# --- a chart, as rasters that fit the page ---------------------------------------


def _theme(theme: _themes.Theme, width: float) -> _themes.Theme:
    """*theme* drawing a figure *width* inches wide."""
    layout = dataclasses.replace(theme.layout, width=width * _mpl.PX_PER_INCH)
    return dataclasses.replace(theme, layout=layout)


def landscape(fig: Figure) -> bool:
    """Whether *fig* is drawn on a landscape page: when its panels, side by
    side on a portrait page, would each be narrower than
    :data:`PANEL_WIDTH`."""
    columns = max(1, min(fig.columns, len(fig.panels)))
    width = _content(False)[0] * _mpl.PX_PER_INCH
    return width / columns < PANEL_WIDTH


def parts(fig: Figure, theme: _themes.Theme, height: float) -> list[Figure]:
    """*fig* split at its panel rows into figures each no taller than
    *height* inches as *theme* draws them, as many rows to each as fit and
    one at least. One part, *fig* itself, when it fits whole. A part
    repeats the title, numbered (``(2 of 3)``); the notes go under the
    last."""
    arrangement = common.arrange(fig, theme)
    room = height * _mpl.PX_PER_INCH - arrangement.header - arrangement.footer
    rows: list[list[int]] = []
    used = 0.0
    for row, row_height in enumerate(arrangement.heights):
        if rows and used + row_height <= room:
            rows[-1].append(row)
            used += row_height
        else:
            rows.append([row])
            used = row_height
    if len(rows) == 1:
        return [fig]
    split = []
    for index, group in enumerate(rows):
        panels = [
            panel
            for panel, (row, _) in zip(fig.panels, arrangement.cells)
            if row in group
        ]
        last = index == len(rows) - 1
        split.append(
            dataclasses.replace(
                fig,
                title=f"{fig.title} ({index + 1} of {len(rows)})",
                panels=panels,
                notes=list(fig.notes) if last else [],
            )
        )
    return split


def raster(fig: Figure, theme: _themes.Theme, dpi: int) -> np.ndarray:
    """*fig* drawn with matplotlib as an RGBA raster of *dpi* dots per inch
    of its own size."""
    import matplotlib
    import matplotlib.image

    with matplotlib.rc_context(_mpl.rc(theme)):
        drawn = _mpl.render(fig, theme=theme)
        buffer = io.BytesIO()
        drawn.savefig(buffer, format="png", dpi=dpi, facecolor=theme.paper)
    buffer.seek(0)
    return matplotlib.image.imread(buffer, format="png")


def _fit(image: np.ndarray, dpi: int, width: float, height: float) -> tuple[float, float]:  # fmt: skip
    """The size *image* is placed at, in inches: its own at *dpi*, shrunk
    to *width* by *height* when it is larger."""
    own_height, own_width = image.shape[0] / dpi, image.shape[1] / dpi
    scale = min(1.0, width / own_width, height / own_height)
    return own_width * scale, own_height * scale


def _caption_lines(entry: Mapping[str, Any], width: float) -> list[str]:
    if entry.get("caption"):
        return _wrap(entry["caption"], BODY, width)
    if entry.get("caption_error"):
        message = entry["caption_error"].get("message", "")
        return _wrap(f"The caption could not be filled: {message}", BODY, width)
    return []


def _chart_pages(
    ctx: _Context, section_id: str, kind: str = "section"
) -> list[tuple[Page, Any]]:
    """A drawn section's pages: its chart at the page's width, in as many
    parts as its height needs, each with the caption under it."""
    entry = ctx.entry(section_id)
    fig = ctx.figure(section_id)
    turned = landscape(fig)
    width, height = _content(turned)
    caption = _caption_lines(entry, width)
    below = (GAP + len(caption) * _line(BODY)) if caption else 0.0
    theme = _theme(ctx.theme, width)
    split = parts(fig, theme, height - below)
    pages = []
    for index, part in enumerate(split):
        writer = _Writer(ctx.theme, turned)
        image = raster(part, theme, ctx.dpi)
        writer.image(image, *_fit(image, ctx.dpi, width, height - below))
        if caption:
            writer.gap(GAP)
            writer.text("\n".join(caption))
        page = Page(kind, section_id, index + 1, len(split), turned)
        pages.append((page, writer.page))
    return pages


# --- the sections ------------------------------------------------------------------


def _value(value: Any) -> str:
    """A value of the manifest as a line of text."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, (list, tuple)):
        return ", ".join(_value(item) for item in value) or "-"
    if isinstance(value, Mapping):
        return "; ".join(f"{name} {_value(item)}" for name, item in value.items())
    return str(value)


def _joined(values: Mapping[str, Any] | None) -> str:
    """The fields of *values* that hold something, as one line: each its
    name and value."""
    held = [
        f"{name} {_value(value)}"
        for name, value in (values or {}).items()
        if value not in (None, [], {}, "")
    ]
    return "; ".join(held) or "-"


def _shown_zone(ctx: "_Context") -> str:
    """The zone the charts show times in, as their contexts say, and the
    one the scope asked for when that is a name for it (``instrument``)."""
    asked = ctx.manifest["scope"].get("tz")
    shown = sorted(
        {fig.context.tz for fig in ctx.figures.values() if fig.context.tz} or set()
    )
    if not shown:
        return _value(asked)
    text = ", ".join(shown)
    return text if asked in shown or asked is None else f"{text} (asked: {asked})"


def cover(ctx: _Context) -> list[tuple[Page, Any]]:
    """The title, the recipe and its parameters, the scope, the store's
    provenance, and the cover's chart under them."""
    manifest = ctx.manifest
    writer = _Writer(ctx.theme)
    writer.text(ctx.title, TITLE, bold=True, after=0.04)
    about = manifest["cover"].get("about")
    if about:
        writer.text(about[:1].upper() + about[1:], HEADING, colour=ctx.theme.muted)
    writer.gap(0.12)
    scope = manifest["scope"]
    store = manifest.get("store") or {}
    complete = "complete" if store.get("complete") else "not complete"
    writer.pairs(
        [
            ("Recipe", manifest["recipe"]),
            ("Parameters", _joined(manifest.get("params"))),
            ("Scope", _joined(scope.get("requested"))),
            ("Time zone", _shown_zone(ctx)),
            ("Store", f"synced {_value(store.get('synced_utc'))}, {complete}"),
            ("Server", _joined(store.get("provenance"))),
            ("Generated", manifest["generated_utc"]),
        ]
    )
    writer.gap(0.15)

    shown = manifest["cover"].get("section")
    if shown is not None:
        entry = ctx.entry(shown)
        if entry["status"] == "drawn":
            width = writer.width
            caption = _caption_lines(entry, width)
            below = (GAP + len(caption) * _line(BODY)) if caption else 0.0
            theme = _theme(ctx.theme, width)
            image = raster(ctx.figure(shown), theme, ctx.dpi)
            if writer.room - below < COVER_CHART:
                writer.need(writer.height)
            room = writer.room - below
            writer.image(image, *_fit(image, ctx.dpi, width, room))
            if caption:
                writer.gap(GAP)
                writer.text("\n".join(caption))
        else:
            writer.text(f"The cover's chart, {shown}, is not drawn:", bold=True)
            writer.text(_error_text(entry.get("error")), colour=ctx.theme.error)
    return [
        (Page("cover", shown or "cover", index + 1, len(writer.pages)), page)
        for index, page in enumerate(writer.pages)
    ]


def _markdown(writer: _Writer, text: str) -> None:
    """Markdown set plainly: a heading bold, a list item hanging from its
    bullet, a paragraph's lines joined; nothing else is read as markup. A
    line that is not blank, a heading or an item continues what is open,
    the item before it included, so a wrapped item hangs whole."""
    # What is open: a paragraph (no bullet) or an item (its bullet), and
    # its lines so far
    bullet: str | None = None
    lines: list[str] = []

    def flush() -> None:
        nonlocal bullet
        if lines:
            if bullet is None:
                writer.text(" ".join(lines), after=_line(BODY) / 2)
            else:
                writer.text(" ".join(lines), hanging=bullet, after=_line(BODY) / 4)
        bullet = None
        lines.clear()

    for raw in text.splitlines():
        line = raw.strip()
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        item = re.match(r"^([-*+]|\d+[.)])\s+(.*)$", line)
        if not line:
            flush()
        elif heading:
            flush()
            writer.need(3 * _line(HEADING))
            size = HEADING if len(heading.group(1)) <= 2 else BODY
            writer.text(heading.group(2), size, bold=True, after=_line(BODY) / 3)
        elif item:
            flush()
            bullet = "- " if item.group(1) in "-*+" else f"{item.group(1)} "
            lines.append(item.group(2))
        else:
            lines.append(line)
    flush()


def findings(ctx: _Context) -> list[tuple[Page, Any]]:
    """The authored narrative, under the line that says it is authored and
    by whom."""
    writer = _Writer(ctx.theme)
    writer.text(_findings.HEADING, HEADING + 3, bold=True, after=0.08)
    writer.text(_findings.label(ctx.author), colour=ctx.theme.muted, after=0.2)
    _markdown(writer, ctx.findings or "")
    return [
        (Page("findings", "findings", index + 1, len(writer.pages)), page)
        for index, page in enumerate(writer.pages)
    ]


def _error_text(error: Mapping[str, Any] | None) -> str:
    if not error:
        return "no error was recorded"
    return f"{error.get('type', 'Error')}: {error.get('message', '')}"


def _note_page(ctx: _Context, kind: str, section_id: str, heading: str,
               body: str) -> list[tuple[Page, Any]]:  # fmt: skip
    writer = _Writer(ctx.theme)
    writer.text(heading, HEADING, bold=True, after=0.1)
    colour = ctx.theme.error if kind in ("failed", "error") else ctx.theme.text
    writer.text(body, colour=colour)
    return [(Page(kind, section_id), writer.pages[0])]


def section(section_id: str) -> Section:
    """The section that draws the recipe's section *section_id*: its chart,
    or a page that says why it has none."""

    def draw(ctx: _Context) -> list[tuple[Page, Any]]:
        entry = ctx.entry(section_id)
        status = entry["status"]
        if status == "drawn":
            return _chart_pages(ctx, section_id)
        if status == "failed":
            heading = f"{section_id}: the chart could not be drawn"
        else:
            heading = f"{section_id}: this version has no chart {entry['chart']}"
        return _note_page(ctx, status, section_id, heading, _error_text(entry["error"]))

    return (section_id, draw)


def _context_lines(ctx: _Context, what: Callable[[Any], str | None]) -> list[str]:
    """What *what* reads of each section's figure's context, a line for
    each thing it says, led by the sections that say it, in their order;
    the sections not drawn last."""
    said: dict[str, list[str]] = {}
    for entry in ctx.manifest["sections"]:
        fig = ctx.figures.get(entry["id"])
        text = "not drawn" if fig is None else what(fig.context)
        if text:
            said.setdefault(text, []).append(entry["id"])
    drawn = [(ids, text) for text, ids in said.items() if text != "not drawn"]
    if "not drawn" in said:
        drawn.append((said["not drawn"], "not drawn"))
    return [f"{', '.join(ids)}: {text}" for ids, text in drawn]


def _cadence(context: Any) -> str | None:
    if context.cadence is None:
        return None
    stat = f", the {context.stat} of a bin" if context.stat else ""
    band = (
        f", a band of the {context.band[0]:g}th to {context.band[1]:g}th percentile"
        if context.band
        else ""
    )
    return f"{context.cadence}{stat}{band}"


def _normalised(context: Any) -> str | None:
    if context.normalise is None:
        return None
    if context.normalise == "none":
        return "none: the values as measured"
    name = context.normalise_name or _value(context.normalise)
    complete = (
        f", every member present in {context.normalise_complete:.0%} of the samples"
        if context.normalise_complete is not None
        else ""
    )
    return f"divided by {name}{complete}"


def methods(ctx: _Context) -> list[tuple[Page, Any]]:
    """How the numbers were made: cadence, normalisation, gap handling,
    time zone, engine runs and versions."""
    manifest = ctx.manifest
    params = manifest.get("params") or {}
    writer = _Writer(ctx.theme)
    writer.text("Methods", HEADING + 3, bold=True, after=0.12)

    def block(heading: str, lead: str | None, lines: Sequence[str]) -> None:
        writer.need(3 * _line(BODY))
        writer.text(heading, HEADING, bold=True, after=0.04)
        if lead:
            writer.text(lead, after=0.04)
        for line in lines:
            writer.text(line, indent=0.15, hanging="- ")
        writer.gap(0.14)

    cadence = params.get("cadence")
    block(
        "Cadence",
        f"The recipe's cadence: {_value(cadence)}." if cadence is not None else None,
        _context_lines(ctx, _cadence),
    )
    normalise = params.get("normalise")
    block(
        "Normalisation",
        f"The recipe's normalisation: {_value(normalise)}."
        if normalise is not None
        else None,
        _context_lines(ctx, _normalised),
    )
    block("Gap handling", GAPS, [])
    store = manifest.get("store") or {}
    block(
        "Time zone",
        f"Times are shown in {_shown_zone(ctx)}: a day, an hour of day and a "
        "week are that zone's. The store holds them in UTC.",
        [],
    )
    runs = store.get("runs") or []
    changes = store.get("run_changes") or []
    block(
        "Engine runs",
        (
            f"{len(runs)} engine run(s) read the store's formulas; "
            + (
                "the reading changes in the scope, and no chart joins a formula "
                "across a change."
                if store.get("mixed_runs")
                else "one reading throughout."
            )
        ),
        [_value(run) for run in runs] + [f"change: {_value(c)}" for c in changes],
    )
    block(
        "Versions",
        None,
        [f"{name} {_value(version)}" for name, version in manifest["versions"].items()],
    )
    return [
        (Page("methods", "methods", index + 1, len(writer.pages)), page)
        for index, page in enumerate(writer.pages)
    ]


def appendix(ctx: _Context) -> list[tuple[Page, Any]]:
    """The bundle's data files: each chart's frame, its rows and columns;
    then the other files beside them."""
    writer = _Writer(ctx.theme)
    writer.text("Appendix: the data files", HEADING + 3, bold=True, after=0.08)
    writer.text(
        "Each chart's frame is a CSV file under data/, named by its section; "
        "summary.json holds every number a caption cites.",
        after=0.15,
    )
    listed = []
    for entry in ctx.manifest["sections"]:
        csv = next((f for f in entry.get("files", []) if f.startswith("data/")), None)
        if csv is None:
            continue
        fig = ctx.figures.get(entry["id"])
        if fig is None:
            listed.append((csv, "-"))
            continue
        rows, columns = fig.data.shape
        names = ", ".join(map(str, fig.data.columns))
        listed.append((csv, f"{rows} rows, {columns} columns: {names}"))
    writer.pairs(listed)
    writer.gap(0.15)
    figures = [entry["id"] for entry in ctx.manifest["sections"] if entry.get("files")]
    others = [
        name
        for name in ctx.manifest.get("files", [])
        if not name.startswith("data/") and name != REPORT
    ]
    writer.text("Beside them", HEADING, bold=True, after=0.04)
    for name in others:
        writer.text(name, indent=0.15, hanging="- ")
    if figures:
        # The forms as the sections' files list them: .png, .svg, .html, .json
        forms = list(
            dict.fromkeys(
                Path(name).suffix
                for entry in ctx.manifest["sections"]
                for name in entry.get("files") or []
                if name.startswith("figures/")
            )
        )
        listed_forms = " and ".join(filter(None, [", ".join(forms[:-1]), *forms[-1:]]))
        writer.text(
            f"figures/<section>{listed_forms} for " + ", ".join(figures),
            indent=0.15,
            hanging="- ",
        )
    return [
        (Page("appendix", "appendix", index + 1, len(writer.pages)), page)
        for index, page in enumerate(writer.pages)
    ]


def sections(manifest: Mapping[str, Any], has_findings: bool) -> list[Section]:
    """The report's sections in order: the cover, the findings when there
    are, every recipe section but the cover's, the methods and the
    appendix."""
    shown = manifest["cover"].get("section")
    order: list[Section] = [("cover", cover)]
    if has_findings:
        order.append(("findings", findings))
    order += [
        section(entry["id"]) for entry in manifest["sections"] if entry["id"] != shown
    ]
    order += [("methods", methods), ("appendix", appendix)]
    return order


# --- the report ------------------------------------------------------------------


def _error_page(ctx: _Context, name: str, error: BaseException) -> Any:
    writer = _Writer(ctx.theme)
    writer.text(f"{name}: this page could not be drawn", HEADING, bold=True, after=0.1)
    writer.text(f"{type(error).__name__}: {error}", colour=ctx.theme.error)
    writer.text(
        "The rest of the report is drawn all the same.",
        colour=ctx.theme.muted,
        after=0.0,
    )
    return writer.pages[0]


def _footer(ctx: _Context, page: Any, number: int) -> None:
    width, _ = page.get_size_inches()
    page.text(
        MARGIN / width,
        (MARGIN / 2) / page.get_size_inches()[1],
        _mpl.escape(f"{ctx.title} - {ctx.manifest['recipe']} - page {number}"),
        ha="left",
        va="center",
        fontsize=SMALL,
        color=ctx.theme.muted,
    )


def creation_date(manifest: Mapping[str, Any]) -> datetime.datetime:
    """The date a report records: the manifest's ``generated_utc``, to the
    second, in UTC; what ``SOURCE_DATE_EPOCH`` would name."""
    moment = pd.Timestamp(manifest["generated_utc"])
    if moment.tzinfo is None:
        moment = moment.tz_localize("UTC")
    seconds = math.floor(moment.timestamp())
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc)


def check_dpi(dpi: Any) -> int:
    """*dpi* as a resolution a report takes (:data:`DPI_RANGE`).

    :raises ValueError: It is not a whole number in the range.
    """
    low, high = DPI_RANGE
    if isinstance(dpi, bool) or not isinstance(dpi, (int, np.integer)):
        raise ValueError(f"dpi={dpi!r} is not a whole number")
    if not low <= dpi <= high:
        raise ValueError(f"dpi={dpi} is not from {low} to {high}")
    return int(dpi)


def build(
    bundle: "Bundle",
    path: "str | Path",
    *,
    dpi: int = DPI,
    order: Sequence[Section] | None = None,
) -> Report:
    """Write *bundle*'s report to *path*.

    :param bundle: A bundle as :func:`mascope_viz.digest.build` returns it,
        its figures held with it.
    :param dpi: The resolution a chart is embedded at (:data:`DPI_RANGE`);
        a lower one makes a smaller file.
    :param order: The sections, in order; :func:`sections` when not given.
    :return: The report: its path, its pages and the sections that raised.
    :raises ValueError: *dpi* is out of range.
    """
    import matplotlib
    from matplotlib.backends.backend_pdf import PdfPages

    dpi = check_dpi(dpi)
    path = Path(path)
    resolved = _themes.LIGHT
    manifest = bundle.manifest
    findings_path = bundle.path / _findings.FILE
    has_findings = bool(manifest.get("findings")) and findings_path.exists()
    ctx = _Context(
        manifest=manifest,
        figures=bundle.figures,
        findings=_findings_text(findings_path) if has_findings else None,
        author=(manifest.get("findings") or {}).get("author"),
        theme=resolved,
        dpi=dpi,
        title=manifest["cover"]["title"],
    )
    if order is None:
        order = sections(manifest, has_findings)

    pages: list[Page] = []
    errors: list[dict[str, Any]] = []
    metadata = {
        "Title": ctx.title,
        "Subject": f"mascope-viz digest, recipe {manifest['recipe']}",
        "Creator": "mascope-viz",
        "CreationDate": creation_date(manifest),
        "ModDate": creation_date(manifest),
    }
    with matplotlib.rc_context(_mpl.rc(resolved)):
        try:
            with PdfPages(path, metadata=metadata) as pdf:
                for name, draw in order:
                    try:
                        drawn = draw(ctx)
                    except Exception as e:  # one bad section never kills the report
                        errors.append(
                            {
                                "section": name,
                                "type": type(e).__name__,
                                "message": str(e),
                            }
                        )
                        drawn = [(Page("error", name), _error_page(ctx, name, e))]
                    for page, figure in drawn:
                        pages.append(page)
                        _footer(ctx, figure, len(pages))
                        pdf.savefig(figure, dpi=dpi)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return Report(path=path, pages=pages, errors=errors, dpi=dpi)


def _findings_text(path: Path) -> str:
    """``findings.md``'s narrative, without the heading and the label the
    bundle wrote above it: the report says those itself."""
    return _findings.narrative(path.read_text(encoding="utf-8"))
