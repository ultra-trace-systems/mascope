"""Drawing a digest into a bundle directory (``docs/dev/visual_digest.md``,
section 2.6).

:func:`build` draws every section once and writes::

    <scope-slug>_<recipe>_<YYYY-MM-DDTHHMMSSZ>/
      figures/<id>.png|svg|html   every chart, both forms, and interactive
      figures/plotly.min.js       the one plotly.js the HTML figures load
      data/<id>.csv               the frame behind every chart
      summary.json                every chart's summary, by section id
      manifest.json               scope, recipe, parameters, store
                                  provenance, versions, timings, and what
                                  became of each section and the report
      findings.md                 the authored narrative, when given
      report.pdf                  the report (:mod:`.pdf`), A4,
                                  byte-deterministic

A section whose chart raises, or whose figure cannot be written, is
recorded in the manifest with its error, its files are removed, and the
other sections are drawn all the same. A section of a chart kind this
version does not have is recorded as unavailable. A bundle is never
written over: a second build in the same second gets a name of its own.
A report that cannot be written at all is recorded in the manifest, and
the rest of the bundle stands.
"""

import datetime
import json
import math
import platform
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..charts import registry
from ..charts.spec import Figure
from ..data.store import CampaignStore
from ..errors import VizError
from . import pdf
from .model import Digest, caption, slug


#: The figure files of a section, by extension: PNG and SVG drawn with
#: matplotlib, HTML with plotly.
FIGURE_FORMATS = ("png", "svg", "html")

#: The packages whose versions a manifest records.
VERSIONED = (
    "mascope_viz",
    "mascope_sdk",
    "pandas",
    "numpy",
    "pyarrow",
    "matplotlib",
    "plotly",
)

#: The label at the head of ``findings.md``: the narrative is authored,
#: the rest of the bundle computed (section 2.7).
FINDINGS_LABEL = (
    "> **Authored.** This narrative was written by a person or an agent, "
    "not computed by mascope-viz. The figures, the captions and "
    "`summary.json` are computed; every number here should be one "
    "`summary.json` holds."
)

#: The manifest's format, raised when a field changes meaning.
MANIFEST_VERSION = 1

#: What a section's ``status`` may be.
STATUSES = ("drawn", "failed", "unavailable")


@dataclass
class Bundle:
    """A digest drawn.

    :ivar path: The bundle's directory.
    :ivar manifest: ``manifest.json``'s content.
    :ivar summary: ``summary.json``'s content: each drawn section's
        summary, by its id.
    :ivar figures: Each drawn section's figure, by its id: what the report
        draws (:func:`mascope_viz.digest.pdf.build`). Held in memory, not
        written.
    """

    path: Path
    manifest: dict[str, Any]
    summary: dict[str, Any] = field(default_factory=dict)
    figures: dict[str, Figure] = field(default_factory=dict, repr=False)

    def sections(self, status: str) -> list[str]:
        """The ids of the sections of *status* (:data:`STATUSES`)."""
        return [s["id"] for s in self.manifest["sections"] if s["status"] == status]

    @property
    def failed(self) -> list[str]:
        """The sections whose chart raised or could not be written."""
        return self.sections("failed")

    @property
    def unavailable(self) -> list[str]:
        """The sections of a chart kind this version does not have."""
        return self.sections("unavailable")


def _plain(value: Any) -> Any:
    """*value* as plain JSON values: times as ISO text (a NumPy time in
    UTC), durations as seconds, NaN as None."""
    if isinstance(value, Mapping):
        return {str(name): _plain(item) for name, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(item) for item in value]
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, np.datetime64):
        # NumPy names no zone: its time is read in UTC, as the charts' is
        return None if np.isnat(value) else pd.Timestamp(value, tz="UTC").isoformat()
    if isinstance(value, np.timedelta64):
        return None if np.isnat(value) else pd.Timedelta(value).total_seconds()
    if isinstance(value, (datetime.datetime, datetime.date)):  # pd.Timestamp too
        return value.isoformat()
    if isinstance(value, datetime.timedelta):  # pd.Timedelta too
        return value.total_seconds()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _write_json(path: Path, content: Any) -> None:
    path.write_text(
        json.dumps(_plain(content), indent=1, allow_nan=False) + "\n", encoding="ascii"
    )


def _version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def versions() -> dict[str, str | None]:
    """The versions a manifest records: Python's and :data:`VERSIONED`'s."""
    return {"python": platform.python_version()} | {
        package: _version(package) for package in VERSIONED
    }


