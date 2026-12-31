"""A digest's dashboard: ``dashboard.html``, one self-contained page
(``docs/dev/visual_digest.md``, section 2.6).

:func:`build` writes, from a :class:`~mascope_viz.digest.build.Bundle`:

1. the cover: the digest's title, what it is for, its scope, its zone and
   when it was made;
2. the table of contents, a line per section, with the state of one that
   was not drawn;
3. the findings, when the digest has them, as the lead, labelled as
   authored;
4. each section in the recipe's order: its title, its subtitle, the
   figure, interactive (zoom, pan, hover values, a range slider under a
   series longer than a week), its caption under it and its notes; a
   section that failed, or whose chart this version does not have, says
   so with its error;
5. the manifest as the footer: the bundle, the recipe and its
   parameters, the scope, the store, the versions and each section's
   state.

Every figure is plotly JSON embedded once, in the light theme, with what
the dark theme changes of it beside it; the page picks one through
``prefers-color-scheme``, as its own colours do. plotly.js is inlined, so
the page opens offline (``plotlyjs="inline"``), or loaded from plotly's
CDN (``cdn``) for a small file. A figure that holds more marks than the
budget (:func:`marks`) is drawn as its SVG instead, and says why: the
bundle's :func:`~mascope_viz.digest.build.build` has drawn such a chart at
a coarser cadence already where its chart bins time.

``static=True`` embeds every figure's SVG instead, in the same page
structure, with no script at all: for mail, and for a machine without a
browser engine.

Text from the data, a sample's, a batch's, a dataset's or a collection's
name, is written as text, never as markup: every text the page holds is
HTML-escaped, and the embedded JSON escapes ``<``, ``>`` and ``&``, so no
name can close its element. The page template is ``templates/page.html``,
a :class:`string.Template`.
"""

import base64
import hashlib
import html
import json
import re
import string
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib import metadata, resources
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd

from ..charts.spec import Figure
from ..render import common
from ..render import theme as _themes
from . import findings as _findings_file


if TYPE_CHECKING:
    from .build import Bundle


#: The dashboard's file in a bundle.
DASHBOARD = "dashboard.html"

#: How the dashboard loads plotly.js: inlined, or from plotly's CDN.
PLOTLYJS = ("inline", "cdn")

#: The marks a figure may hold (:func:`marks`): a figure is about 768 CSS
#: pixels wide, so a few series of a thousand bins each already put a bin
#: under every pixel, and a month's campaign digest with plotly.js from
#: the CDN stays under a megabyte. The digest draws a chart that bins time
#: at a coarser cadence to keep within it; the dashboard draws a figure
#: still over it as its SVG.
BUDGET = 5_000

#: The significant digits a number keeps in a figure's embedded JSON: more
#: than a hover shows, and far more than a pixel resolves. The bundle's
#: ``data/<id>.csv`` keeps every digit.
DIGITS = 6

#: A series longer than this gets a range slider under its time axis.
WEEK = pd.Timedelta(days=7)

#: The range slider's height, a share of the plot area's.
SLIDER_THICKNESS = 0.08

#: The theme's colours the page's CSS takes, by the CSS variable's name:
#: the page's ground is the theme's second, the sections' its paper.
_PAGE_COLOURS = {
    "paper": "paper",
    "text": "text",
    "muted": "muted",
    "grid": "grid",
    "accent": "accent",
    "warning": "warning",
    "error": "error",
}

#: The key under which a patch of a list holds each item's patch.
_ITEMS = "__items__"

#: What the page shows for a value the manifest does not have.
_NONE = "n/a"

