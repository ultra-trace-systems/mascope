"""``mascope-viz``: the package's command line.

::

    mascope-viz scopes ...        what a scope covers: its batches, files
                                  and span, or the candidates of a name that
                                  matches several
    mascope-viz store sync ...    bring the scope's campaign store up to date
    mascope-viz store status ...  what the store holds and how old it is
    mascope-viz store rm ...      delete the store
    mascope-viz view NAME ...     a view of the store: its summary, and with
                                  --csv the frame written to a file
    mascope-viz list              the chart kinds: id, tier, question
    mascope-viz describe CHART    a chart kind's parameters, series and
                                  summary fields
    mascope-viz recipes [RECIPE]  the digest recipes; with an id, its
                                  parameters and sections
    mascope-viz chart CHART ...   a chart drawn over the store, written, and
                                  its summary, notes and paths printed
    mascope-viz digest RECIPE ... a recipe's digest drawn over the store into
                                  a bundle, and its path and summary printed
    mascope-viz digest findings BUNDLE PATH --author NAME
                                  the authored findings attached to a bundle,
                                  its report and dashboard drawn again
    mascope-viz check-findings BUNDLE
                                  every number of the findings that the
                                  bundle's summary.json does not hold
    mascope-viz install-skill     SKILL.md, which teaches a coding agent the
                                  package, written into a skills directory

Every command takes the same scope options (``--dataset``, ``--batches``,
``--instrument``, ``--from``, ``--to``, ``--polarity``, ``--mode``,
``--collection``, ``--tz``) and prints a summary, as text or, with
``--json``, as one JSON object; ``chart`` and ``digest`` print JSON in
any case. Only summaries and paths are printed, never
a frame (``docs/dev/visual_digest.md``, section 2.7). The output is ASCII:
a name is printed as a JSON string, other characters escaped, so it reads
the same in any console and stays a value, never part of the command's own
sentences.

The server's URL and the token come from the environment or a ``.env``
file, as the SDK reads them (``MASCOPE_URL``, ``MASCOPE_ACCESS_TOKEN``), and
so does the workspace, ``MASCOPE_WORKSPACE``, when the token's user has more
than one. ``--server`` and ``--workspace`` override the URL and the
workspace; no option takes the token. A store lives in
its server's directory (:func:`~mascope_viz.data.store.store_path`), so
``--server`` selects that too.

The exit status is 0 when the command did what it was asked, 1 when it
failed (the error is printed, as JSON with ``--json``) or a sync left a
batch behind, and 2 for a usage error, such as an unknown option or view:
click's message on stderr, and no JSON even with ``--json``. A chart's
parameter is no usage error: ``chart`` refuses an option it does not take
with exit status 1 and JSON that names it.

``chart`` takes the chart's parameters from the registry
(:mod:`mascope_viz.charts.registry`), as options it parses itself
(:data:`ENCODINGS`): a list is the option repeated, a window ``FROM..TO``.
"""

import json
import math
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Annotated, Any, NoReturn, Optional

import numpy as np
import pandas as pd
import typer
from dotenv import dotenv_values, find_dotenv

from mascope_sdk import MascopeClient
from mascope_sdk.exceptions import ConfigurationError

from .charts import registry
from .charts.registry import ChartKind, Param
from .data import views
from .data.scope import INSTRUMENT_TZ, ResolvedScope, Scope, resolve
from .data.store import CampaignStore, StoreStatus, store_path, sync
from .digest import pdf, recipes
from .errors import InvalidChart, VizError, sdk_errors


#: The views ``view`` computes, as :mod:`~mascope_viz.data.views` names them.
VIEWS = ("series", "diurnal", "periods", "coverage", "composition", "spectrum", "top")

#: How many rows of a list (batches, keys, gaps) a command prints by default.
LIMIT = 50

#: The setting of the SDK's log level, and the level the command line runs
#: the SDK at when it is not set: its INFO lines, a few per call, would bury
#: the summary.
LOG_LEVEL = "MASCOPE_SDK_LOG_LEVEL"
QUIET = "WARNING"

#: The options each view takes besides the scope's, ``--csv``, ``--limit``
#: and ``--json``.
_TAKES = {
    "series": ("keys", "cadence", "normalise", "stat", "window"),
    "diurnal": ("keys", "by", "normalise", "window"),
    "periods": ("keys", "period", "normalise", "window"),
    "coverage": ("cadence", "min_gap", "window"),
    "composition": ("keys", "period", "by", "normalise", "window"),
    "spectrum": ("keys", "normalise", "window", "other"),
    "top": ("keys", "count", "by", "period", "min_present", "normalise", "window"),
}

#: Each of those options as the command line spells it.
_SPELLED = {
    "keys": "--keys",
    "cadence": "--cadence",
    "normalise": "--normalise",
    "stat": "--stat",
    "by": "--by",
    "period": "--period",
    "count": "-n",
    "min_gap": "--min-gap",
    "min_present": "--min-present",
    "window": "--window-from/--window-to",
    "other": "--other-from/--other-to",
}

#: The views that need ``--keys``.
_NEED_KEYS = ("series", "diurnal", "periods")


# --- failures ----------------------------------------------------------------


class NotConfigured(VizError):
    """No client: no URL or token, or a workspace that does not resolve."""

    code = "not_configured"


class Ambiguous(VizError):
    """A scope with a name that matches several objects: nothing was done."""

    code = "ambiguous"

    def __init__(self, resolved: ResolvedScope):
        self.candidates = resolved.candidates
        fields = ", ".join(
            f"{name} matches {len(found)}" for name, found in self.candidates.items()
        )
        super().__init__(
            f"The scope is ambiguous ({fields}): name one by its ID. "
            "`mascope-viz scopes` with the same options lists them."
        )

    def details(self) -> dict[str, Any]:
        return {"candidates": _candidates(self.candidates)}


class NotSynced(VizError):
    """A view of a scope whose store was never synced."""

    code = "not_synced"

    def __init__(self, path: Path):
        self.path = path
        super().__init__(
            f"No store of this scope at {path}: run `mascope-viz store sync` "
            "with the same scope options first. A time without a zone is read "
            "in --tz, so give the sync's --tz too."
        )

    def details(self) -> dict[str, Any]:
        return {"path": str(self.path)}


class InvalidArgument(VizError, ValueError):
    """An option a command cannot take as written."""

    code = "invalid_argument"


class NotRemoved(VizError):
    """A store whose delete left files behind."""

    code = "not_removed"

    def __init__(self, path: Path, n_files: int, size_bytes: int):
        self.path = path
        self.n_files = n_files
        self.size_bytes = size_bytes
        super().__init__(
            f"The store at {path} was not removed: {n_files:,} file(s), "
            f"{_size(size_bytes)}, are still there. A file another program "
            "holds open, or a directory without write permission, keeps them: "
            "close or fix that and run `mascope-viz store rm` again."
        )

    def details(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "n_files": self.n_files,
            "size_bytes": self.size_bytes,
        }


# --- output ------------------------------------------------------------------


def _plain(value: Any) -> Any:
    """*value* as plain JSON values: times as ISO strings, durations in
    seconds, NaN as None."""
    if isinstance(value, dict):
        return {str(name): _plain(item) for name, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(item) for item in value]
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, pd.Timedelta):
        return value.total_seconds()
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def quoted(text: Any) -> str:
    """A name as the command line prints it: a JSON string, ASCII, with every
    other character escaped."""
    return json.dumps(str(text))


def _first_set(*values: Any, default: Any = "") -> Any:
    """The first of *values* that is set, else *default*: None, NaN and an
    empty string are not. A missing string in a frame is NaN, which is
    truthy, so ``value or default`` would print it as ``nan``."""
    for value in values:
        if value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
            continue
        if value != "":
            return value
    return default


def _ascii(text: str) -> str:
    return text.encode("ascii", "backslashreplace").decode("ascii")


def _number(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, (bool, np.bool_)):
        return "yes" if value else "no"
    if isinstance(value, (int, np.integer)):
        return f"{int(value):,}"
    value = float(value)
    return f"{value:.4g}" if math.isfinite(value) else "-"


def _share(value: Any) -> str:
    """A share from 0 to 1 as a percentage, rounded down: a share under a
    floor never reads as the floor."""
    if value is None or not math.isfinite(float(value)):
        return "-"
    return f"{math.floor(float(value) * 100 + 1e-9):d}%"


#: What ``top`` holds a key's presence to, by what it ranks by.
_PRESENT_IN = {
    "median": "the window's samples",
    "ratio": "each of the first and last periods' samples",
    "new": "the last period's samples",
}


def _when(moment: Any, zone: str | None = None) -> str:
    if moment is None or moment is pd.NaT or pd.isna(moment):
        return "-"
    moment = pd.Timestamp(moment)
    if zone is not None and moment.tzinfo is not None:
        moment = moment.tz_convert(zone)
    return moment.isoformat()


