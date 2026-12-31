"""The fixture specs the web app's Figure renderer is checked against.

The app draws a Figure spec with plotly.js in
``server/frontend/src/lib/charts/FigureRenderer.vue``, and has to draw it as
this package's plotly renderer does, so a spec reads the same in the app and
in ``dashboard.html``. Its contract test
(``server/frontend/tests/unit/lib/charts/figureRenderer.spec.js``) reads the
documents this module writes: each a fixture spec beside what
:func:`mascope_viz.render.plotly` drew from it, every trace's type, subplot
and legend entry and every axis' type and range. The theme's tokens go
beside them, so the app's copy of the palettes is checked against the
package's.

The specs are the renderer fixtures of :mod:`fixtures.specs`, one per
primitive and two of several panels, and a week of the synthetic campaign
(:mod:`fixtures.campaign`) drawn by the chart kinds: the band, the event
and gap spans and the run-change rule there are what the chart kinds give,
not what a test wrote. ``test_figure_contract.py`` fails when the copies
fall behind the package; write them again with::

    uv run python libraries/viz/tests/fixtures/figure_contract.py

from the repository's root.
"""

import json
import sys
import tempfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pandas as pd

from mascope_viz import render
from mascope_viz.charts import Figure, registry
from mascope_viz.data import store as store_module
from mascope_viz.data.store import CampaignStore, sync
from mascope_viz.render import theme as themes


try:
    from . import specs
    from .campaign import HALIDE_NEGATIVE, EpisodeSpec, generate
    from .server import SCOPE, FakeClient
except ImportError:  # run as a script: the tests folder is not a package
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from fixtures import specs
    from fixtures.campaign import HALIDE_NEGATIVE, EpisodeSpec, generate
    from fixtures.server import SCOPE, FakeClient


#: Where the app's contract test reads the documents, from the repository's
#: root.
TARGET = Path("server/frontend/tests/unit/lib/charts/figures")

#: A week of the halide chemistry, small enough to commit what the chart
#: kinds draw of it: the run change on day 3, the acquisition gap on day 5
#: and one episode on days 1 and 2, a sample every five minutes.
WEEK = replace(
    HALIDE_NEGATIVE,
    name="contract_week",
    days=7,
    n_species=12,
    n_targets=4,
    sample_minutes=5,
    run_change_day=3,
    gap_day=5,
    n_renamed=2,
    tic_step_at=pd.Timedelta(days=4, hours=12),
    episodes=(
        EpisodeSpec(
            pd.Timedelta(days=1, hours=9),
            pd.Timedelta(days=2, hours=3),
            6.0,
            (1, 3, 5),
        ),
    ),
)

#: The episode as species_series takes it, to shade.
EVENT = {
    "start": "2026-06-02T12:00:00+03:00",
    "end": "2026-06-03T06:00:00+03:00",
    "label": "episode",
}

#: The chart kinds drawn over the week, by fixture name: the kind and its
#: parameters, each chosen to keep the document small.
KINDS: dict[str, tuple[str, dict[str, Any]]] = {
    "campaign_species_series": (
        "species_series",
        {"species": "top:3", "cadence": "1h", "events": [EVENT]},
    ),
    "campaign_species_overlay": (
        "species_series",
        {"species": "top:3", "cadence": "1h", "layout": "overlay", "y": "linear"},
    ),
    "campaign_coverage": ("coverage", {}),
    "campaign_diurnal": ("diurnal", {"species": "top:2"}),
    "campaign_period_boxes": ("period_boxes", {"species": "top:3", "period": "day"}),
    "campaign_period_spectrum": (
        "period_spectrum",
        {
            "start": "2026-06-02T00:00:00+03:00",
            "end": "2026-06-03T00:00:00+03:00",
            "other_start": "2026-06-04T00:00:00+03:00",
            "other_end": "2026-06-05T00:00:00+03:00",
        },
    ),
    "campaign_van_krevelen": ("van_krevelen", {}),
    "campaign_top_species": ("top_species", {"n": 5, "period": "day"}),
    "campaign_instrument_signal": ("instrument_signal", {}),
}


def week_store(root: Path) -> CampaignStore:
    """:data:`WEEK` synced into a campaign store under *root*, a day after
    it ended."""
    campaign = generate(WEEK, seed=0)
    patch = _Patch()
    try:
        patch.set(store_module, "_now", lambda: pd.Timestamp("2026-06-09T00:00Z"))
        patch.set(store_module.time, "sleep", lambda seconds: None)
        return sync(FakeClient(campaign), SCOPE, root=root).store
    finally:
        patch.undo()


class _Patch:
    """Attributes set for a while, without pytest."""

    def __init__(self) -> None:
        self._undo: list[tuple[Any, str, Any]] = []

    def set(self, owner: Any, name: str, value: Any) -> None:
        self._undo.append((owner, name, getattr(owner, name)))
        setattr(owner, name, value)

    def undo(self) -> None:
        while self._undo:
            owner, name, value = self._undo.pop()
            setattr(owner, name, value)


def figures(store: CampaignStore) -> dict[str, Figure]:
    """Every fixture figure, by name: the renderer fixtures, then the chart
    kinds over the week in *store*."""
    made: dict[str, Callable[[], Figure]] = {
        **specs.FIGURES,
        "everything": specs.everything,
        **specs.EXTRA,
    }
    out = {name: make() for name, make in made.items()}
    for name, (kind, params) in KINDS.items():
        out[name] = registry.get(kind).build(store, **params)
    return out