#: The script that draws the figures: each from its JSON, the dark
#: theme's changes merged in when the reader's scheme is dark, drawn again
#: when it changes; its time axes ticked again when their range changes
#: (:func:`mascope_viz.render.plotly.post_script`).
SCRIPT = """\
<script>
(function () {
  "use strict";
  var plots = Array.prototype.slice.call(document.querySelectorAll("div.plot[data-figure]"));
  if (typeof Plotly === "undefined") {
    plots.forEach(function (plot) {
      plot.textContent = "The interactive figure needs plotly.js, which did not load. " +
        "Open the dashboard online, or make it again with plotly.js inlined.";
      plot.className = "plot error";
      plot.style.height = "auto";
    });
    return;
  }
  var scheme = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }
  function merge(target, patch) {
    Object.keys(patch).forEach(function (key) {
      var value = patch[key];
      if (isObject(value) && Array.isArray(value.__items__) && Array.isArray(target[key])) {
        value.__items__.forEach(function (item, i) {
          if (item !== null) { merge(target[key][i], item); }
        });
      } else if (isObject(value) && isObject(target[key])) {
        merge(target[key], value);
      } else {
        target[key] = value;
      }
    });
  }
  function draw(plot) {
    var doc = JSON.parse(document.getElementById(plot.getAttribute("data-figure")).textContent);
    var fig = doc.figure;
    if (scheme && scheme.matches) { merge(fig, doc.dark); }
    Plotly.react(plot, fig.data, fig.layout, doc.config);
    MascopeTimeTicks.follow(plot);
  }
  plots.forEach(draw);
  if (scheme) {
    var redraw = function () { plots.forEach(draw); };
    if (scheme.addEventListener) { scheme.addEventListener("change", redraw); }
    else if (scheme.addListener) { scheme.addListener(redraw); }
  }
})();
</script>"""


def _ticks_script() -> str:
    """The time axes' tick rule for the page's script: ``time_ticks.js``."""
    source = resources.files("mascope_viz.render").joinpath("time_ticks.js")
    return f"<script>\n{source.read_text(encoding='utf-8')}</script>\n"


@dataclass
class Written:
    """A dashboard written.

    :ivar path: Its file.
    :ivar plotlyjs: How it loads plotly.js (:data:`PLOTLYJS`); None for a
        static one, which loads none.
    :ivar static: Whether it embeds the SVGs and no script.
    :ivar pictures: The sections drawn as their SVG in an interactive
        dashboard: their figures hold more marks than the budget.
    :ivar sliders: The sections with a range slider.
    :ivar size: The file's bytes.
    """

    path: Path
    plotlyjs: str | None
    static: bool
    pictures: list[str] = field(default_factory=list)
    sliders: list[str] = field(default_factory=list)
    size: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.path.name,
            "plotlyjs": self.plotlyjs,
            "static": self.static,
            "pictures": list(self.pictures),
            "sliders": list(self.sliders),
            "bytes": self.size,
        }


def check_plotlyjs(plotlyjs: Any) -> str:
    """*plotlyjs*, when it is one of :data:`PLOTLYJS`.

    :raises ValueError: It is not.
    """
    if plotlyjs not in PLOTLYJS:
        raise ValueError(f"plotlyjs={plotlyjs!r} is none of {', '.join(PLOTLYJS)}")
    return plotlyjs


def marks(fig: Figure) -> int:
    """The marks *fig* draws: the rows of its frame each plotted panel
    draws (a bin of a series, a cell, a point, a box's values). A table's
    rows are none."""
    return sum(
        len(fig.frame(panel)) for panel in fig.panels if panel.primitive != "table"
    )


# --- text ----------------------------------------------------------------------


def _e(text: Any) -> str:
    """*text* as HTML text: a name is never markup."""
    return html.escape(str(text), quote=True)


def _value(value: Any) -> str:
    """A manifest value as words: a mapping or a list of objects as JSON."""
    if value is None:
        return _NONE
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)) and all(
        isinstance(item, (str, int, float)) for item in value
    ):
        return ", ".join(str(item) for item in value) or _NONE
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=False)
    return str(value)


def _script_json(value: Any) -> str:
    """*value* as JSON for a ``<script type="application/json">``: no
    ``<``, ``>`` or ``&`` in it, so no text in it can end the element."""
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