def _age(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    left, parts = int(seconds), []
    for unit, size in (("d", 86400), ("h", 3600), ("min", 60)):
        if left >= size:
            parts.append(f"{left // size} {unit}")
            left %= size
    return " ".join(parts[:2]) or f"{left} s"


def _size(n_bytes: int) -> str:
    if n_bytes < 1000:
        return f"{n_bytes} B"
    size, unit = float(n_bytes), "B"
    for unit in ("kB", "MB", "GB"):
        size /= 1000
        if size < 1000:
            break
    return f"{size:.1f} {unit}"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    """*rows* under *header* in aligned columns, two spaces in."""
    widths = [
        max(len(cell) for cell in column) for column in zip(header, *rows, strict=True)
    ]
    return [
        "  " + "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()
        for row in (header, *rows)
    ]


def _more(shown: int, total: int, what: str) -> list[str]:
    if total <= shown:
        return []
    return [f"  ... and {total - shown:,} more {what}; --limit 0 lists them all"]


def _limited(items: list[Any], limit: int) -> list[Any]:
    return items[:limit] if limit else items


def _print(payload: dict[str, Any], lines: list[str], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(_plain(payload), indent=1, allow_nan=False))
    else:
        for line in lines:
            typer.echo(_ascii(line))


def _fail(error: VizError, as_json: bool) -> NoReturn:
    if as_json:
        typer.echo(json.dumps(_plain(error.to_dict()), indent=1, allow_nan=False))
    else:
        typer.echo(_ascii(f"error: {error.message}"), err=True)
    raise typer.Exit(1)


def _command(function: Callable[..., None]) -> Callable[..., None]:
    """A command that prints its failures as the rest of its output."""

    @wraps(function)
    def run(*args: Any, **kwargs: Any) -> None:
        as_json = bool(kwargs.get("as_json"))
        try:
            function(*args, **kwargs)
        except VizError as e:
            _fail(e, as_json)

    return run


# --- the client and the scope ------------------------------------------------


def _setting(name: str) -> str | None:
    """*name* from the environment, else from the ``.env`` file the SDK
    would read."""
    if os.environ.get(name):
        return os.environ[name]
    dotenv = find_dotenv(usecwd=True)
    return (dotenv_values(dotenv).get(name) if dotenv else None) or None


def configured_workspace(given: str | None = None) -> str | None:
    """The workspace to open: *given*, else ``MASCOPE_WORKSPACE`` from the
    environment, else from the ``.env`` file the SDK would read."""
    return given or _setting("MASCOPE_WORKSPACE")


#: Where the command line reads a setting from, as the SDK does.
_READ_FROM = "in the environment or a .env file"


def _not_configured(error: ConfigurationError, server: str | None) -> NotConfigured:
    """The SDK's *error* as this command line's: which setting is missing,
    and where it takes it. The SDK's own message names its Python
    parameters."""
    if not (server or _setting("MASCOPE_URL")):
        return NotConfigured(
            f"Mascope URL not configured: set MASCOPE_URL {_READ_FROM}, or pass "
            "--server."
        )
    if not _setting("MASCOPE_ACCESS_TOKEN"):
        return NotConfigured(
            f"Mascope access token not configured: set MASCOPE_ACCESS_TOKEN "
            f"{_READ_FROM}. No option takes it: --server gives the URL alone."
        )
    # The workspace: the user has none, none of that name, or several
    return NotConfigured(
        f"{error} With mascope-viz, name it with --workspace, or "
        f"MASCOPE_WORKSPACE {_READ_FROM}."
    )


def connect(server: str | None = None, workspace: str | None = None) -> MascopeClient:
    """An SDK client, its credentials read as the SDK reads them.

    :param server: The server's URL, in place of ``MASCOPE_URL``.
    :param workspace: The workspace, by name or ID, in place of
        ``MASCOPE_WORKSPACE``.
    :raises NotConfigured: When the URL, the token or the workspace cannot
        be determined.
    """
    if _setting(LOG_LEVEL) is None:
        # The client sets its log level from this when it is made
        os.environ[LOG_LEVEL] = QUIET
    try:
        with sdk_errors("connect to Mascope"):
            return MascopeClient(url=server, workspace=configured_workspace(workspace))
    except ConfigurationError as e:
        raise _not_configured(e, server) from e


def _scope(
    dataset: str | None,
    batches: list[str] | None,
    instrument: str | None,
    start: str | None,
    end: str | None,
    polarity: str | None,
    mode: str | None,
    collection: str | None,
    tz: str | None,
) -> Scope:
    return Scope(
        dataset=dataset,
        batches=list(batches) if batches else None,
        instrument=instrument,
        start=start,
        end=end,
        polarity=polarity,
        mode=mode,
        collection=collection,
        tz=tz or INSTRUMENT_TZ,
    )


def _resolved(client: MascopeClient, scope: Scope) -> ResolvedScope:
    resolved = resolve(client, scope)
    if resolved.ambiguous:
        raise Ambiguous(resolved)
    return resolved


def _candidates(candidates: dict[str, Sequence[Any]]) -> dict[str, list[Any]]:
    return {
        name: [candidate.to_dict() for candidate in found]
        for name, found in candidates.items()
    }


# --- the options -------------------------------------------------------------

DatasetOption = Annotated[
    Optional[str],
    typer.Option(
        "--dataset", help="The dataset: its name, part of the name, or its ID."
    ),
]
BatchesOption = Annotated[
    Optional[list[str]],
    typer.Option(
        "--batches",
        "--batch",
        help="A batch, by name, part of one or ID; repeat it for several. "
        "Looked for in --dataset when given.",
    ),
]
InstrumentOption = Annotated[
    Optional[str],
    typer.Option("--instrument", help="Only this instrument's samples and files."),
]
FromOption = Annotated[
    Optional[str],
    typer.Option(
        "--from",
        help="Only what was acquired at this time or later: ISO 8601, a time "
        "without a zone in --tz.",
    ),
]
ToOption = Annotated[
    Optional[str],
    typer.Option("--to", help="Only what was acquired before this time."),
]
PolarityOption = Annotated[
    Optional[str],
    typer.Option("--polarity", help="+ or - (positive, negative): only that one."),
]
ModeOption = Annotated[
    Optional[str],
    typer.Option("--mode", help="Only the samples of this ionization mode."),
]
CollectionOption = Annotated[
    Optional[str],
    typer.Option(
        "--collection",
        help="The target collection whose ions are read, among the batches'.",
    ),
]
TzOption = Annotated[
    Optional[str],
    typer.Option(
        "--tz",
        help="The zone times are shown in, and a time without a zone is in: "
        "an IANA name such as UTC, or 'instrument' for the instrument's "
        "acquisition zone (the default).",
    ),
]
ServerOption = Annotated[
    Optional[str],
    typer.Option(
        "--server",
        help="The server's URL (default: MASCOPE_URL). Stores are kept per "
        "server, so it also selects the store directory.",
    ),
]
WorkspaceOption = Annotated[
    Optional[str],
    typer.Option(
        "--workspace", help="The workspace, by name or ID (default: MASCOPE_WORKSPACE)."
    ),
]
JsonOption = Annotated[bool, typer.Option("--json", help="Print one JSON object.")]
LimitOption = Annotated[
    int,
    typer.Option(
        "--limit", min=0, help="How many rows of each list to print; 0 for all."
    ),
]


app = typer.Typer(
    name="mascope-viz",
    help="Visual digests of Mascope data: the scope, its campaign store and "
    "its views. Only summaries and paths are printed, never a frame.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
store_app = typer.Typer(
    help="A scope's campaign store: a local parquet cache of its data.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
)
app.add_typer(store_app, name="store")


# --- scopes ------------------------------------------------------------------


def _scope_report(
    client: MascopeClient, resolved: ResolvedScope, limit: int
) -> tuple[dict[str, Any], list[str]]:
    if resolved.ambiguous:
        payload = {
            "ambiguous": True,
            "candidates": _candidates(resolved.candidates),
            "key": None,
        }
        lines = ["The scope is ambiguous: name one of these by its ID."]
        for name, found in resolved.candidates.items():
            lines.append(f"{name} matches {len(found)}:")
            rows = [
                [
                    candidate.id,
                    quoted(candidate.name),
                    f"in {candidate.parent}" if candidate.parent else "",
                ]
                for candidate in found
            ]
            lines += _table(["ID", "NAME", ""], rows)
        return payload, lines

    zone = resolved.display_tz
    batches, samples, files = resolved.batches, resolved.samples, resolved.files
    unfiled = int((~files["in_batch"].astype(bool)).sum())
    instruments = sorted(
        {str(name) for name in files["instrument"].dropna()}
        | {str(name) for name in samples["instrument"].dropna()}
    )
    store = CampaignStore(store_path(client, resolved))
    first = samples["datetime_utc"].min() if not samples.empty else None
    last = samples["datetime_utc"].max() if not samples.empty else None
    first_file = files["datetime_utc"].min() if not files.empty else None
    last_file = files["datetime_utc"].max() if not files.empty else None
    batch_rows = [
        {
            "sample_batch_id": row.sample_batch_id,
            "sample_batch_name": row.sample_batch_name,
            "dataset_id": row.dataset_id,
            "dataset_name": row.dataset_name,
            "polarity": row.polarity,
            "n_samples": int(row.n_samples),
            "first_datetime_utc": row.first_datetime_utc,
            "last_datetime_utc": row.last_datetime_utc,
            "sample_batch_utc_modified": row.sample_batch_utc_modified,
        }
        for row in batches.itertuples()
    ]
    collection_rows = [
        {
            "target_collection_id": row.target_collection_id,
            "target_collection_name": row.target_collection_name,
            "target_collection_type": row.target_collection_type,
            "n_batches": len(row.sample_batch_ids),
        }
        for row in resolved.collections.itertuples()
    ]
    payload = {
        "ambiguous": False,
        "candidates": {},
        "key": resolved.key,
        "scope": resolved.scope.content(),
        "server": {
            "url": client.url,
            "workspace_id": client.workspace_id,
            "workspace_name": getattr(client, "workspace_name", None),
        },
        "timezone": resolved.timezone,
        "display_tz": zone,
        "start_utc": resolved.start_utc,
        "end_utc": resolved.end_utc,
        "collection": resolved.collection,
        "instruments": instruments,
        "n_batches": len(batches),
        "n_samples": len(samples),
        "first_sample_utc": first,
        "last_sample_utc": last,
        "n_files": len(files),
        "n_unfiled": unfiled,
        "first_file_utc": first_file,
        "last_file_utc": last_file,
        "store": {"path": str(store.path), "synced": store.exists()},
        "batches": _limited(batch_rows, limit),
        "n_collections": len(collection_rows),
        "collections": _limited(collection_rows, limit),
    }

    lines = [
        f"scope {resolved.key}: {len(batches):,} batch(es), {len(samples):,} "
        f"sample(s); {len(files):,} file(s) acquired, {unfiled:,} in no batch",
        f"  times in {zone}",
        f"  samples {_when(first, zone)} .. {_when(last, zone)}",
        f"  files   {_when(first_file, zone)} .. {_when(last_file, zone)}",
    ]
    if instruments:
        lines.append(
            "  instrument(s) " + ", ".join(quoted(name) for name in instruments)
        )
    if resolved.collection is not None:
        lines.append(f"  collection {resolved.collection}")
    synced = "synced" if store.exists() else "not synced"
    lines.append(f"  store {store.path} ({synced})")
    if batch_rows:
        lines.append(f"batches ({len(batch_rows):,}):")
        shown = _limited(batch_rows, limit)
        lines += _table(
            ["ID", "NAME", "POLARITY", "SAMPLES", "FIRST", "LAST"],
            [
                [
                    str(row["sample_batch_id"]),
                    quoted(row["sample_batch_name"]),
                    str(_first_set(row["polarity"], default="-")),
                    _number(row["n_samples"]),
                    _when(row["first_datetime_utc"], zone),
                    _when(row["last_datetime_utc"], zone),
                ]
                for row in shown
            ],
        )
        lines += _more(len(shown), len(batch_rows), "batch(es)")
    if collection_rows:
        lines.append(f"collections on these batches ({len(collection_rows):,}):")
        shown = _limited(collection_rows, limit)
        lines += _table(
            ["ID", "NAME", "TYPE", "BATCHES"],
            [
                [
                    str(row["target_collection_id"]),
                    quoted(row["target_collection_name"]),
                    str(_first_set(row["target_collection_type"], default="-")),
                    _number(row["n_batches"]),
                ]
                for row in shown
            ],
        )
        lines += _more(len(shown), len(collection_rows), "collection(s)")
    return payload, lines


@app.command()
@_command
def scopes(
    dataset: DatasetOption = None,
    batches: BatchesOption = None,
    instrument: InstrumentOption = None,
    start: FromOption = None,
    end: ToOption = None,
    polarity: PolarityOption = None,
    mode: ModeOption = None,
    collection: CollectionOption = None,
    tz: TzOption = None,
    limit: LimitOption = LIMIT,
    server: ServerOption = None,
    workspace: WorkspaceOption = None,
    as_json: JsonOption = False,
) -> None:
    """What a scope covers: its batches, its files and their span.

    A name that matches several objects lists them as candidates: give the
    one meant by its ID. Nothing is read beyond the server's listings.
    """
    scope = _scope(
        dataset, batches, instrument, start, end, polarity, mode, collection, tz
    )
    client = connect(server, workspace)
    payload, lines = _scope_report(client, resolve(client, scope), limit)
    _print(payload, lines, as_json)


# --- store -------------------------------------------------------------------


def _incomplete(status: StoreStatus) -> list[str]:
    """Why *status* is not complete, one reason each."""
    reasons = []
    if (
        status.synced_utc is None
        or status.sync_started_utc is None
        or status.synced_utc < status.sync_started_utc
    ):
        reasons.append("the last sync was stopped before its end")
    if status.failed:
        reasons.append(f"{len(status.failed):,} batch(es) not brought up to date")
    if status.pending_rollups:
        reasons.append(f"the rollups of {len(status.pending_rollups):,} day(s) pending")
    return reasons


@store_app.command("sync")
@_command
def store_sync(
    dataset: DatasetOption = None,
    batches: BatchesOption = None,
    instrument: InstrumentOption = None,
    start: FromOption = None,
    end: ToOption = None,
    polarity: PolarityOption = None,
    mode: ModeOption = None,
    collection: CollectionOption = None,
    tz: TzOption = None,
    pause: Annotated[
        float,
        typer.Option(
            "--pause",
            min=0.0,
            help="Seconds to wait between two batches' reads, so a long first "
            "sync does not read the server flat out.",
        ),
    ] = 0.5,
    server: ServerOption = None,
    workspace: WorkspaceOption = None,
    as_json: JsonOption = False,
) -> None:
    """Bring the scope's store up to date with the server.

    The first sync reads every batch; a later one reads again only the
    batches that changed, and those holding a sample from the last day.
    A batch whose read fails is skipped and recorded, and the next sync
    tries it again: the exit status is then 1.
    """
    scope = _scope(
        dataset, batches, instrument, start, end, polarity, mode, collection, tz
    )
    client = connect(server, workspace)
    report = sync(client, scope, pause=pause)
    if report.store is None:
        raise Ambiguous(report.resolved)
    status = report.store.status()
    payload = {
        **report.to_dict(),
        "complete": status.complete,
        "n_fetched": len(report.fetched),
        "n_unchanged": len(report.unchanged),
        "n_failed": len(report.failed),
        "n_removed": len(report.removed),
    }
    reasons: dict[str, int] = {}
    for why in report.fetched.values():
        reasons[why] = reasons.get(why, 0) + 1
    why = ", ".join(f"{n:,} {reason}" for reason, n in sorted(reasons.items()))
    lines = [
        f"synced scope {report.resolved.key} in {report.seconds:.1f} s: "
        f"{len(report.fetched):,} batch(es) read{f' ({why})' if why else ''}, "
        f"{len(report.unchanged):,} unchanged, {len(report.removed):,} removed",
        f"  store {report.store.path}",
    ]
    if report.failed:
        names = dict(
            zip(
                report.resolved.batches["sample_batch_id"],
                report.resolved.batches["sample_batch_name"],
            )
        )
        lines.append(
            f"  {len(report.failed):,} batch(es) failed; the store keeps what it "
            "held of them, and the next sync tries them again:"
        )
        lines += [
            f"    {batch_id} {quoted(names.get(batch_id, ''))}: {quoted(message)}"
            for batch_id, message in report.failed.items()
        ]
    _print(payload, lines, as_json)
    if report.failed:
        raise typer.Exit(1)


def _status_lines(status: StoreStatus, key: str, limit: int) -> list[str]:
    lines = [f"store {key} at {status.path}"]
    if not status.exists:
        lines.append(
            "  not synced: `mascope-viz store sync` with these options fills it"
        )
        return lines
    reasons = _incomplete(status)
    state = "complete" if status.complete else "NOT complete: " + "; ".join(reasons)
    age = None if status.age is None else status.age.total_seconds()
    lines.append(
        f"  synced {_when(status.synced_utc)} ({_age(age)} ago); {state}"
        if status.synced_utc is not None
        else f"  never synced to its end; {state}"
    )
    batches = status.batches
    n_samples = int(pd.to_numeric(batches["n_samples"]).fillna(0).sum())
    states = batches["state"].value_counts()
    counted = ", ".join(f"{n:,} {state}" for state, n in sorted(states.items()))
    lines.append(
        f"  {len(batches):,} batch(es) ({counted}), {n_samples:,} sample(s); "
        f"{status.n_files:,} file(s), {status.n_unfiled:,} in no batch; "
        f"{_size(status.size_bytes)} on disk"
    )
    lines.append(
        "  rows: " + ", ".join(f"{table} {n:,}" for table, n in status.rows.items())
    )
    if not status.runs.empty:
        mixed = (
            "mixed: a formula's series joins readings of different runs"
            if status.mixed_runs
            else "one reading per polarity"
            if len(status.runs) > 1
            else "one reading"
        )
        lines.append(f"  formula readings ({len(status.runs):,}, {mixed}):")
        lines += _table(
            ["READING", "BATCHES", "FIRST (UTC)", "LAST (UTC)"],
            [
                [
                    quoted(row.reading),
                    _number(row.n_batches),
                    _when(row.first_datetime_utc),
                    _when(row.last_datetime_utc),
                ]
                for row in status.runs.itertuples()
            ],
        )
    for change in status.run_changes:
        lines.append(
            f"  reading changes at {_when(change.at)} (batch {change.sample_batch_id},"
            f" polarity {change.polarity}): {quoted(change.before)} -> "
            f"{quoted(change.after)}"
        )
    if not batches.empty:
        shown = _limited(list(batches.itertuples()), limit)
        lines.append(f"batches ({len(batches):,}), times in UTC:")
        lines += _table(
            ["ID", "NAME", "STATE", "SAMPLES", "FIRST", "LAST", "SYNCED"],
            [
                [
                    str(row.sample_batch_id),
                    quoted(row.sample_batch_name),
                    str(row.state) + (" (run in flight)" if row.run_in_flight else ""),
                    _number(row.n_samples),
                    _when(row.first_datetime_utc),
                    _when(row.last_datetime_utc),
                    _when(row.synced_utc),
                ]
                for row in shown
            ],
        )
        lines += _more(len(shown), len(batches), "batch(es)")
    for batch_id, error in status.failed.items():
        lines.append(f"  {batch_id}: {quoted(error)}")
    lines.append(
        "  read from the disk alone: what the server holds now, the next sync finds out"
    )
    return lines


@store_app.command("status")
@_command
def store_status(
    dataset: DatasetOption = None,
    batches: BatchesOption = None,
    instrument: InstrumentOption = None,
    start: FromOption = None,
    end: ToOption = None,
    polarity: PolarityOption = None,
    mode: ModeOption = None,
    collection: CollectionOption = None,
    tz: TzOption = None,
    limit: LimitOption = LIMIT,
    server: ServerOption = None,
    workspace: WorkspaceOption = None,
    as_json: JsonOption = False,
) -> None:
    """What the scope's store holds and how old it is.

    It also says which engine runs read the formulas, and whether they mix.
    The scope is resolved on the server to find its store; what the store
    holds is read from the disk.
    """
    scope = _scope(
        dataset, batches, instrument, start, end, polarity, mode, collection, tz
    )
    client = connect(server, workspace)
    resolved = _resolved(client, scope)
    status = CampaignStore(store_path(client, resolved)).status()
    payload = status.to_dict()
    payload.update(
        key=resolved.key,
        incomplete=_incomplete(status) if status.exists else [],
        n_batches=len(payload["batches"]),
        batches=_limited(payload["batches"], limit),
    )
    _print(payload, _status_lines(status, resolved.key, limit), as_json)


def _on_disk(path: Path) -> tuple[int, int]:
    """How many files are under *path*, and their bytes."""
    sizes = [found.stat().st_size for found in path.rglob("*") if found.is_file()]
    return len(sizes), sum(sizes)


@store_app.command("rm")
@_command
def store_rm(
    dataset: DatasetOption = None,
    batches: BatchesOption = None,
    instrument: InstrumentOption = None,
    start: FromOption = None,
    end: ToOption = None,
    polarity: PolarityOption = None,
    mode: ModeOption = None,
    collection: CollectionOption = None,
    tz: TzOption = None,
    server: ServerOption = None,
    workspace: WorkspaceOption = None,
    as_json: JsonOption = False,
) -> None:
    """Delete the scope's store. It is a cache: the next sync rebuilds it.

    A delete that leaves files behind, such as one another program holds
    open, fails: the exit status is then 1.
    """
    scope = _scope(
        dataset, batches, instrument, start, end, polarity, mode, collection, tz
    )
    client = connect(server, workspace)
    resolved = _resolved(client, scope)
    store = CampaignStore(store_path(client, resolved))
    held = store.path.exists()
    _, size = _on_disk(store.path)
    store.remove()
    # The delete gives up silently on what it cannot remove
    if store.path.exists():
        raise NotRemoved(store.path, *_on_disk(store.path))
    payload = {
        "key": resolved.key,
        "path": str(store.path),
        "removed": held,
        "size_bytes": size,
    }
    line = (
        f"removed store {resolved.key} at {store.path} ({_size(size)})"
        if held
        else f"no store of scope {resolved.key} at {store.path}: nothing to remove"
    )
    _print(payload, [line], as_json)


# --- view --------------------------------------------------------------------


def _check_view(name: str, given: dict[str, bool], keys: list[str]) -> None:
    """Refuse a view the command line cannot compute as written."""
    if name not in VIEWS:
        raise typer.BadParameter(
            f"{name!r} is no view: the views are {', '.join(VIEWS)}",
            param_hint="'VIEW'",
        )
    takes = _TAKES[name]
    stray = [option for option, set_ in given.items() if set_ and option not in takes]
    if stray:
        raise InvalidArgument(
            f"View {name} takes no {', '.join(_SPELLED[o] for o in stray)}: it "
            f"takes {', '.join(_SPELLED[o] for o in takes)}."
        )
    if name in _NEED_KEYS and not keys:
        raise InvalidArgument(
            f"View {name} needs --keys: series keys as the store spells them "
            "(ion:<target_ion_id>, formula:<formula>|<mechanism>) or tic. "
            "`mascope-viz view top` lists the store's brightest."
        )


#: What :func:`_species` gives of a key.
_NAMES = ("name", "formula", "ion_formula")


def _species(store: CampaignStore, keys: Sequence[str]) -> dict[str, dict[str, Any]]:
    """Each key's ``name``, ``formula`` and ``ion_formula``, as the store's
    species have them: two ions of one compound share its name."""
    wanted = [key for key in keys if key != views.TIC]
    found = {views.TIC: {"name": "TIC", "formula": None, "ion_formula": None}}
    if wanted:
        species = store.table("species", keys=wanted)
        for row in species[["series_key", *_NAMES]].to_dict("records"):
            found[str(row.pop("series_key"))] = row
    return found


def _per_key(
    frame: pd.DataFrame,
    key: str,
    value: str,
    at: str,
    group: str | None = None,
    share: bool = False,
) -> list[dict[str, Any]]:
    """Per key of *frame*: its rows, how many have a *value*, their median
    and maximum, and where (*at*, and *group* when given) the maximum is;
    with *share*, the mean of its ``share`` column, biggest first.

    A key of None (a formula with no class) is a key too: None.
    """
    entries = []
    for name, rows in frame.groupby(
        frame[key].astype(object), sort=False, dropna=False
    ):
        values = rows[value].astype("float64")
        finite = values[np.isfinite(values)]
        entry: dict[str, Any] = {
            "key": None if pd.isna(name) else name,
            "rows": len(rows),
            "n": len(finite),
            "median": float(finite.median()) if len(finite) else None,
            "max": float(finite.max()) if len(finite) else None,
            "max_at": rows.at[finite.idxmax(), at] if len(finite) else None,
        }
        if group is not None:
            entry["max_group"] = (
                rows.at[finite.idxmax(), group] if len(finite) else None
            )
        if share:
            entry["share"] = float(rows["share"].mean())
        entries.append(entry)
    if share:
        entries.sort(key=lambda entry: -entry["share"])
    return entries


def _span(frame: pd.DataFrame, column: str) -> dict[str, Any]:
    times = frame[column] if column in frame else pd.Series(dtype=object)
    if times.empty:
        return {"first": None, "last": None}
    return {"first": times.min(), "last": times.max()}


def _summary(
    name: str, result: Any, store: CampaignStore, limit: int
) -> dict[str, Any]:
    """What ``view`` prints of a view: never the frame itself."""
    if name == "coverage":
        frame = result.bins
        gaps = result.gaps.sort_values(
            ["duration", "start"], ascending=[False, True], kind="stable"
        )
        # A file of no sample in the store has no mode, and may have no
        # polarity: None, which is no polarity's name. A mode's name is one
        # per mode, so it splits no group
        groups = (
            frame.groupby(["polarity", "mode", "mode_name"], sort=True, dropna=False)[
                ["n_files", "n_unfiled", "n_samples"]
            ]
            .sum()
            .reset_index()
            .astype({"polarity": object, "mode": object, "mode_name": object})
        )
        groups = groups.where(groups.notna(), None)
        extra = {
            "n_files": result.n_files,
            "n_unfiled": result.n_unfiled,
            "n_samples": result.n_samples,
            "groups": groups.to_dict("records"),
            "n_gaps": len(gaps),
            "gaps_seconds": float(gaps["duration"].dt.total_seconds().sum()),
            "gaps": [
                {
                    "start": row.start,
                    "end": row.end,
                    "duration": row.duration,
                    "n_files": row.n_files,
                    "n_unfiled": row.n_unfiled,
                }
                for row in _limited(list(gaps.itertuples()), limit)
            ],
        }
        return {"frame": frame, "span": _span(frame, "t"), "entries": [], **extra}

    frame = result
    if name in ("series", "diurnal", "periods") or (
        name == "composition" and frame.attrs.get("by") is None
    ):
        value, at = {
            "series": ("value", "t"),
            "diurnal": ("value", "hour"),
            "periods": ("median", "period"),
            "composition": ("median", "period"),
        }[name]
        group = "group" if name == "diurnal" and "group" in frame else None
        entries = _per_key(frame, "key", value, at, group, share=name == "composition")
        names = _species(store, [entry["key"] for entry in entries])
        for entry in entries:
            entry.update(names[entry["key"]])
    elif name == "composition":
        entries = _per_key(frame, frame.attrs["by"], "mean", "period", share=True)
    elif name == "spectrum":
        other = "diff" in frame
        order = (
            frame["diff"].abs().sort_values(ascending=False, kind="stable").index
            if other
            else frame["value"].sort_values(ascending=False, kind="stable").index
        )
        columns = ["key", "name", "formula", "ion_formula", "mz", "value", "n"]
        if other:
            columns += ["other_value", "other_n", "diff", "ratio"]
        entries = frame.loc[order, columns].to_dict("records")
    else:
        columns = ["rank", "key", "name", "formula", "value", "median", "first"]
        columns += ["last", "ratio", "new", "n", "n_samples", "presence"]
        entries = frame[columns].to_dict("records")
        # Named as series names them: the view's own names have no TIC
        names = _species(store, [entry["key"] for entry in entries])
        for entry in entries:
            entry.update(names[entry["key"]])

    at = {"series": "t", "periods": "period", "composition": "period"}.get(name)
    return {
        "frame": frame,
        "span": _span(frame, at) if at else {"first": None, "last": None},
        "entries": entries,
    }


def _run_change_lines(changes: list[dict[str, Any]]) -> list[str]:
    """One line per run change of a view's ``run_changes``, in their order.

    The store gives one entry per polarity followed, so a polarity-switching
    (``+-``) batch's change is two entries; entries of one moment, batch,
    before and after are one line, which names their polarities, ``+``
    before ``-``. Entries that differ in their before or after stay apart.
    """
    merged: dict[tuple[Any, ...], list[Any]] = {}
    for change in changes:
        moment = (
            change["at"],
            change["sample_batch_id"],
            change["before"],
            change["after"],
        )
        merged.setdefault(moment, []).append(change.get("polarity"))
    lines = []
    for (at, batch, before, after), polarities in merged.items():
        named = [
            str(polarity or "(none)")
            for polarity in sorted(
                polarities, key=lambda p: ({"+": 0, "-": 1}.get(p, 2), str(p))
            )
        ]
        which = (
            f"polarity {named[0]}"
            if len(named) == 1
            else f"polarities {', '.join(named[:-1])} and {named[-1]}"
        )
        lines.append(
            f"    {_when(at)} (batch {batch}, {which}): "
            f"{quoted(before)} -> {quoted(after)}"
        )
    return lines


def _view_lines(name: str, payload: dict[str, Any], status: StoreStatus) -> list[str]:
    attrs = payload["attrs"]
    zone = attrs.get("tz")
    lines = [
        f"view {name} of store {payload['key']}: {payload['rows']:,} row(s)"
        + (f", {payload['n_keys']:,} key(s)" if payload["n_keys"] else ""),
    ]
    how = []
    if name != "spectrum":
        auto = " (auto)" if attrs.get("auto") else ""
        how.append(f"cadence {attrs.get('cadence')}{auto}")
    if name == "series":
        band = attrs.get("band")
        how.append(
            f"{attrs.get('stat')} per bin"
            + (f", p{band[0]:g}-p{band[1]:g} band" if band else "")
        )
    if attrs.get("by") is not None:
        how.append(f"by {attrs['by']}")
    if attrs.get("min_gap") is not None:
        how.append(f"gaps from {_age(pd.Timedelta(attrs['min_gap']).total_seconds())}")
    if "normalise" in _TAKES[name]:
        normalise = attrs.get("normalise")
        named = attrs.get("normalise_name")
        if isinstance(normalise, list):
            # A sum of keys
            normalise = " + ".join(quoted(key) for key in normalise)
        elif normalise not in ("none", views.TIC):
            normalise = quoted(normalise)
        how.append("normalise " + normalise + (f" ({quoted(named)})" if named else ""))
    how.append(f"times in {zone}")
    lines.append("  " + ", ".join(how))
    span = payload["span"]
    if span["first"] is not None:
        lines.append(f"  span {_when(span['first'])} .. {_when(span['last'])}")
    if attrs.get("start") or attrs.get("end"):
        lines.append(
            f"  window {_when(attrs.get('start'), zone)} .. "
            f"{_when(attrs.get('end'), zone)}"
        )
    if name == "top":
        lines.append(
            f"  ranked by {attrs.get('by')}, first {attrs.get('period')} "
            f"{_when(attrs.get('first_period'))}, last "
            f"{_when(attrs.get('last_period'))}"
        )
        floor = attrs.get("min_present")
        if floor is not None:
            lines.append(
                f"  present in at least {float(floor) * 100:g}% of "
                f"{_PRESENT_IN.get(attrs.get('by'), 'the samples compared')}"
            )
    if name == "spectrum":
        for window in ("period", "other"):
            bounds = attrs.get(window)
            # A spectrum of every sample has a period of no bounds
            if bounds and any(bound is not None for bound in bounds):
                lines.append(
                    f"  {window} {_when(bounds[0], zone)} .. {_when(bounds[1], zone)}"
                )

    entries = payload["entries"]
    if name == "coverage":
        lines.append(
            f"  {payload['n_files']:,} file(s), {payload['n_unfiled']:,} in no "
            f"batch; {payload['n_samples']:,} sample(s)"
        )
        # A name is not unique: two modes of one name are told apart by ID
        modes_named: dict[str | None, set[str | None]] = {}
        for group in payload["groups"]:
            modes_named.setdefault(group["mode_name"], set()).add(group["mode"])

        def mode_label(group: dict[str, Any]) -> str:
            if group["mode"] is None:
                return "(none)"
            if group["mode_name"] is None:
                # The ID of a mode the server did not name
                return quoted(group["mode"])
            if len(modes_named[group["mode_name"]]) > 1:
                return f"{quoted(group['mode_name'])} ({quoted(group['mode'])})"
            return quoted(group["mode_name"])

        lines += _table(
            ["POLARITY", "MODE", "FILES", "UNFILED", "SAMPLES"],
            [
                [
                    str(group["polarity"] or "(none)"),
                    mode_label(group),
                    _number(group["n_files"]),
                    _number(group["n_unfiled"]),
                    _number(group["n_samples"]),
                ]
                for group in payload["groups"]
            ],
        )
        lines.append(
            f"gaps ({payload['n_gaps']:,}, {_age(payload['gaps_seconds'])} in all), "
            "longest first:"
        )
        if payload["gaps"]:
            lines += _table(
                ["START", "END", "DURATION", "FILES", "UNFILED"],
                [
                    [
                        _when(gap["start"]),
                        _when(gap["end"]),
                        _age(gap["duration"].total_seconds()),
                        _number(gap["n_files"]),
                        _number(gap["n_unfiled"]),
                    ]
                    for gap in payload["gaps"]
                ],
            )
        lines += _more(len(payload["gaps"]), payload["n_gaps"], "gap(s)")
    elif name == "spectrum":
        other = "diff" in (entries[0] if entries else {})
        header = ["KEY", "NAME", "MZ", "VALUE", "N"]
        if other:
            header += ["OTHER", "DIFF", "RATIO"]
        lines += _table(
            header,
            [
                [
                    quoted(entry["key"]),
                    quoted(_first_set(entry["name"], entry["formula"])),
                    f"{entry['mz']:.4f}",
                    _number(entry["value"]),
                    _number(entry["n"]),
                ]
                + (
                    [
                        _number(entry["other_value"]),
                        _number(entry["diff"]),
                        _number(entry["ratio"]),
                    ]
                    if other
                    else []
                )
                for entry in entries
            ],
        )
    elif name == "top":
        lines += _table(
            ["RANK", "KEY", "NAME", "VALUE", "MEDIAN", "FIRST", "LAST", "NEW"]
            + ["PRESENT"],
            [
                [
                    _number(entry["rank"]),
                    quoted(entry["key"]),
                    quoted(_first_set(entry["name"], entry["formula"])),
                    _number(entry["value"]),
                    _number(entry["median"]),
                    _number(entry["first"]),
                    _number(entry["last"]),
                    _number(entry["new"]),
                    f"{_share(entry['presence'])} "
                    f"({_number(entry['n'])}/{_number(entry['n_samples'])})",
                ]
                for entry in entries
            ],
        )
    elif entries:
        share = "share" in entries[0]
        grouped = "max_group" in entries[0]
        # The groups of a composition by class or carbon number have no name
        named = "name" in entries[0]
        header = ["KEY"] + (["NAME"] if named else []) + ["N", "MEDIAN", "MAX"]
        header.append("HOUR" if name == "diurnal" else "AT")
        if grouped:
            header.append("GROUP")
        if share:
            header.append("SHARE")
        lines += _table(
            header,
            [
                ["(none)" if entry["key"] is None else quoted(entry["key"])]
                + (
                    [quoted(_first_set(entry["name"], entry["formula"]))]
                    if named
                    else []
                )
                + [
                    _number(entry["n"]),
                    _number(entry["median"]),
                    _number(entry["max"]),
                    _number(entry["max_at"])
                    if name == "diurnal"
                    else _when(entry["max_at"]),
                ]
                + ([str(entry["max_group"])] if grouped else [])
                + ([_number(entry["share"])] if share else [])
                for entry in entries
            ],
        )
    lines += _more(len(entries), payload["n_keys"], "key(s)")

    if attrs.get("mixed_runs"):
        changes = _run_change_lines(attrs.get("run_changes") or [])
        lines.append(
            f"  mixed runs: the formulas are read by more than one engine run "
            f"({len(changes):,} change(s) in the window):"
        )
        lines += changes
    if not status.complete:
        reasons = "; ".join(_incomplete(status))
        lines.append(f"  warning: the store is not complete ({reasons})")
    for path in payload["csv"]:
        lines.append(f"  csv {path}")
    return lines


@app.command()
@_command
def view(
    name: Annotated[
        str,
        typer.Argument(
            metavar="VIEW",
            help="series, diurnal, periods, coverage, composition, spectrum or top.",
            show_default=False,
        ),
    ],
    dataset: DatasetOption = None,
    batches: BatchesOption = None,
    instrument: InstrumentOption = None,
    start: FromOption = None,
    end: ToOption = None,
    polarity: PolarityOption = None,
    mode: ModeOption = None,
    collection: CollectionOption = None,
    tz: TzOption = None,
    keys: Annotated[
        Optional[list[str]],
        typer.Option(
            "--keys",
            "--key",
            "-k",
            help="A series key, as the store spells it (ion:<target_ion_id>, "
            "formula:<formula>|<mechanism>) or tic; repeat it for several. "
            "series, diurnal and periods need one; the others take every key "
            "of the store without.",
        ),
    ] = None,
    cadence: Annotated[
        Optional[str],
        typer.Option(
            "--cadence",
            help="series: auto (the default), raw, or a pandas offset (10min, "
            "1h, 1D, W, MS); coverage: an offset, 1h by default.",
        ),
    ] = None,
    normalise: Annotated[
        Optional[list[str]],
        typer.Option(
            "--normalise",
            help="none (the default), tic, or a series key such as "
            "a reagent ion's: each value is divided by it, sample by sample. "
            "Repeat it with series keys to divide by their sum, as by the "
            "ions a reagent is spread over (the bare ion and its water "
            "cluster): a sample's sum is that of the keys with a value in it.",
        ),
    ] = None,
    stat: Annotated[
        Optional[str],
        typer.Option(
            "--stat",
            help="series: a bin's value, median (the default), mean, min or max.",
        ),
    ] = None,
    by: Annotated[
        Optional[str],
        typer.Option(
            "--by",
            help="diurnal: month, season or weekday; composition: class or n_c; "
            "top: median (the default), ratio or new.",
        ),
    ] = None,
    period: Annotated[
        Optional[str],
        typer.Option(
            "--period",
            help="periods: day (the default), week or month; composition: all "
            "(the default), day, week or month; top: day, week (the default) "
            "or month.",
        ),
    ] = None,
    count: Annotated[
        Optional[int],
        typer.Option("-n", "--count", min=1, help="top: how many keys (10)."),
    ] = None,
    min_present: Annotated[
        Optional[float],
        typer.Option(
            "--min-present",
            min=0,
            max=1,
            help="top: rank only the keys present in at least this share of "
            "the samples compared, from 0 to 1 (the view's default, 0.5): "
            "over the window by median, in each of the first and last "
            "periods by ratio, in the last period by new.",
        ),
    ] = None,
    min_gap: Annotated[
        Optional[str],
        typer.Option(
            "--min-gap",
            help="coverage: the shortest stretch without a sample that is a gap (1h).",
        ),
    ] = None,
    window_from: Annotated[
        Optional[str],
        typer.Option(
            "--window-from",
            help="Only the samples from this time on; spectrum: the period's start.",
        ),
    ] = None,
    window_to: Annotated[
        Optional[str],
        typer.Option(
            "--window-to",
            help="Only the samples before this time; spectrum: the period's end.",
        ),
    ] = None,
    other_from: Annotated[
        Optional[str],
        typer.Option(
            "--other-from",
            help="spectrum: the start of another period to compare with.",
        ),
    ] = None,
    other_to: Annotated[
        Optional[str],
        typer.Option("--other-to", help="spectrum: that period's end."),
    ] = None,
    csv: Annotated[
        Optional[Path],
        typer.Option(
            "--csv",
            help="Write the view's frame to this file (coverage: also its gaps, "
            "beside it as <name>.gaps.csv).",
        ),
    ] = None,
    limit: LimitOption = LIMIT,
    server: ServerOption = None,
    workspace: WorkspaceOption = None,
    as_json: JsonOption = False,
) -> None:
    """Compute a view of the scope's store and print its summary.

    The summary is the view's rows and span, and per key how many values,
    their median and their maximum with its time. The frame itself is never
    printed: --csv writes it.

    \b
    series       each key over time, binned at a cadence
    diurnal      the hour-of-day cycle
    periods      the distribution per day, week or month
    coverage     files and samples per hour, the gaps, the files in no batch
    composition  the assigned formulas per period, or their class budget
    spectrum     a period's average spectrum, and against another period
    top          the brightest keys, the biggest changers, the new ones

    Run `mascope-viz store sync` with the same scope options first.
    """
    keys = list(keys or [])
    given = {
        "keys": bool(keys),
        "cadence": cadence is not None,
        "normalise": bool(normalise),
        "stat": stat is not None,
        "by": by is not None,
        "period": period is not None,
        "count": count is not None,
        "min_present": min_present is not None,
        "min_gap": min_gap is not None,
        "window": window_from is not None or window_to is not None,
        "other": other_from is not None or other_to is not None,
    }
    _check_view(name, given, keys)
    scope = _scope(
        dataset, batches, instrument, start, end, polarity, mode, collection, tz
    )
    client = connect(server, workspace)
    resolved = _resolved(client, scope)
    store = CampaignStore(store_path(client, resolved))
    if not store.exists():
        raise NotSynced(store.path)

    # Given once it is none, tic or a key; repeated, a sum of keys
    if not normalise:
        normalise = "none"
    elif len(normalise) == 1:
        normalise = normalise[0]
    shared = {"normalise": normalise, "tz": tz}
    window = {"start": window_from, "end": window_to}
    try:
        if name == "series":
            result = views.series(
                store,
                keys,
                cadence=cadence or "auto",
                stat=stat or "median",
                **shared,
                **window,
            )
        elif name == "diurnal":
            result = views.diurnal(store, keys, by=by, **shared, **window)
        elif name == "periods":
            result = views.periods(store, keys, period or "day", **shared, **window)
        elif name == "coverage":
            result = views.coverage(
                store,
                cadence=cadence or "1h",
                min_gap=min_gap or "1h",
                tz=tz,
                **window,
            )
        elif name == "composition":
            result = views.composition(
                store, period or "all", keys=keys or None, by=by, **shared, **window
            )
        elif name == "spectrum":
            result = views.spectrum(
                store,
                (window_from, window_to) if given["window"] else None,
                (other_from, other_to) if given["other"] else None,
                keys=keys or None,
                **shared,
            )
        else:
            result = views.top(
                store,
                count or 10,
                by or "median",
                keys=keys or None,
                period=period or "week",
                # Not given, the view's own default applies
                **({} if min_present is None else {"min_present": min_present}),
                **shared,
                **window,
            )
    except ValueError as e:
        raise InvalidArgument(str(e)) from e

    summary = _summary(name, result, store, limit)
    frame = summary.pop("frame")
    entries = summary.pop("entries")
    written = []
    if csv is not None:
        csv.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(csv, index=False)
        written.append(csv)
        if name == "coverage":
            gaps = csv.with_name(f"{csv.stem}.gaps{csv.suffix or '.csv'}")
            result.gaps.to_csv(gaps, index=False)
            written.append(gaps)
    status = store.status()
    payload = {
        "view": name,
        "key": resolved.key,
        "store": {
            "path": str(store.path),
            "synced_utc": status.synced_utc,
            "complete": status.complete,
        },
        "rows": len(frame),
        "columns": [str(column) for column in frame.columns],
        "attrs": {k: v for k, v in frame.attrs.items() if k != "keys"},
        "n_keys": len(entries),
        "entries": _limited(entries, limit),
        **summary,
        "csv": [str(path) for path in written],
    }
    _print(payload, _view_lines(name, payload, status), as_json)


# --- charts ------------------------------------------------------------------

#: What ``chart`` writes, by ``--format``.
CHART_FORMATS = ("png", "svg", "html", "json")

#: How a window or a pair is written on the command line: ``FROM..TO``.
WINDOW = ".."

#: How a span's label follows its window: ``START..END=LABEL``.
LABEL = "="


@dataclass(frozen=True)
class Encoding:
    """How the command line takes a chart parameter of one type.

    :ivar value: The value's form, as the help and ``describe`` show it.
    :ivar repeat: Whether the option is repeated, a value each time, for
        a list: the one way a list is written.
    :ivar help: What the value is, in a line.
    """

    value: str
    repeat: bool
    help: str


#: Each parameter type of the chart kinds (:class:`~mascope_viz.charts.Param`)
#: as the command line takes it. A list is the option repeated, a value
#: each time; a window or a pair is ``FROM..TO``. A type missing here is
#: one the command line cannot pass, and ``chart`` refuses the kind's
#: parameter rather than guess.
ENCODINGS = {
    "text": Encoding("TEXT", False, "a word"),
    "int": Encoding("INTEGER", False, "a whole number"),
    "number": Encoding("NUMBER", False, "a number"),
    "bool": Encoding("true|false", False, "true or false"),
    "duration": Encoding("DURATION", False, "a pandas offset: 10min, 1h, 1D"),
    "cadence": Encoding("CADENCE", False, "auto, or a pandas offset: 10min, 1h"),
    "time": Encoding(
        "TIME", False, "ISO 8601; a time without a zone is in the scope's --tz"
    ),
    "species": Encoding(
        "SPECIES",
        True,
        "a series key, a species' name, its neutral or ion formula, or top:N; "
        "repeat the option for several",
    ),
    "keys": Encoding(
        "KEY",
        True,
        "a series key (ion:<target_ion_id>, formula:<formula>|<mechanism>); "
        "repeat the option for several",
    ),
    "texts": Encoding("TEXT", True, "a word; repeat the option for several"),
    "normalise": Encoding(
        "NORMALISER",
        True,
        "none, tic or a series key; repeat the option with series keys to "
        "divide by their sum",
    ),
    "hours": Encoding(
        f"FROM{WINDOW}TO", False, f"two clock hours, from and to: 10{WINDOW}16"
    ),
    "week": Encoding(
        "TIME",
        False,
        "a time in the week, which runs Monday to Monday; ISO 8601, in the "
        "scope's --tz without a zone",
    ),
    "spans": Encoding(
        f"START{WINDOW}END[{LABEL}LABEL]",
        True,
        f"two times and a label: 2026-06-01T08:00{WINDOW}2026-06-01T12:00"
        f"{LABEL}fire; repeat the option for several",
    ),
}

#: The types whose one value is passed as it is, and several as a list:
#: their parameters take either.
_ONE_OR_LIST = ("species", "normalise")

#: The options of ``chart`` itself, besides the scope's; a chart parameter
#: never takes one of these names. ``tz`` is a chart parameter and the
#: scope's option both: the scope's ``--tz`` passes it.
CHART_OPTIONS = ("out", "format", "sync", "json", "server", "workspace")


class UnknownChart(VizError):
    """A chart id the registry does not hold."""

    code = "unknown_chart"

    def __init__(self, chart: str):
        self.chart = chart
        self.charts = list(registry.ids())
        super().__init__(
            f"No chart kind {chart!r}: the kinds are {', '.join(self.charts)}. "
            "`mascope-viz list` says what each answers."
        )

    def details(self) -> dict[str, Any]:
        return {"chart": self.chart, "charts": self.charts}


class InvalidParameter(VizError, ValueError):
    """A chart parameter the command line cannot take as written: an option
    the chart does not take, a value of the wrong type or none of its
    choices, a value given twice."""

    code = "invalid_parameter"

    def __init__(
        self,
        message: str,
        parameter: str | None,
        chart: str | None = None,
        choices: Sequence[Any] = (),
    ):
        self.parameter = parameter
        self.chart = chart
        self.choices = list(choices)
        super().__init__(message)

    def details(self) -> dict[str, Any]:
        named = {"parameter": self.parameter, "chart": self.chart}
        if self.parameter is not None:
            named["option"] = _spelled(self.parameter)
        return named | {"choices": self.choices}


class EmptyStore(VizError):
    """A store that holds no sample and no file: nothing to draw."""

    code = "empty_store"

    def __init__(self, path: Path):
        self.path = path
        super().__init__(
            f"The store at {path} holds no sample and no file: the scope "
            "covers nothing the server has. `mascope-viz scopes` with the same "
            "options says what it covers; widen it, then sync again."
        )

    def details(self) -> dict[str, Any]:
        return {"path": str(self.path)}


def _spelled(name: str) -> str:
    """A chart parameter's option: ``day_hours`` is ``--day-hours``."""
    return "--" + name.replace("_", "-")


def _number_text(value: Any) -> str:
    """A number as an option's value: a whole one without its ``.0``."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def tokens(param: Param, value: Any) -> list[str]:
    """The arguments that pass *value* to *param* on the command line: none
    for None. ``chart`` parses them back to *value* (:func:`parse`)."""
    if value is None:
        return []
    option = _spelled(param.name)
    encoding = ENCODINGS[param.type]
    if param.type == "hours":
        start, end = value
        return [option, f"{_number_text(start)}{WINDOW}{_number_text(end)}"]
    if param.type == "spans":
        texts = []
        for span in value:
            text = f"{span['start']}{WINDOW}{span['end']}"
            if span.get("label"):
                text += f"{LABEL}{span['label']}"
            texts += [option, text]
        return texts
    if encoding.repeat:
        values = [value] if isinstance(value, str) else list(value)
        return [token for item in values for token in (option, str(item))]
    if param.type == "bool":
        return [option, "true" if value else "false"]
    return [option, str(value)]


def _window(text: str, what: str, param: Param, chart: str) -> tuple[str, str]:
    start, sep, end = text.partition(WINDOW)
    if not sep or not start.strip() or not end.strip():
        raise InvalidParameter(
            f"{_spelled(param.name)} {text!r} is no {what}: write it "
            f"{ENCODINGS[param.type].value}",
            param.name,
            chart,
        )
    return start.strip(), end.strip()


def _hour(text: str, param: Param, chart: str) -> int | float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise InvalidParameter(
            f"{_spelled(param.name)}: {text!r} is no hour", param.name, chart
        )
    return int(value) if value.is_integer() else value


def parse(kind: ChartKind, param: Param, given: Sequence[str]) -> Any:
    """The value of *param* that the option's values *given* write, as the
    chart's ``build`` takes it.

    :raises InvalidParameter: A value the parameter cannot take, or several
        to a parameter that takes one.
    """
    encoding = ENCODINGS.get(param.type)
    option = _spelled(param.name)
    if encoding is None:
        raise InvalidParameter(
            f"Chart {kind.id}'s {param.name} is of type {param.type!r}, which "
            "the command line cannot pass",
            param.name,
            kind.id,
        )
    if not encoding.repeat and len(given) > 1:
        raise InvalidParameter(
            f"{option} is given {len(given)} times: it takes one value",
            param.name,
            kind.id,
        )

    def choice(value: Any) -> Any:
        if param.choices and value not in param.choices:
            raise InvalidParameter(
                f"{option} {value!r} is none of "
                f"{', '.join(str(c) for c in param.choices)}",
                param.name,
                kind.id,
                param.choices,
            )
        return value

    if param.type in _ONE_OR_LIST:
        values = [choice(text) for text in given]
        return values[0] if len(values) == 1 else values
    if param.type == "spans":
        spans = []
        for text in given:
            window, _, label = text.partition(LABEL)
            start, end = _window(window, "span", param, kind.id)
            spans.append({"start": start, "end": end, "label": label})
        return spans
    if encoding.repeat:
        return [choice(text) for text in given]
    text = given[0]
    if param.type == "hours":
        start, end = _window(text, "pair of hours", param, kind.id)
        return [_hour(start, param, kind.id), _hour(end, param, kind.id)]
    if param.type == "int":
        try:
            whole = int(text)
        except ValueError:
            raise InvalidParameter(
                f"{option} {text!r} is no whole number", param.name, kind.id
            ) from None
        return choice(whole)
    if param.type == "number":
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            raise InvalidParameter(
                f"{option} {text!r} is no number", param.name, kind.id
            )
        return choice(value)
    if param.type == "bool":
        if text.lower() not in ("true", "false"):
            raise InvalidParameter(
                f"{option} {text!r} is neither true nor false", param.name, kind.id
            )
        return choice(text.lower() == "true")
    return choice(text)


def _chart_params(
    kind: "ChartKind | recipes.Recipe", args: Sequence[str], noun: str = "chart"
) -> dict[str, Any]:
    """The chart parameters the arguments *args* give, by name, parsed:
    ``--name VALUE`` or ``--name=VALUE``, a list's option repeated. A
    recipe's parameters (*noun* ``recipe``) are taken the same way."""
    params = {param.name: param for param in kind.params}
    help_ = f"describe {kind.id}" if noun == "chart" else "digest --help"
    given: dict[str, list[str]] = {}
    left = list(args)
    while left:
        arg = left.pop(0)
        option, sep, value = arg.partition("=")
        name = option[2:].replace("-", "_") if option.startswith("--") else None
        if name is None:
            raise InvalidParameter(
                f"{arg!r} is no option: {noun} {kind.id} takes its id first, "
                "then options, each --name VALUE",
                None,
                kind.id,
            )
        param = params.get(name)
        # tz is the scope's --tz, which the command takes itself
        if param is None or name == "tz":
            takes = [_spelled(p.name) for p in kind.params if p.name != "tz"]
            raise InvalidParameter(
                f"{noun.capitalize()} {kind.id} takes no {option}: it takes "
                f"{', '.join(takes) or 'no parameter'} (and the scope's --tz). "
                f"`mascope-viz {help_}` says what each is.",
                name,
                kind.id,
            )
        if not sep:
            if not left:
                raise InvalidParameter(
                    f"{option} needs a value",
                    name,
                    kind.id,
                )
            value = left.pop(0)
        given.setdefault(name, []).append(value)
    return {name: parse(kind, params[name], values) for name, values in given.items()}


def _culprit(kind: ChartKind, message: str, given: dict[str, Any]) -> str | None:
    """The parameter a chart's refusal is about, when it names none: the
    one its message starts with, else one whose value it quotes."""
    names = [param.name for param in kind.params]
    first = re.match(r"[A-Za-z_]\w*", message)
    if first and first.group(0) in names:
        return first.group(0)
    for name, value in given.items():
        values = [value] if isinstance(value, str) else value
        if isinstance(values, list) and any(
            isinstance(item, str) and repr(item) in message for item in values
        ):
            return name
    return None


def describe_kind(kind: ChartKind) -> dict[str, Any]:
    """*kind* as ``describe --json`` prints it: the registry's description,
    each parameter with how the command line takes it (``option``,
    ``value``, ``repeat``) and the arguments that pass its default
    (``default_args``), and the encodings of a list and a window."""
    described = kind.to_dict()
    _encoded(described["params"], kind.params)
    described["usage"] = (
        f"mascope-viz chart {kind.id} <scope options> --out PATH "
        f"[--format {'|'.join(CHART_FORMATS)}] [--sync] [parameters]"
    )
    described["encodings"] = dict(PARAM_FORMS)
    return described


#: How a list, a window and the zone are written, as ``describe --json``
#: and ``recipes RECIPE --json`` give them.
PARAM_FORMS = {
    "list": "the option repeated, a value each time",
    "window": f"FROM{WINDOW}TO; a span's label after it as {LABEL}LABEL",
    "tz": "the scope's --tz, which is also the zone the chart is drawn in",
}


def _encoded(entries: list[dict[str, Any]], params: Sequence[Param]) -> None:
    """Add to each parameter's entry (``Param.to_dict()``) how the command
    line takes it, from :data:`ENCODINGS`: ``option``, ``value``,
    ``repeat``, ``accepts`` and ``default_args``, the arguments that pass
    its default. A chart's and a recipe's parameters alike."""
    for entry, param in zip(entries, params, strict=True):
        encoding = ENCODINGS.get(param.type)
        entry.update(
            option="--tz" if param.name == "tz" else _spelled(param.name),
            value=encoding.value if encoding else None,
            repeat=encoding.repeat if encoding else None,
            accepts=encoding.help if encoding else None,
            default_args=tokens(param, param.default) if encoding else None,
        )


@app.command("list")
@_command
def list_charts(as_json: JsonOption = False) -> None:
    """Every chart kind: its id, its tier and the question it answers.

    `mascope-viz describe ID` gives a kind's parameters.
    """
    kinds = registry.all()
    charts = [
        {"id": kind.id, "tier": kind.tier, "question": kind.question} for kind in kinds
    ]
    lines = [f"{len(charts)} chart kind(s); `mascope-viz describe ID` gives one's:"]
    lines += _table(
        ["ID", "TIER", "QUESTION"],
        [[chart["id"], str(chart["tier"]), chart["question"]] for chart in charts],
    )
    _print({"n_charts": len(charts), "charts": charts}, lines, as_json)


def _kind(chart: str) -> ChartKind:
    try:
        return registry.get(chart)
    except KeyError:
        raise UnknownChart(chart) from None


@app.command()
@_command
def describe(
    chart: Annotated[
        str,
        typer.Argument(metavar="CHART", help="A chart kind's id.", show_default=False),
    ],
    as_json: JsonOption = False,
) -> None:
    """A chart kind's parameters, the series it draws and its summary.

    Each parameter's option, its type, default and allowed values; with
    --json, also the arguments that pass its default, so that the output
    builds a valid `mascope-viz chart` call.
    """
    kind = _kind(chart)
    described = describe_kind(kind)
    lines = [
        f"{kind.id} (tier {kind.tier}): {kind.question}",
        f"  draws {kind.series}",
        "parameters: a list is the option repeated, a value each time; a "
        f"window is FROM{WINDOW}TO",
    ]
    lines += _table(
        ["OPTION", "VALUE", "DEFAULT", "WHAT"],
        [
            [
                entry["option"] + ("..." if entry["repeat"] else ""),
                "|".join(str(c) for c in entry["choices"])
                or str(entry["value"] or entry["type"]),
                " ".join(entry["default_args"][1::2]) if entry["default_args"] else "-",
                entry["help"],
            ]
            for entry in described["params"]
        ],
    )
    lines.append("summary: " + ", ".join(kind.summary))
    lines.append("usage: " + described["usage"])
    _print(described, lines, as_json)


def _formats(out: Path, asked: Sequence[str] | None) -> tuple[Path, list[str]]:
    """The path *out* names without its format, and the formats to write:
    those *asked*, else the one its extension names, else PNG."""
    suffix = out.suffix.lower().lstrip(".")
    named = suffix if suffix in CHART_FORMATS else None
    base = out.with_suffix("") if named else out
    formats = list(dict.fromkeys(f.lower() for f in asked or ()))
    for format_ in formats:
        if format_ not in CHART_FORMATS:
            raise InvalidParameter(
                f"--format {format_!r} is none of {', '.join(CHART_FORMATS)}",
                "format",
                choices=CHART_FORMATS,
            )
    if named and formats and named not in formats:
        raise InvalidParameter(
            f"--out names a .{named} file, and --format asks for "
            f"{', '.join(formats)}: give --out without the extension, or the "
            "extension among the formats",
            "format",
            choices=CHART_FORMATS,
        )
    return base, formats or [named or "png"]


def _beside(base: Path, extension: str) -> Path:
    """*base* with *extension* added, never one of its dots replaced."""
    return base.with_name(f"{base.name}.{extension}")


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
)
def chart(
    ctx: typer.Context,
    chart_id: Annotated[
        str,
        typer.Argument(
            metavar="CHART",
            help="The chart kind's id, before every option: `mascope-viz list`.",
            show_default=False,
        ),
    ],
    dataset: DatasetOption = None,
    batches: BatchesOption = None,
    instrument: InstrumentOption = None,
    start: FromOption = None,
    end: ToOption = None,
    polarity: PolarityOption = None,
    mode: ModeOption = None,
    collection: CollectionOption = None,
    tz: TzOption = None,
    out: Annotated[
        Optional[Path],
        typer.Option(
            "--out",
            help="Where the chart goes: PATH.<format> for each format, and "
            "PATH.csv with its frame. An extension among the formats is the "
            "format when --format is not given.",
        ),
    ] = None,
    formats: Annotated[
        Optional[list[str]],
        typer.Option(
            "--format",
            help="png, svg, html or json (the Figure document); repeat it for "
            "several. Default: --out's extension, else png.",
        ),
    ] = None,
    sync_first: Annotated[
        bool,
        typer.Option("--sync", help="Bring the scope's store up to date first."),
    ] = False,
    server: ServerOption = None,
    workspace: WorkspaceOption = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Accepted: chart prints JSON in any case."),
    ] = False,
) -> None:
    """Draw one chart kind over the scope's store, write it, and print its
    summary, its notes and the paths written, as one JSON object.

    The chart's own parameters follow as options, each --name VALUE:
    `mascope-viz describe CHART` lists them. A list is the option repeated;
    a window is FROM..TO. A parameter that is wrong, a scope never synced
    (without --sync) and an empty store are refused: the exit status is 1
    and the JSON names the parameter. The frame is written to PATH.csv,
    never printed.
    """
    try:
        kind = _kind(chart_id)
        payload = _chart(
            kind,
            list(ctx.args),
            lambda: _scope(
                dataset, batches, instrument, start, end, polarity, mode, collection, tz
            ),
            tz,
            out,
            formats,
            sync_first,
            server,
            workspace,
        )
    except VizError as e:
        failure = e.to_dict()
        if failure.get("chart") is None:
            failure["chart"] = chart_id
        named = failure.get("parameter")
        if named and "option" not in failure:
            failure["option"] = "--tz" if named == "tz" else _spelled(named)
        typer.echo(json.dumps(_plain(failure), indent=1, allow_nan=False))
        raise typer.Exit(1) from None
    _print(payload, [], True)