def drawn(fig: Figure) -> dict[str, Any]:
    """What the plotly renderer drew from *fig*, in the light theme:

    - each trace's type, its subplot's axes, its legend name and whether its
      legend entry shows, its mode, its fill and fill colour, how many points
      it has, its line's and its markers' colours, the ends of its colour
      scale and its colour bar's ticks; a table's domain;
    - each axis' type and range (None where plotly.js chooses), its domain,
      and the axis a shared x matches, its tick labels off;
    - each shape (a span's band, a rule, a baseline): where it stands and
      its colours;
    - each annotation (a mark's label on its line, a panel's title, the
      notes): its text and where it stands.

    A number is rounded to six places, so a domain computed in another
    order compares equal.
    """
    drawing = render.plotly(fig, theme="light")
    traces = []
    for trace in drawing.data:
        entry: dict[str, Any] = {"type": trace.type}
        if trace.type == "table":
            entry["domain"] = {
                axis: [_round(float(end)) for end in trace.domain[axis]]
                for axis in ("x", "y")
            }
        else:
            entry.update(_colours(trace))
            entry["xaxis"] = trace.xaxis or "x"
            entry["yaxis"] = trace.yaxis or "y"
            entry["name"] = trace.name
            entry["showlegend"] = trace.showlegend
            entry["mode"] = getattr(trace, "mode", None)
            entry["fill"] = getattr(trace, "fill", None)
            entry["fillcolor"] = getattr(trace, "fillcolor", None)
            points = trace.x if trace.x is not None else trace.y
            entry["points"] = len(points) if points is not None else None
        traces.append(entry)
    layout = drawing.layout.to_plotly_json()
    axes = {}
    for name in sorted(layout, key=_axis_order):
        if name.startswith(("xaxis", "yaxis")):
            axis = layout[name]
            ends = axis.get("range")
            axes[name] = {
                "type": axis.get("type"),
                "range": list(ends) if ends is not None else None,
                "domain": [_round(float(end)) for end in axis.get("domain", [0, 1])],
                "matches": axis.get("matches"),
                "showticklabels": axis.get("showticklabels"),
            }
    shapes = [
        {
            "type": shape.get("type"),
            "xref": shape.get("xref"),
            "yref": shape.get("yref"),
            "x0": _round(shape.get("x0")),
            "x1": _round(shape.get("x1")),
            "y0": _round(shape.get("y0")),
            "y1": _round(shape.get("y1")),
            "fillcolor": shape.get("fillcolor"),
            "line": (shape.get("line") or {}).get("color"),
            "layer": shape.get("layer"),
        }
        for shape in layout.get("shapes", [])
    ]
    annotations = [
        {
            "text": note.get("text"),
            "xref": note.get("xref"),
            "yref": note.get("yref"),
            "x": _round(note.get("x")),
            "y": _round(note.get("y")),
            "xanchor": note.get("xanchor"),
            "yanchor": note.get("yanchor"),
            "yshift": _round(note.get("yshift")),
        }
        for note in layout.get("annotations", [])
    ]
    return {
        "traces": traces,
        "axes": axes,
        "shapes": shapes,
        "annotations": annotations,
    }


def _colours(trace: Any) -> dict[str, Any]:
    """A trace's colours: its line's, its markers' (each colour once, in
    order, for markers coloured one by one), the ends of its colour scale and
    its colour bar's tick labels."""
    plain = trace.to_plotly_json()
    marker = plain.get("marker") or {}
    colours = marker.get("color")
    if isinstance(colours, (list, tuple)):
        colours = sorted({c for c in colours if isinstance(c, str)})
    elif not isinstance(colours, str):
        colours = None
    ends = (plain.get("zmin"), plain.get("zmax"))
    if ends == (None, None):
        ends = (marker.get("cmin"), marker.get("cmax"))
    bar = plain.get("colorbar") or marker.get("colorbar") or {}
    ticks = bar.get("ticktext")
    return {
        "line": (plain.get("line") or {}).get("color"),
        "marker": colours,
        "scale": None if ends == (None, None) else [_round(float(e)) for e in ends],
        "ticks": list(ticks) if ticks is not None else None,
    }


def _round(value: Any) -> Any:
    """A number to six places, anything else as it is."""
    if isinstance(value, float):
        return round(value, 6)
    return value


def _axis_order(name: str) -> tuple[str, int]:
    for prefix in ("xaxis", "yaxis"):
        if name.startswith(prefix):
            return prefix, int(name[len(prefix) :] or 1)
    return name, 0


def theme_document() -> dict[str, Any]:
    """Each theme's tokens and palettes, as the app's copy must read them."""
    out = {}
    for name in themes.THEMES:
        theme = themes.get(name)
        out[name] = {
            "tokens": theme.tokens(),
            "categorical": list(theme.categorical),
            "sequential": list(theme.sequential),
            "diverging": list(theme.diverging),
            "marks": {
                field: getattr(theme.marks, field)
                for field in theme.marks.__dataclass_fields__
            },
        }
    return out


def documents(store: CampaignStore) -> dict[str, str]:
    """Every file the contract test reads, by file name, as text."""
    out = {}
    for name, fig in figures(store).items():
        document = {"spec": fig.to_dict(), "plotly": drawn(fig)}
        out[f"{name}.json"] = _text(document)
    out["theme.json"] = _text(theme_document())
    return out


def _text(document: Any) -> str:
    return (
        json.dumps(document, allow_nan=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    )


def write(target: Path) -> list[Path]:
    """Write every document into *target*, removing any other JSON there."""
    with tempfile.TemporaryDirectory() as root:
        texts = documents(week_store(Path(root)))
    target.mkdir(parents=True, exist_ok=True)
    for stale in target.glob("*.json"):
        if stale.name not in texts:
            stale.unlink()
    written = []
    for name, text in texts.items():
        path = target / name
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":
    for path in write(TARGET):
        print(f"{path}: {path.stat().st_size:,} bytes")