def bundle_name(digest: Digest, at: pd.Timestamp) -> str:
    """``<scope-slug>_<recipe>_<YYYY-MM-DDTHHMMSSZ>``, *at* in UTC."""
    stamp = at.tz_convert("UTC").strftime("%Y-%m-%dT%H%M%SZ")
    return f"{slug(digest.scope)}_{digest.recipe}_{stamp}"


def _new_directory(parent: Path, name: str) -> Path:
    """A directory *name* under *parent* that did not exist: ``name-2``,
    ``name-3``, ... when it did. Never one written before."""
    parent.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        path = parent / (name if n == 1 else f"{name}-{n}")
        try:
            path.mkdir()
        except FileExistsError:
            continue
        return path
    raise FileExistsError(f"{parent / name}: a thousand bundles of that name exist")


def _now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


def _store_block(store: CampaignStore) -> dict[str, Any]:
    """What the manifest says of the store the digest read: its scope, when
    it was synced, whether it is complete, the runs that read it and the
    server's provenance. Not its path on this machine."""
    status = store.status()
    held = status.to_dict()
    return {
        "key": held["key"],
        "scope": held["scope"],
        "server": held["server"],
        "datasets": store.meta.get("datasets"),
        "collections": store.meta.get("collections"),
        "timezone": store.meta.get("timezone"),
        "display_tz": store.meta.get("display_tz"),
        "synced_utc": held["synced_utc"],
        "complete": held["complete"],
        "failed": held["failed"],
        "mixed_runs": held["mixed_runs"],
        "runs": held["runs"],
        "run_changes": held["run_changes"],
        "rows": held["rows"],
        "n_files": held["n_files"],
        "n_unfiled": held["n_unfiled"],
        "provenance": held["provenance"],
    }


def _chart_params(kind: registry.ChartKind, given: Mapping[str, Any], digest: Digest,
                  at: pd.Timestamp) -> dict[str, Any]:  # fmt: skip
    """The parameters a section's chart is drawn with: the section's, the
    scope's zone, and the digest's moment for a chart that records when it
    was made."""
    takes = {param.name for param in kind.params}
    params = dict(given)
    if "tz" in takes and "tz" not in params:
        params["tz"] = digest.scope.tz
    if "generated_at" in takes and "generated_at" not in params:
        params["generated_at"] = at.isoformat()
    return params


def _error(error: BaseException) -> dict[str, Any]:
    """A section's failure as the manifest records it: the exception's
    type and message, and a package error's particulars (its ``error``
    code, the parameter at fault, ...)."""
    found = {"type": type(error).__name__, "message": str(error)}
    if isinstance(error, VizError):
        found |= _plain(error.to_dict())
    return found


def _targets(path: Path, section_id: str) -> list[Path]:
    """A section's files: each of :data:`FIGURE_FORMATS` under ``figures/``,
    then its frame under ``data/``."""
    figures = [path / "figures" / f"{section_id}.{f}" for f in FIGURE_FORMATS]
    return figures + [path / "data" / f"{section_id}.csv"]


def _write_figure(fig: Figure, targets: list[Path], plotlyjs: str) -> None:
    """*fig* written to its *targets* (:func:`_targets`)."""
    from .. import render

    *figures, csv = targets
    for target in figures:
        if target.suffix == ".html":
            render.save(fig, target, plotlyjs=plotlyjs)
        else:
            render.save(fig, target)
    fig.data.to_csv(csv, index=False)


def _relative(paths: list[Path], root: Path) -> list[str]:
    return [path.relative_to(root).as_posix() for path in paths]