def _chart(
    kind: ChartKind,
    args: list[str],
    scope_of: Callable[[], Scope],
    tz: str | None,
    out: Path | None,
    formats: Sequence[str] | None,
    sync_first: bool,
    server: str | None,
    workspace: str | None,
) -> dict[str, Any]:
    from . import render

    given = _chart_params(kind, args)
    if tz is not None and any(param.name == "tz" for param in kind.params):
        given["tz"] = tz
    if out is None:
        raise InvalidParameter(
            "--out is needed: the path the chart is written to", "out", kind.id
        )
    base, written_as = _formats(out, formats)

    resolved, store, status, report = _drawn_store(
        scope_of(), sync_first, server, workspace
    )
    try:
        fig = kind.build(store, **given)
    except InvalidChart as e:
        if e.parameter is None:
            e.parameter = _culprit(kind, e.message, given)
        raise
    except VizError:
        raise
    except ValueError as e:
        raise InvalidChart(str(e), parameter=_culprit(kind, str(e), given)) from e

    base.parent.mkdir(parents=True, exist_ok=True)
    paths = [render.save(fig, _beside(base, format_)) for format_ in written_as]
    csv = _beside(base, "csv")
    fig.data.to_csv(csv, index=False)
    paths.append(csv)

    payload: dict[str, Any] = {
        "chart": kind.id,
        "key": resolved.key,
        "params": given,
        "summary": fig.summary,
        "notes": list(fig.notes),
        "paths": [str(path) for path in paths],
        "store": _store_payload(store, status),
    }
    if report is not None:
        payload["sync"] = _sync_payload(report)
    return payload