_INLINE = (
    (re.compile(r"`([^`]+)`"), r"<code>\1</code>"),
    (re.compile(r"\*\*(.+?)\*\*"), r"<strong>\1</strong>"),
    (re.compile(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])"), r"<em>\1</em>"),
    (re.compile(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)"), r"<em>\1</em>"),
)


def _inline(text: str) -> str:
    """A line of Markdown, escaped, then its code, bold and emphasis."""
    text = _e(text)
    for pattern, replacement in _INLINE:
        text = pattern.sub(replacement, text)
    return text


def markdown(text: str) -> str:
    """The findings' Markdown as HTML: headings (one level below the
    page's), paragraphs, lists, code, bold and emphasis. Everything else is
    text: a link is shown as written, and markup in it as characters."""
    out: list[str] = []
    paragraph: list[str] = []
    items: list[str] = []
    ordered = False

    def flush() -> None:
        nonlocal items
        if paragraph:
            out.append(f"<p>{_inline(' '.join(paragraph))}</p>")
            paragraph.clear()
        if items:
            tag = "ol" if ordered else "ul"
            out.append(
                f"<{tag}>" + "".join(f"<li>{i}</li>" for i in items) + f"</{tag}>"
            )
            items = []

    for line in text.splitlines():
        stripped = line.strip()
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        number = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if not stripped:
            flush()
        elif heading:
            flush()
            level = min(len(heading.group(1)) + 2, 6)
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
        elif bullet or number:
            if paragraph or (items and ordered != bool(number)):
                flush()
            ordered = bool(number)
            items.append(_inline((bullet or number).group(1)))
        elif items and line[:1].isspace():
            items[-1] += " " + _inline(stripped)
        else:
            if items:
                flush()
            paragraph.append(stripped)
    flush()
    return "\n".join(out)


# --- figures -------------------------------------------------------------------


def _anchor(section_id: str) -> str:
    return f"section-{section_id}"


def _svg(path: Path, prefix: str, label: str) -> str:
    """The SVG at *path* as an element of the page: without its XML
    prolog and metadata, every id in it prefixed with *prefix* so that two
    figures' ids never meet, and labelled for a screen reader."""
    text = path.read_text(encoding="utf-8")
    text = text[text.index("<svg") :]
    text = re.sub(r"<metadata>.*?</metadata>\s*", "", text, flags=re.S)
    ids = set(re.findall(r'\sid="([^"]+)"', text))
    text = re.sub(r'(\sid=")([^"]+)"', lambda m: f'{m[1]}{prefix}{m[2]}"', text)
    text = re.sub(
        r"url\(#([^)]+)\)",
        lambda m: f"url(#{prefix}{m[1]})" if m[1] in ids else m[0],
        text,
    )
    text = re.sub(
        r'((?:xlink:)?href=")#([^"]+)"',
        lambda m: f'{m[1]}#{prefix}{m[2]}"' if m[2] in ids else m[0],
        text,
    )
    return text.replace("<svg", f'<svg role="img" aria-label="{_e(label)}"', 1)


def _plain(drawn: Any) -> dict[str, Any]:
    """A plotly figure as plain JSON values, each number to
    :data:`DIGITS` significant digits."""
    return _rounded(json.loads(drawn.to_json(validate=False, engine="json")))


def _rounded(value: Any) -> Any:
    if isinstance(value, float):
        return float(f"{value:.{DIGITS}g}")
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return value


def _diff(a: Any, b: Any) -> Any:
    """What *b* changes of *a*, as the page's script merges it: a mapping
    of the keys that differ, a list of objects as each item's change under
    :data:`_ITEMS` (None for an item the same), anything else whole."""
    if isinstance(a, dict) and isinstance(b, dict):
        patch = {}
        for key, value in b.items():
            if key not in a:
                patch[key] = value
            elif a[key] != value:
                patch[key] = _diff(a[key], value)
        for key in a:
            if key not in b:
                patch[key] = None
        return patch
    if (
        isinstance(a, list)
        and isinstance(b, list)
        and len(a) == len(b)
        and all(isinstance(x, dict) and isinstance(y, dict) for x, y in zip(a, b))
    ):
        return {_ITEMS: [None if x == y else _diff(x, y) for x, y in zip(a, b)]}
    return b


def _long_series(fig: Figure) -> list[int]:
    """The panels of *fig* that are series over more than a week of time."""
    long = []
    for index, panel in enumerate(fig.panels):
        if panel.primitive != "series" or not common.time_kind(fig, panel, "x"):
            continue
        times = fig.frame(panel)[panel.encodings["x"]].dropna()
        if len(times) and times.max() - times.min() > WEEK:
            long.append(index)
    return long


def _plotly(fig: Figure, theme: _themes.Theme) -> tuple[dict[str, Any], bool]:
    """*fig* drawn with plotly in *theme*, as plain JSON values, for a
    section that states its title, subtitle and notes itself: the figure
    without them, a range slider under each series longer than a week (the
    lowest one alone when the panels share their x). And whether it has a
    slider."""
    from .. import render

    drawn = render.plotly(fig, theme=theme)
    arrangement = common.arrange(fig, theme)
    long = _long_series(fig)
    if long and fig.share_x:
        plotted = [i for i, p in enumerate(fig.panels) if p.primitive != "table"]
        long = [max(plotted, key=lambda i: arrangement.cells[i])]
    for index in long:
        row, column = arrangement.cells[index]
        axis = drawn.get_subplot(row + 1, column + 1).xaxis.plotly_name
        drawn.layout[axis].rangeslider = {
            "visible": True,
            "thickness": SLIDER_THICKNESS,
            "bgcolor": theme.plot,
            "bordercolor": theme.grid,
            "borderwidth": 1,
        }
    document = _plain(drawn)
    layout = document["layout"]
    header = round(arrangement.header)
    layout["title"]["text"] = ""
    layout["margin"]["t"] = max(layout["margin"]["t"] - header, 24)
    layout["height"] -= header
    notes = common.note_lines(fig, theme)
    if notes:
        from ..render.plotly import escape

        text = "<br>".join(escape(note) for note in notes)
        annotations = layout.get("annotations", [])
        kept = [a for a in annotations if a.get("text") != text]
        if len(kept) < len(annotations):
            layout["annotations"] = kept
            footer = round(arrangement.footer)
            layout["margin"]["b"] -= footer
            layout["height"] -= footer
    return document, bool(long)


def _interactive(fig: Figure, section_id: str) -> tuple[str, str, int, bool]:
    """A figure's plot element, its JSON element, its height in CSS pixels
    and whether it has a range slider. The JSON holds the light theme's
    figure, and what the dark one changes of it."""
    from ..render.plotly import CONFIG

    light, slider = _plotly(fig, _themes.LIGHT)
    dark, _ = _plotly(fig, _themes.DARK)
    data_id = f"figure-{section_id}"
    document = {
        "figure": light,
        "dark": _diff(light, dark),
        "config": dict(CONFIG),
    }
    height = int(light["layout"]["height"])
    plot = (
        f'<div class="plot" id="plot-{section_id}" data-figure="{data_id}" '
        f'role="img" aria-label="{_e(fig.title)}"></div>'
    )
    data = (
        f'<script type="application/json" id="{data_id}">'
        f"{_script_json(document)}</script>"
    )
    return plot, data, height, slider


# --- the page ------------------------------------------------------------------


def _template() -> string.Template:
    text = resources.files(__package__).joinpath("templates/page.html")
    return string.Template(text.read_text(encoding="utf-8"))


def _colours(theme: _themes.Theme, indent: str) -> str:
    """The theme's colours as CSS variables."""
    colours = {"ground": theme.grounds[1]}
    colours |= {name: getattr(theme, token) for name, token in _PAGE_COLOURS.items()}
    return "\n".join(f"{indent}--{name}: {value};" for name, value in colours.items())


def _families(names: tuple[str, ...]) -> str:
    generic = {"sans-serif", "serif", "monospace"}
    return ", ".join(name if name in generic else f'"{name}"' for name in names)


def _head(plotlyjs: str | None) -> str:
    """How the page loads plotly.js."""
    if plotlyjs is None:
        return ""
    from plotly.offline import get_plotlyjs, get_plotlyjs_version

    source = get_plotlyjs()
    if plotlyjs == "inline":
        return f"<script>{source}</script>"
    digest = hashlib.sha256(source.encode("utf-8")).digest()
    integrity = "sha256-" + base64.b64encode(digest).decode("ascii")
    url = f"https://cdn.plot.ly/plotly-{get_plotlyjs_version()}.min.js"
    return (
        f'<script src="{url}" integrity="{integrity}" crossorigin="anonymous"></script>'
    )


def _facts(pairs: list[tuple[str, str]], css: str = "facts") -> str:
    rows = "".join(f"<dt>{_e(name)}</dt><dd>{_e(value)}</dd>" for name, value in pairs)
    return f'<dl class="{css}">{rows}</dl>'


def _scope_text(scope: Mapping[str, Any]) -> str:
    requested = scope.get("requested") or {}
    parts = [
        f"{name} {_value(value)}"
        for name, value in requested.items()
        if value not in (None, [], "")
    ]
    return "; ".join(parts) or _NONE


def _zone(manifest: Mapping[str, Any]) -> str:
    """The zone the figures are drawn in, and the scope's name for it when
    that is another (``instrument``)."""
    asked = (manifest.get("scope") or {}).get("tz")
    shown = (manifest.get("store") or {}).get("display_tz") or asked
    if shown is None:
        return _NONE
    return shown if asked in (None, shown) else f"{shown} ({asked})"


def _counts(sections: list[Mapping[str, Any]]) -> str:
    counts = [
        f"{sum(s['status'] == status for s in sections)} {status}"
        for status in ("drawn", "failed", "unavailable")
    ]
    return ", ".join(counts)


def _findings(bundle: "Bundle") -> str:
    """The findings as the lead, headed as authored and naming who wrote
    them; none without."""
    path = bundle.path / _findings_file.FILE
    entry = bundle.manifest.get("findings")
    if not entry or not path.exists():
        return ""
    text = _findings_file.narrative(path.read_text(encoding="utf-8"))
    author = entry.get("author")
    return (
        '<article class="findings" id="findings" aria-labelledby="findings-title">'
        f'<h2 id="findings-title">{_e(_findings_file.HEADING)}</h2>'
        f'<div class="authored"><p><strong>{_e(_findings_file.lead(author))}'
        f"</strong> {_e(_findings_file.LABEL)}</p></div>{markdown(text)}</article>"
    )


def _not_drawn(entry: Mapping[str, Any]) -> str:
    """What a section that was not drawn says: why, with its error."""
    error = entry.get("error") or {}
    if entry["status"] == "unavailable":
        lead = "This chart is not in this version of mascope_viz."
    else:
        lead = "This chart could not be drawn."
    message = error.get("message") or ""
    kind = error.get("type")
    detail = f"{kind}: {message}" if kind and entry["status"] == "failed" else message
    return f'<p class="error">{_e(lead)} {_e(detail)}</p>'


@dataclass
class _Page:
    """The sections of a dashboard, as :func:`build` writes them."""

    bundle: "Bundle"
    static: bool
    budget: int
    written: Written
    #: Each interactive figure's height, as CSS rules for the page's head.
    sizes: list[str] = field(default_factory=list)

    def section(self, number: int, entry: Mapping[str, Any]) -> tuple[str, str]:
        """A section's element and its line of the contents."""
        sid = entry["id"]
        fig = self.bundle.figures.get(sid)
        title = entry.get("title") or (fig.title if fig else None) or entry["chart"]
        anchor = _anchor(sid)
        line = f'<li value="{number}"><a href="#{anchor}">{_e(title)}</a>'
        if entry["status"] != "drawn":
            line += f' <span class="status">({_e(entry["status"])})</span>'
        line += "</li>"
        heading = (
            f'<h2 id="{anchor}-title"><span class="number">{number}</span>'
            f"{_e(title)}</h2>"
        )
        if entry["status"] != "drawn":
            body = _not_drawn(entry)
        elif self.static:
            body = self.picture(entry, title)
        elif fig is None:
            self.written.pictures.append(sid)
            body = self.subtitle(entry.get("subtitle")) + self.picture(
                entry,
                title,
                "Drawn as a picture: the bundle holds no figure to draw interactively.",
            )
        elif marks(fig) > self.budget:
            self.written.pictures.append(sid)
            body = self.subtitle(fig.subtitle) + self.picture(
                entry,
                title,
                f"Drawn as a picture: its {marks(fig):,} marks are more than the "
                f"dashboard draws interactively ({self.budget:,}).",
            )
        else:
            body = self.interactive(entry, fig)
        element = (
            f'<section id="{anchor}" aria-labelledby="{anchor}-title">\n'
            f"{heading}\n{body}\n</section>"
        )
        return element, line

    @staticmethod
    def subtitle(text: str | None) -> str:
        return f'<p class="subtitle">{_e(text)}</p>\n' if text else ""

    @staticmethod
    def caption(entry: Mapping[str, Any]) -> str:
        text = entry.get("caption")
        return f"<figcaption>{_e(text)}</figcaption>" if text else ""

    def picture(self, entry: Mapping[str, Any], title: str, why: str = "") -> str:
        """The section's SVG from the bundle, with its caption."""
        sid = entry["id"]
        reason = f'<p class="over">{_e(why)}</p>\n' if why else ""
        svg = self.bundle.path / "figures" / f"{sid}.svg"
        if not svg.exists():
            return reason + f'<p class="error">figures/{_e(sid)}.svg is missing.</p>'
        picture = _svg(svg, f"{sid}-", title)
        return (
            f'{reason}<figure><div class="picture">{picture}</div>'
            f"{self.caption(entry)}</figure>"
        )

    def interactive(self, entry: Mapping[str, Any], fig: Figure) -> str:
        """The section's figure drawn by plotly.js, with its subtitle, its
        caption, its notes and its JSON."""
        sid = entry["id"]
        plot, data, height, slider = _interactive(fig, sid)
        if slider:
            self.written.sliders.append(sid)
        self.sizes.append(f'[id="plot-{sid}"] {{ height: {height}px; }}')
        notes = common.notes(fig)
        listed = (
            '<ul class="notes">'
            + "".join(f"<li>{_e(n)}</li>" for n in notes)
            + "</ul>\n"
            if notes
            else ""
        )
        return (
            f"{self.subtitle(fig.subtitle)}<figure>{plot}{self.caption(entry)}</figure>\n"
            f"{listed}{data}"
        )


def _footer(manifest: Mapping[str, Any]) -> str:
    store = manifest.get("store") or {}
    versions = manifest.get("versions") or {}
    facts = [
        ("Bundle", manifest.get("name")),
        ("Made (UTC)", manifest.get("generated_utc")),
        ("Recipe", manifest.get("recipe")),
        ("Parameters", _value(manifest.get("params"))),
        ("Scope", _value((manifest.get("scope") or {}).get("requested"))),
        ("Time zone", _zone(manifest)),
        ("Store", store.get("key")),
        ("Synced (UTC)", store.get("synced_utc")),
        ("Complete", _value(store.get("complete"))),
        ("Engine runs", _value(store.get("runs"))),
        ("Mixed runs", _value(store.get("mixed_runs"))),
        ("Server", _value(store.get("server"))),
        ("Provenance", _value(store.get("provenance"))),
        ("Mark budget", _value(manifest.get("budget"))),
        ("Versions", "; ".join(f"{k} {_value(v)}" for k, v in versions.items())),
    ]
    rows = []
    for entry in manifest.get("sections", []):
        rows.append(
            "<tr>"
            f'<td><a href="#{_anchor(entry["id"])}">{_e(entry["id"])}</a></td>'
            f"<td>{_e(entry['chart'])}</td>"
            f"<td>{_e(entry['status'])}</td>"
            f"<td>{_e(_value(entry.get('marks')))}</td>"
            f"<td>{_e(_value(entry.get('coarsened_from')))}</td>"
            "</tr>"
        )
    table = (
        '<div class="table-wrap"><table><thead><tr><th scope="col">Section</th>'
        '<th scope="col">Chart</th><th scope="col">Status</th>'
        '<th scope="col">Marks</th><th scope="col">Coarsened from</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )
    return (
        '<footer id="manifest" aria-labelledby="manifest-title">'
        '<h2 id="manifest-title">Manifest</h2>'
        f"{_facts([(k, _value(v)) for k, v in facts])}{table}</footer>"
    )


def build(
    bundle: "Bundle",
    path: "str | Path | None" = None,
    *,
    plotlyjs: str = "inline",
    static: bool = False,
    budget: int = BUDGET,
) -> Written:
    """Write *bundle*'s dashboard to *path* (the bundle's
    ``dashboard.html`` when not given).

    :param bundle: What :func:`mascope_viz.digest.build.build` returned:
        its manifest, its figures and its directory, whose SVGs a static
        dashboard embeds.
    :param plotlyjs: ``inline`` embeds plotly.js, so the page opens
        offline; ``cdn`` loads it from plotly's CDN, for a small file.
        Ignored by a static dashboard.
    :param static: Embed every figure's SVG, and no script.
    :param budget: The marks a figure may hold to be drawn interactively
        (:func:`marks`); one with more is drawn as its SVG.
    :return: What was written.
    :raises ValueError: *plotlyjs* is none of :data:`PLOTLYJS`.
    """
    check_plotlyjs(plotlyjs)
    path = Path(path) if path is not None else bundle.path / DASHBOARD
    manifest = bundle.manifest
    written = Written(path=path, plotlyjs=None if static else plotlyjs, static=static)

    drawing = _Page(bundle, static, budget, written)
    sections, contents = [], []
    for number, entry in enumerate(manifest["sections"], 1):
        element, line = drawing.section(number, entry)
        sections.append(element)
        contents.append(line)
    findings = _findings(bundle)
    if findings:
        contents.insert(
            0,
            '<li class="aside"><a href="#findings">'
            f"{_e(_findings_file.HEADING)}</a></li>",
        )
    contents.append('<li class="aside"><a href="#manifest">Manifest</a></li>')

    cover = manifest.get("cover") or {}
    title = cover.get("title") or "Digest"
    about = cover.get("about")
    scope = manifest.get("scope") or {}
    facts = [
        ("Scope", _scope_text(scope)),
        ("Time zone", _zone(manifest)),
        ("Made (UTC)", manifest.get("generated_utc") or _NONE),
        ("Synced (UTC)", _value((manifest.get("store") or {}).get("synced_utc"))),
        ("Sections", _counts(manifest["sections"])),
    ]
    interactive = bool(drawing.sizes)
    page = _template().substitute(
        version=_e(_version()),
        title=_e(title),
        kicker=_e(f"{manifest.get('recipe', 'digest')} digest"),
        about=f'<p class="about">{_e(about)}</p>' if about else "",
        facts=_facts(facts),
        light=_colours(_themes.LIGHT, "  "),
        dark=_colours(_themes.DARK, "    "),
        families=_families(_themes.LIGHT.type.families),
        mono=_families(_themes.LIGHT.type.mono),
        sizes="\n".join(drawing.sizes),
        head=_head(written.plotlyjs) if interactive else "",
        contents="\n".join(contents),
        findings=findings,
        sections="\n".join(sections),
        footer=_footer(manifest),
        script=_ticks_script() + SCRIPT if interactive else "",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    written.size = path.stat().st_size
    return written


def _version() -> str:
    try:
        return metadata.version("mascope_viz")
    except metadata.PackageNotFoundError:
        return "unknown"