def build(
    digest: Digest,
    store: CampaignStore,
    out_dir: "str | Path",
    *,
    now: "pd.Timestamp | str | None" = None,
    plotlyjs: str = "directory",
    report: bool = True,
    dpi: int = pdf.DPI,
) -> Bundle:
    """Draw *digest* over *store* into a new bundle under *out_dir*.

    :param now: The moment the digest is made, which its name and its
        cover carry; the clock's when not given.
    :param plotlyjs: How the HTML figures load plotly.js: ``directory``
        (the default) writes it once beside them, so they open offline;
        ``inline`` embeds it in each; ``cdn`` loads it from plotly's CDN.
    :param report: Whether to write ``report.pdf``.
    :param dpi: The resolution the report embeds its charts at
        (:data:`~mascope_viz.digest.pdf.DPI_RANGE`); lower for a smaller
        file.
    :return: The bundle: its path, its manifest, its summary and its
        figures.
    :raises ValueError: *dpi* is out of range; nothing is written.
    """
    started = time.perf_counter()
    if report:
        dpi = pdf.check_dpi(dpi)
    at = _now() if now is None else pd.Timestamp(now)
    if at.tzinfo is None:
        at = at.tz_localize("UTC")
    path = _new_directory(Path(out_dir), bundle_name(digest, at))
    (path / "figures").mkdir()
    (path / "data").mkdir()

    summary: dict[str, Any] = {}
    figures: dict[str, Figure] = {}
    sections: list[dict[str, Any]] = []
    for section in digest.sections:
        entry: dict[str, Any] = {
            "id": section.id,
            "chart": section.chart_id,
            "params": _plain(section.params),
            "status": "drawn",
            "caption": None,
            "notes": [],
            "files": [],
            "error": None,
            "seconds": {"draw": None, "write": None},
        }
        sections.append(entry)
        try:
            kind = registry.get(section.chart_id)
        except KeyError:
            entry["status"] = "unavailable"
            entry["error"] = {
                "type": "UnknownChart",
                "message": f"mascope_viz {_version('mascope_viz')} has no chart "
                f"kind {section.chart_id!r} yet: the section is drawn once it does",
            }
            continue
        params = _chart_params(kind, section.params, digest, at)
        entry["params"] = _plain(params)

        drawing = time.perf_counter()
        try:
            fig = kind.build(store, **params)
        except Exception as e:  # a section's chart, whatever it raises
            entry["status"] = "failed"
            entry["error"] = _error(e)
            entry["seconds"]["draw"] = time.perf_counter() - drawing
            continue
        entry["seconds"]["draw"] = time.perf_counter() - drawing

        writing = time.perf_counter()
        targets = _targets(path, section.id)
        try:
            _write_figure(fig, targets, plotlyjs)
        except Exception as e:  # a figure a renderer cannot draw
            entry["status"] = "failed"
            entry["error"] = _error(e)
            for target in targets:
                target.unlink(missing_ok=True)
            entry["seconds"]["write"] = time.perf_counter() - writing
            continue
        entry["seconds"]["write"] = time.perf_counter() - writing
        entry["files"] = _relative(targets, path)
        entry["title"] = fig.title
        entry["subtitle"] = fig.subtitle
        entry["notes"] = list(fig.notes)
        summary[section.id] = fig.summary
        figures[section.id] = fig
        if section.caption_template is not None:
            try:
                entry["caption"] = caption(section.caption_template, fig.summary)
            except (KeyError, ValueError, IndexError) as e:
                entry["caption_error"] = _error(e)

    files = ["summary.json", "manifest.json"]
    if digest.findings is not None:
        text = digest.findings.strip("\n")
        (path / "findings.md").write_text(
            f"# Findings\n\n{FINDINGS_LABEL}\n\n{text}\n", encoding="utf-8"
        )
        files.append("findings.md")
    if (path / "figures" / "plotly.min.js").exists():
        files.append("figures/plotly.min.js")
    _write_json(path / "summary.json", summary)

    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "name": path.name,
        "generated_utc": at.tz_convert("UTC").isoformat(),
        "recipe": digest.recipe,
        "params": _plain(digest.params),
        "scope": {"requested": digest.scope.content(), "tz": digest.scope.tz},
        "cover": digest.cover.to_dict(),
        "store": _store_block(store),
        "versions": versions(),
        "sections": sections,
        "files": files,
        "findings": (
            {"file": "findings.md", "authored": True}
            if digest.findings is not None
            else None
        ),
        "report": None,
    }
    plain_summary = _plain(summary)
    if report:
        manifest["report"] = _report(
            Bundle(path, _plain(manifest), plain_summary, figures), dpi
        )
        if manifest["report"]["error"] is None:
            files.append(pdf.REPORT)
    manifest["seconds"] = time.perf_counter() - started
    _write_json(path / "manifest.json", manifest)
    return Bundle(
        path=path, manifest=_plain(manifest), summary=plain_summary, figures=figures
    )


def _report(bundle: Bundle, dpi: int) -> dict[str, Any]:
    """``report.pdf`` written into *bundle*, and what the manifest records
    of it: its pages and the report's own sections that raised, or the
    error that kept it from being written at all."""
    try:
        written = pdf.build(bundle, bundle.path / pdf.REPORT, dpi=dpi)
    except Exception as e:  # the report, whatever keeps it from being written
        return {"file": None, "dpi": dpi, "error": _error(e)}
    return written.to_dict() | {"error": None}