def _drawn_store(
    scope: Scope, sync_first: bool, server: str | None, workspace: str | None
) -> tuple[ResolvedScope, CampaignStore, StoreStatus, Any]:
    """The store a chart or a digest is drawn over: synced first with
    *sync_first*, else as it is. It returns the resolved scope, the store,
    its status and the sync's report (None without *sync_first*).

    :raises Ambiguous: A name of the scope matches several objects.
    :raises NotSynced: Without *sync_first*, a store never synced.
    :raises EmptyStore: A store that holds no sample and no file.
    """
    client = connect(server, workspace)
    report = None
    if sync_first:
        report = sync(client, scope)
        if report.store is None:
            raise Ambiguous(report.resolved)
        resolved, store = report.resolved, report.store
    else:
        resolved = _resolved(client, scope)
        store = CampaignStore(store_path(client, resolved))
        if not store.exists():
            raise NotSynced(store.path)
    status = store.status()
    if not status.rows.get("samples") and not status.n_files:
        raise EmptyStore(store.path)
    return resolved, store, status, report


def _store_payload(store: CampaignStore, status: StoreStatus) -> dict[str, Any]:
    return {
        "path": str(store.path),
        "synced_utc": status.synced_utc,
        "complete": status.complete,
        "incomplete": _incomplete(status) if not status.complete else [],
    }


def _sync_payload(report: Any) -> dict[str, Any]:
    return {
        "n_fetched": len(report.fetched),
        "n_unchanged": len(report.unchanged),
        "n_failed": len(report.failed),
        "n_removed": len(report.removed),
        "failed": report.failed,
    }


# --- digest ------------------------------------------------------------------


class UnknownRecipe(VizError):
    """A recipe name there is no recipe of."""

    code = "unknown_recipe"

    def __init__(self, recipe: str):
        self.recipe = recipe
        self.recipes = sorted(recipes.RECIPES)
        super().__init__(
            f"No recipe {recipe!r}: the recipes are {', '.join(self.recipes)}. "
            "`mascope-viz recipes` says what each draws and takes."
        )

    def details(self) -> dict[str, Any]:
        return {"recipe": self.recipe, "recipes": self.recipes}


#: The options of ``digest`` itself, besides the scope's; a recipe
#: parameter never takes one of these names, nor a scope option's.
DIGEST_OPTIONS = (
    "out",
    "dpi",
    "plotlyjs",
    "static",
    "sync",
    "findings",
    "author",
    "json",
    "server",
    "workspace",
)

#: The word ``digest`` takes in a recipe's place to attach findings to a
#: bundle made before: ``digest findings BUNDLE PATH --author NAME``. No
#: recipe takes it as its id.
ATTACH = "findings"


#: The options of ``digest`` a recipe's usage line names, besides the
#: scope's and the recipe's own.
DIGEST_USAGE = (
    "--out DIR [--dpi N] [--plotlyjs inline|cdn] [--static] [--sync] "
    "[--findings PATH --author NAME] [parameters]"
)


def _recipe(name: str) -> recipes.Recipe:
    try:
        return recipes.get(name)
    except recipes.UnknownRecipe:
        raise UnknownRecipe(name) from None


def describe_recipe(recipe: recipes.Recipe) -> dict[str, Any]:
    """*recipe* as ``recipes RECIPE --json`` prints it: ``Recipe.to_dict()``,
    each parameter with how the command line takes it, as
    :func:`describe_kind` gives a chart's, the shape of the ``digest``
    call (``usage``) and the encodings of a list and a window."""
    described = recipe.to_dict()
    _encoded(described["params"], recipe.params)
    described["usage"] = (
        f"mascope-viz digest {recipe.id} <scope options> {DIGEST_USAGE}"
    )
    described["encodings"] = dict(PARAM_FORMS)
    return described


def _param_lines(described: dict[str, Any]) -> list[str]:
    """A described recipe's parameters as ``digest --help`` and ``recipes
    RECIPE`` show them, a line each: option, value, default, help."""
    lines = []
    for entry in described["params"]:
        default = " ".join(entry["default_args"][1::2]) or "-"
        value = "|".join(str(c) for c in entry["choices"]) or entry["value"]
        lines.append(
            f"  {entry['option']} {value}"
            f"{'...' if entry['repeat'] else ''} ({default}): {entry['help']}."
        )
    return lines


@app.command("recipes")
@_command
def list_recipes(
    recipe_id: Annotated[
        Optional[str],
        typer.Argument(
            metavar="RECIPE",
            help="A recipe's id: its parameters and sections. None: every recipe.",
            show_default=False,
        ),
    ] = None,
    as_json: JsonOption = False,
) -> None:
    """The digest recipes: each one's id, title, what it is for and its
    sections; with a recipe's id, that recipe's parameters.

    With --json and an id, each parameter also has the arguments that pass
    its default, so that the output builds a valid `mascope-viz digest`
    call.
    """
    if recipe_id is None:
        listed = [
            {
                "id": recipe.id,
                "title": recipe.title,
                "about": recipe.about,
                "sections": [entry["id"] for entry in recipe.to_dict()["sections"]],
            }
            for recipe in recipes.all()
        ]
        lines = [
            f"{len(listed)} recipe(s); `mascope-viz recipes ID` gives one's parameters:"
        ]
        lines += _table(
            ["ID", "TITLE", "ABOUT", "SECTIONS"],
            [
                [
                    entry["id"],
                    entry["title"],
                    entry["about"],
                    ", ".join(entry["sections"]),
                ]
                for entry in listed
            ],
        )
        _print({"n_recipes": len(listed), "recipes": listed}, lines, as_json)
        return
    described = describe_recipe(_recipe(recipe_id))
    lines = [
        f"{described['id']}: {described['title']}",
        f"  {described['about']}.",
        "sections: " + ", ".join(entry["id"] for entry in described["sections"]),
        "parameters: a list is the option repeated, a value each time; a "
        f"window is FROM{WINDOW}TO",
    ]
    lines += _param_lines(described) or ["  none"]
    lines.append("usage: " + described["usage"])
    _print(described, lines, as_json)


def _recipe_help() -> str:
    """``digest``'s help: what it does, then each recipe, its sections and
    the options its parameters take."""
    lines = [
        "Draw a recipe's digest over the scope's store into a new bundle "
        "directory under --out, and print the bundle's path and its "
        "summary.json, as one JSON object.",
        "",
        "The bundle, <scope>_<recipe>_<YYYY-MM-DDTHHMMSSZ>, holds every chart "
        "as PNG, SVG and HTML under figures/, the frame behind each under "
        "data/, summary.json (each chart's summary), manifest.json "
        "(scope, parameters, store, versions, timings, and each section's "
        "status), report.pdf, the A4 report, the same bytes for the same "
        "digest, and dashboard.html, one page with every chart interactive, "
        "plotly.js inlined so that it opens offline (--plotlyjs cdn for a small "
        "file, --static for the SVGs and no script). A section whose chart "
        "fails is recorded there and is an error page in the report, and the "
        "rest is drawn; a re-run never writes over a bundle.",
        "",
        "--findings PATH --author NAME writes the authored narrative at PATH "
        "into the bundle as findings.md, headed as authored by NAME: the "
        "report's Findings page and the dashboard's lead. `mascope-viz digest "
        "findings BUNDLE PATH --author NAME` attaches it to a bundle made "
        "before, and draws its report and dashboard again. Either prints the "
        "numbers of the findings that summary.json does not hold "
        "(`mascope-viz check-findings`).",
        "",
        "The recipe's parameters follow as options, each --name VALUE; a list "
        "is the option repeated. The recipes (`mascope-viz recipes --json` "
        "gives them as JSON, `mascope-viz recipes RECIPE --json` one's "
        "parameters):",
    ]
    for recipe in recipes.all():
        described = describe_recipe(recipe)
        lines += ["", f"{described['id']}: {described['about']}."]
        charts = [section["id"] for section in described["sections"]]
        lines.append(f"  sections: {', '.join(charts)}.")
        lines += _param_lines(described)
    return "\n\n".join("\n".join(block) for block in _paragraphs(lines))


def _paragraphs(lines: list[str]) -> list[list[str]]:
    """*lines* in blocks at their blank lines: click rewraps a paragraph,
    and keeps a block marked \\b as it is."""
    blocks: list[list[str]] = [[]]
    for line in lines:
        if line:
            blocks[-1].append(line)
        elif blocks[-1]:
            blocks.append([])
    return [
        block
        if not block[0].startswith(tuple("abcdefghijklmnopqrstuvwxyz"))
        else ["\b", *block]
        for block in blocks
        if block
    ]


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    help=_recipe_help(),
)
def digest(
    ctx: typer.Context,
    recipe_id: Annotated[
        str,
        typer.Argument(
            metavar="RECIPE",
            help="The recipe, before every option: "
            + ", ".join(sorted(recipes.RECIPES))
            + f"; or {ATTACH} BUNDLE PATH, to attach findings to a bundle.",
            show_default=False,
        ),
    ],
    dataset: DatasetOption = None,
    batches: BatchesOption = None,
    instrument: InstrumentOption = None,
    start: FromOption = None,
    end: ToOption = None,
    polarity: PolarityOption = None,
    mode: ModeOption = None,
    collection: CollectionOption = None,
    tz: TzOption = None,
    out: Annotated[
        Optional[Path],
        typer.Option(
            "--out",
            help="The directory the bundle is made in; made when it is not there.",
        ),
    ] = None,
    dpi: Annotated[
        Optional[int],
        typer.Option(
            "--dpi",
            help="The resolution report.pdf embeds its charts at, "
            f"{pdf.DPI_RANGE[0]} to {pdf.DPI_RANGE[1]}: lower for a smaller file. "
            f"Default {pdf.DPI}.",
        ),
    ] = None,
    plotlyjs: Annotated[
        Optional[str],
        typer.Option(
            "--plotlyjs",
            help="How dashboard.html loads plotly.js: inline (it opens offline) "
            "or cdn (a small file that needs the network). Default inline.",
        ),
    ] = None,
    static: Annotated[
        bool,
        typer.Option(
            "--static",
            help="dashboard.html embeds every chart's SVG instead, with no "
            "script: for mail, and a machine without a browser engine.",
        ),
    ] = False,
    sync_first: Annotated[
        bool,
        typer.Option("--sync", help="Bring the scope's store up to date first."),
    ] = False,
    findings_path: Annotated[
        Optional[Path],
        typer.Option(
            "--findings",
            help="A Markdown file of authored findings, written into the bundle "
            "as findings.md; needs --author.",
        ),
    ] = None,
    author: Annotated[
        Optional[str],
        typer.Option(
            "--author",
            help="Who wrote the findings, a person's name or an agent's, which "
            "their heading names.",
        ),
    ] = None,
    server: ServerOption = None,
    workspace: WorkspaceOption = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Accepted: digest prints JSON in any case."),
    ] = False,
) -> None:
    try:
        if recipe_id == ATTACH:
            given = {
                "--out": out,
                "--sync": sync_first or None,
                "--findings": findings_path,
                "--dpi": dpi,
                "--plotlyjs": plotlyjs,
                "--static": static or None,
                "--dataset": dataset,
                "--batches": batches,
                "--instrument": instrument,
                "--from": start,
                "--to": end,
                "--polarity": polarity,
                "--mode": mode,
                "--collection": collection,
                "--tz": tz,
                "--server": server,
                "--workspace": workspace,
            }
            stray = [option for option, value in given.items() if value is not None]
            payload = _attach(list(ctx.args), author, stray)
        else:
            payload = _digest(
                recipe_id,
                list(ctx.args),
                lambda: _scope(
                    dataset,
                    batches,
                    instrument,
                    start,
                    end,
                    polarity,
                    mode,
                    collection,
                    tz,
                ),
                out,
                sync_first,
                server,
                workspace,
                pdf.DPI if dpi is None else dpi,
                "inline" if plotlyjs is None else plotlyjs,
                static,
                findings_path,
                author,
            )
    except VizError as e:
        failure = e.to_dict()
        failure.pop("chart", None)
        failure.setdefault("recipe", recipe_id)
        typer.echo(json.dumps(_plain(failure), indent=1, allow_nan=False))
        raise typer.Exit(1) from None
    _print(payload, [], True)


def _digest(
    recipe_id: str,
    args: list[str],
    scope_of: Callable[[], Scope],
    out: Path | None,
    sync_first: bool,
    server: str | None,
    workspace: str | None,
    dpi: int = pdf.DPI,
    plotlyjs: str = "inline",
    static: bool = False,
    findings_path: Path | None = None,
    author: str | None = None,
) -> dict[str, Any]:
    from .digest import build, html

    recipe = _recipe(recipe_id)
    given = _chart_params(recipe, args, noun="recipe")
    if out is None:
        raise InvalidParameter(
            "--out is needed: the directory the bundle is made in", "out"
        )
    text, author = _authored(findings_path, author)
    try:
        pdf.check_dpi(dpi)
    except ValueError as e:
        raise InvalidParameter(f"--dpi: {e}", "dpi") from None
    try:
        html.check_plotlyjs(plotlyjs)
    except ValueError as e:
        raise InvalidParameter(f"--plotlyjs: {e}", "plotlyjs") from None
    scope = scope_of()
    _, store, status, sync_report = _drawn_store(scope, sync_first, server, workspace)
    try:
        made = recipes.digest(
            recipe.id, scope, store, given, findings=text, author=author
        )
    except ValueError as e:
        names = [param.name for param in recipe.params]
        first = re.match(r"[A-Za-z_]\w*", str(e))
        named = first.group(0) if first and first.group(0) in names else None
        raise InvalidParameter(str(e), named) from e
    bundle = build(
        made, store, out, dpi=dpi, dashboard_plotlyjs=plotlyjs, static=static
    )
    payload: dict[str, Any] = {
        "recipe": recipe.id,
        "bundle": str(bundle.path),
        "params": bundle.manifest["params"],
        "summary": bundle.summary,
        "sections": [
            {
                "id": section["id"],
                "chart": section["chart"],
                "status": section["status"],
                "caption": section["caption"],
                "error": section["error"],
            }
            for section in bundle.manifest["sections"]
        ],
        "failed": bundle.failed,
        "unavailable": bundle.unavailable,
        **_outputs(bundle),
        "store": _store_payload(store, status),
    }
    if text is not None:
        payload["findings"] = _findings_payload(bundle)
    if sync_report is not None:
        payload["sync"] = _sync_payload(sync_report)
    return payload


def _outputs(bundle: Any) -> dict[str, Any]:
    """What ``digest`` prints of a bundle's report and dashboard: each one's
    path, how it was drawn and the error that kept it from being written,
    if one did."""
    report = bundle.manifest["report"]
    dashboard = bundle.manifest["dashboard"]
    return {
        "report": {
            "path": str(bundle.path / report["file"]) if report["file"] else None,
            "dpi": report["dpi"],
            "n_pages": report.get("n_pages"),
            "errors": report.get("errors", []),
            "error": report["error"],
        },
        "dashboard": {
            "path": (
                str(bundle.path / dashboard["file"]) if dashboard["file"] else None
            ),
            "plotlyjs": dashboard["plotlyjs"],
            "static": dashboard["static"],
            "pictures": dashboard.get("pictures", []),
            "error": dashboard["error"],
        },
    }


def _authored(path: Path | None, author: str | None) -> tuple[str | None, str | None]:
    """The findings at *path* and the name of who wrote them, as ``digest``
    takes them: both or neither."""
    from .digest import findings

    if path is None:
        if author is not None:
            raise InvalidParameter(
                "--author names who wrote the findings: give --findings PATH too",
                "author",
            )
        return None, None
    if author is None:
        raise InvalidParameter(
            "--author is needed with findings: the name of who wrote them, a "
            "person's or an agent's, which their heading carries",
            "author",
        )
    try:
        author = findings.check_author(author)
    except findings.InvalidFindings as e:
        raise InvalidParameter(f"--author: {e.message}", "author") from None
    try:
        return path.read_text(encoding="utf-8"), author
    except (OSError, UnicodeDecodeError) as e:
        raise InvalidParameter(
            f"--findings: {path} does not read as UTF-8 text: {e}", "findings"
        ) from None


def _findings_payload(bundle: Any) -> dict[str, Any]:
    """What ``digest`` prints of the findings it wrote: their file, who
    wrote them, and the numbers in them ``summary.json`` does not hold."""
    from .digest import findings

    entry = bundle.manifest["findings"]
    return {
        "path": str(bundle.path / entry["file"]),
        "author": entry.get("author"),
        "check": findings.check_bundle(bundle.path).to_dict(),
    }


def _attach(args: list[str], author: str | None, stray: list[str]) -> dict[str, Any]:
    """``digest findings BUNDLE PATH --author NAME``: the findings at PATH
    attached to BUNDLE, its report and dashboard drawn again."""
    from .digest import findings

    if stray:
        raise InvalidParameter(
            f"digest {ATTACH} takes BUNDLE PATH --author NAME, and no "
            f"{', '.join(stray)}: the bundle's scope and outputs are its own",
            None,
        )
    options = [arg for arg in args if arg.startswith("-")]
    if options:
        raise InvalidParameter(
            f"digest {ATTACH} takes BUNDLE PATH --author NAME; "
            f"{options[0]!r} is no option of it",
            None,
        )
    if len(args) != 2:
        raise InvalidParameter(
            f"digest {ATTACH} takes BUNDLE PATH --author NAME: the bundle's "
            f"directory and the findings' Markdown file; {len(args)} given",
            None,
        )
    text, author = _authored(Path(args[1]), author)
    bundle = findings.attach(args[0], text, author)
    return {
        "bundle": str(bundle.path),
        "findings": _findings_payload(bundle),
        **_outputs(bundle),
    }


# --- the narrative contract --------------------------------------------------


@app.command("check-findings")
@_command
def check_findings(
    bundle: Annotated[
        Path,
        typer.Argument(
            metavar="BUNDLE",
            help="The bundle's directory, as `mascope-viz digest` printed it.",
            show_default=False,
        ),
    ],
    findings_path: Annotated[
        Optional[Path],
        typer.Option(
            "--findings",
            help="Check this Markdown file, a draft not attached yet, instead "
            "of the bundle's findings.md.",
        ),
    ] = None,
    as_json: JsonOption = False,
) -> None:
    """List every number of the bundle's findings that its summary.json
    does not hold, within the rounding the number is written to.

    A number as written (4,320, 0.75, 3.2e-5, 75 %, 1.2 million), an ISO
    date and a time of day are checked; the digits of a name or a formula
    (C10H16O3) are not. The exit status is 1 when one is missing, so the
    check can gate a digest's hand-over.
    """
    from .digest import findings

    found = findings.check_bundle(bundle, findings_path)
    source = findings_path if findings_path is not None else bundle / findings.FILE
    payload = {"bundle": str(bundle), "findings": str(source), **found.to_dict()}
    if found.ok:
        lines = [f"All {len(found.numbers)} number(s) of {source} are in summary.json."]
    else:
        lines = [
            f"{len(found.missing)} of {len(found.numbers)} number(s) of {source} "
            "are not in summary.json:"
        ]
        lines += [
            f"  line {n.line}, column {n.column}: {quoted(n.text)} in "
            f"{quoted(n.excerpt)}"
            for n in found.missing
        ]
    _print(payload, lines, as_json)
    if not found.ok:
        raise typer.Exit(1)


#: The skills directory ``install-skill`` writes into when not told:
#: Claude Code's, under the user's home.
SKILLS_DIR = Path("~", ".claude", "skills")

#: The folder ``install-skill`` writes SKILL.md into, under the skills
#: directory, when not told.
SKILL_NAME = "mascope-viz"


class SkillNotWritten(VizError):
    """SKILL.md could not be written where asked."""

    code = "skill_not_written"

    def __init__(self, path: Path, error: OSError):
        self.path = path
        super().__init__(f"Could not write {path}: {error.strerror or error}.")

    def details(self) -> dict[str, Any]:
        return {"path": str(self.path)}


def skill_text() -> str:
    """The SKILL.md the package ships (``mascope_viz/skill/SKILL.md``)."""
    from importlib import resources

    return (
        resources.files("mascope_viz")
        .joinpath("skill", "SKILL.md")
        .read_text(encoding="utf-8")
    )


@app.command("install-skill")
@_command
def install_skill(
    directory: Annotated[
        Optional[Path],
        typer.Option(
            "--dir",
            help=f"The skills directory; {SKILLS_DIR} when not given.",
            show_default=False,
        ),
    ] = None,
    name: Annotated[
        str,
        typer.Option("--name", help="The skill's folder under the skills directory."),
    ] = SKILL_NAME,
    as_json: JsonOption = False,
) -> None:
    """Write the package's SKILL.md, which teaches a coding agent to drive
    mascope-viz and what it may not do, into DIR/NAME/SKILL.md, and print
    where. An earlier copy there is replaced: run it again after an
    upgrade."""
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise InvalidParameter(f"--name {name!r} is no folder name", None)
    skills = (directory if directory is not None else SKILLS_DIR).expanduser()
    target = skills / name / "SKILL.md"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(skill_text(), encoding="utf-8")
    except OSError as e:
        raise SkillNotWritten(target, e) from None
    lines = [
        f"Installed the skill {quoted(name)} at {target}.",
        "Start a new Claude Code session to pick it up; run this again after "
        "upgrading mascope_viz.",
    ]
    _print({"name": name, "path": str(target)}, lines, as_json)
