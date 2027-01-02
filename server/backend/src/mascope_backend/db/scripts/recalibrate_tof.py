"""
Maintenance script to re-calibrate the TOF files already stored on a server:
refit each file of one instrument with the node's own calibration, apply it,
give the files of its modes without calibrants a calibration transferred from
their refit neighbours, and rematch what the applies cleared, paced against
the live ingest, with a ledger that every change can be rolled back from.

The runner of the TOF mass calibration plan (``docs/dev/tof_calibration.md``,
section 6; MAS-192 decided how). A TOF fit is absolute: an apply recomputes
every m/z axis of the file from the stored TOF index. So a re-calibration is
a refit from the stored peaks followed by an apply, with no re-detection.

**Three actions** (``TOF_RECAL_ACTION``):

- ``dry-run`` (the default) refits every file read-only, with the audit's
  handler (``tof_calibration_audit``) and the attempts ingest would make
  (``calibration_attempts``: one, at the mode's own tolerance, on a TOF
  file), and reports what a run would do to each: apply an ``ok`` or a
  ``poor`` fit, keep an ``ok`` record a ``poor`` fit would replace, or fail,
  judging each file's whole stored record as a run does; how many stored
  ``ok`` records today's quality bar flags, and for what;
  how far it would move the m/z axis in each mass band; and where the record
  it would write would keep the file's acquisition axis from (the apply
  stamps it, ``acquisition_axis.resolve``; the runner needs no option for
  it). It writes nothing, the ledger included.
- ``run`` calibrates each file as ingest does (``calibrate_with_retry``: the
  same fit, the same attempts, the same verdict under the server's
  ``calibration_quality_gate``, the same failure marker), with one
  exception: a fit below the quality bar never replaces a record that
  cleared it (``status: ok``). The old record is judged by today's bar
  too, and the fit is held back only for an issue the old record does not
  raise: a record stored ``ok`` under an older bar does not keep a fit that
  is no worse by today's. An ``extrapolated`` fit is held below it only when
  the old record, judged on the same strong peaks, is not extrapolated. A
  record whose quality cannot be judged holds back a fit with any other
  issue (:func:`issues_against_ok`). A file kept so keeps its record, and
  the ledger says why. Before each apply the ledger records what the file
  had. After each batch of files the runner gives the files' acquisition
  batches the collections of the current version of their modes, matches
  the files' acquisition samples, as ingest does, gives each file the
  processing status and detail ingest would end its run with, from its new
  record (:func:`recalibrated_outcome`), and rematches every other
  batch the applies set to ``rematch`` and every acquisition batch whose
  collections changed. A batch the applies left waiting on a recalibration
  goes to ``rematch`` too, and is rematched, when the pass re-fitted every
  file of it in the mode the batch reads it in (:func:`satisfy_pending`);
  the summary counts those and names the batches it leaves at
  ``recalibrate``, and the dry run says the same of the files it would
  refit. It touches no peak-assignment run: it lists those on
  the files it applied.
- ``rollback`` puts back what the ledger recorded before an apply, for a
  file or a batch of the run (``TOF_RECAL_ROLLBACK``): the database record
  and the ``.props`` record as they were, every m/z axis of the file
  bit for bit, and the processing status and detail the run wrote over,
  and gives a batch the run took off ``recalibrate`` its recalibration
  back. Then it rematches, as after an apply.

**Which files.** The instrument's TOF files acquired in the range, newest
first, whose one acquisition sample to calibrate is in a mode with a
calibration collection: the files ingest calibrates. A file already on the
target - its record fitted by this node version from the mode's collection as
it is now (``quality.node_version``, ``quality.collection``), holding the
exponent the instrument's mass curve is fixed at now, or none where it is
not (``quality.model.fixed_p3``, ``set_tof_mass_curve``) - is skipped, so a
run that stopped resumes where it stopped, and setting, changing or clearing
an instrument's exponent makes its files due again. So is a file the ledger
already has an outcome for under the same target: kept, failed, not
refit-ready or rolled back (``TOF_RECAL_RETRY=1`` tries those again). So is a
file the live ingest is processing, in progress and not stalled, when the run
chooses it or when its turn comes: the ingest puts it on the target itself.
Files of a mode without calibrants are the transfer step's.

**The transfer step** (MAS-1007), the second step per instrument the
re-calibration decision asks for. Once the refit has no file of the selection
left to do - none a ``STOP`` or the limit left, none that ended in an error,
none with an apply left open - each file of a mode without calibrants, newest
first, takes calibration transfer (MAS-187) under the same batches, gap,
backlog guard, ``STOP`` and lock. The transfer's own pieces choose and build
it, and ``calibration_mz_apply`` applies it as ``calibration_mz_transfer``
does, with one narrowing: only a neighbour on target lends
(:class:`SourceJudge`), so that a transfer reads the new parameters. A
transferred record is on target when it names the sources the step would take
now and was written after their records (:func:`transfer_on_target`). Its
ledger events are a refit's, with ``step: "transfer"`` and its sources, so a
rollback undoes it as it does a refit; a file the ledger last rolled back is
left until a retry. The dry run plans each transfer read-only and counts what
it would do and why it leaves a file.

**Pacing**, the pattern of the composite cut's re-processing (MAS-90):
batches of ``TOF_RECAL_BATCH`` files, a gap of ``TOF_RECAL_GAP`` seconds
between them, and a backlog guard that holds before each file and each
rematch while the live ingest has more than ``TOF_RECAL_BACKLOG`` files in
progress. A file ``STOP`` in the ledger's directory ends the run at the next
file; the next run rematches what is left first.

**One at a time.** A run and a rollback hold an exclusive lock on the file
``lock`` in the ledger's directory for as long as they go on, and refuse to
start while another holds it: two on one ledger would number their events
and batches over each other, and one could put back an apply the other is in
the middle of. The lock goes with the process, so one that was killed leaves
nothing to clear. ``mascope prod db script run`` starts the script through
``docker exec`` with no terminal, which passes no signal on: Ctrl+C, or the
terminal going away, ends the command but not the script, which goes on in
the backend container. ``STOP`` is what ends a run, and it is removed before
the next one starts: a run started while it is there refits nothing. A
rollback does not heed it between files and is waited out. A dry run takes no
lock.

**An apply cut off** - a restart, the script killed, a fault part-way - leaves an
``apply`` event with no outcome. A run and a rollback first close each one by
what the file's record holds (:func:`close_open_apply`): the apply's fit, and
the apply is finished and ``applied``; what the file had before, and what the
apply may have written of its axes is put back (``restored``); anything else,
and another apply has rewritten the file since (``superseded``). An apply that
fails part-way in a run is closed at once the same way: put back when its
record did not land, finished when it did. A rollback that fails part-way
leaves the record it wrote back; the same rollback run again finishes it.

**The ledger** is ``<filestore>/tof_recalibration/<instrument>/ledger.jsonl``
(``TOF_RECAL_LEDGER`` names another directory), one JSON event per line,
appended and synced as it happens, in the filestore so the site's backup
keeps it. Per file it holds the records before and after, the parameters, the
record version, the residuals and the axis change per band. Where the old
record does not give the file's stored axes back bit for bit, the axes it
cannot give are kept beside it in ``axes/``: the peaks' m/z of a file still on
the converter's axis, a few kB. In memory a run holds of each event only what
says what happened to which file (:data:`HELD`), and reads an event back from
the file whole for the few files a rollback or the closing of an open apply
acts on.

Configuration, all through the environment:

- ``TOF_RECAL_INSTRUMENT``: the instrument, as files name it. Required.
- ``TOF_RECAL_ACTION``: ``dry-run`` (default), ``run`` or ``rollback``.
- ``TOF_RECAL_FROM`` / ``TOF_RECAL_TO``: acquisition dates, inclusive,
  ``YYYY-MM-DD`` (UTC). Default: every file.
- ``TOF_RECAL_MODE``: only the files of the ionization mode of this name; a
  mode without calibrants runs the transfer step alone.
- ``TOF_RECAL_BATCH`` (25), ``TOF_RECAL_GAP`` (60 s), ``TOF_RECAL_BACKLOG``
  (20): the pacing.
- ``TOF_RECAL_LIMIT``: at most this many files this run, refits and
  transfers together; 0 (default) for all.
- ``TOF_RECAL_RETRY=1``: try again the files the ledger has an outcome for.
- ``TOF_RECAL_ROLLBACK``: what to roll back, comma separated: ``batch:<n>``
  (a batch number the ledger and the log give) or ``file:<sample file id>``.
- ``TOF_RECAL_BANDS``: mass band edges in Th; default
  ``40,100,150,200,300,500``.
- ``TOF_RECAL_LEDGER``: the ledger's directory.
- ``TOF_RECAL_JSON=1``: also print the report as one JSON document, every
  file included, as the last line of stdout.

Usage:
    TOF_RECAL_INSTRUMENT=<name> mascope prod db script run recalibrate_tof
    TOF_RECAL_INSTRUMENT=<name> TOF_RECAL_ACTION=run \\
        mascope prod db script run recalibrate_tof
    TOF_RECAL_INSTRUMENT=<name> TOF_RECAL_ACTION=rollback \\
        TOF_RECAL_ROLLBACK=batch:3 mascope prod db script run recalibrate_tof

Date: 2026-11-18
"""

import asyncio
import copy
import json
import os
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time

import numpy as np
from sqlalchemy import func, select

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.calibration_controller import (
    APPLIED_STATUSES,
    calibration_mz_apply,
    previous_fit_moved_the_axis,
    transfer_replaces,
)
from mascope_backend.api.controllers.calibration.lib import (
    acquisition_axis,
)
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_transfer as tof_transfer,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TOF_CALIBRATION_NODE_VERSION,
    TofCalibrationHandler,
    calibration_isotopes_sha256,
    calibration_params_factory,
    calibration_quality_issues,
    extrapolation_issues,
    fit_quality,
    is_span,
    recorded_fixed_p3,
)
from mascope_backend.api.controllers.calibration.lib.recalibration_done import (
    optional_anchor_ids,
)
from mascope_backend.api.controllers.match.match_controller import (
    match_compute_sample,
    match_remove_sample,
    rematch_batch,
)
from mascope_backend.api.controllers.sample.batches.status.service import (
    update_sample_batch_status,
)
from mascope_backend.api.controllers.sample.files.process.service import (
    _calibration_failure_detail,
    _is_verified_record,
    calibrate_with_retry,
    calibration_attempts,
    widen_mz_error_tolerance,
)
from mascope_backend.api.controllers.sample.files.process.status import (
    carried_calibration_note,
    compose_detail,
    record_processing_status,
    restore_processing_status,
)
from mascope_backend.api.controllers.sample.files.sample_files_controller import (
    update_sample_file,
)
from mascope_backend.api.controllers.sample.lib.fetch_affected_sample_data import (
    fetch_affected_sample_data,
)
from mascope_backend.api.controllers.sample.lib.sample_file_fetch import (
    fetch_sample_file,
)
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    CalibrationFitParams,
)
from mascope_backend.api.models.calibration.config import calibration_config
from mascope_backend.api.models.sample.files.config import (
    IN_PROGRESS,
    STALLED_AFTER,
    ProcessingStatus,
)
from mascope_backend.api.models.sample.files.sample_file_pydantic_model import (
    SampleFileUpdate,
)
from mascope_backend.api.new.instrument_configs.lib import read_instrument_functions
from mascope_backend.api.new.instruments.mass_curve import instrument_fixed_p3
from mascope_backend.api.new.ionization.modes.versions import (
    bring_batch_collections_current,
    current_versions,
)
from mascope_backend.db import (
    IonizationMode,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
    async_session,
    configure_database_engine,
)
from mascope_backend.db.id import gen_id
from mascope_backend.db.scripts.audit_tof_calibration import (
    _collection_isotopes,
    _day_env,
    _env,
    _number_env,
)
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import without_audience
from mascope_file.runtime import runtime as file_runtime
from mascope_runtime.atomic import write_json
from mascope_tofwerk.calibration import tof_to_mass


DRY_RUN, RUN, ROLLBACK = "dry-run", "run", "rollback"
ACTIONS = (DRY_RUN, RUN, ROLLBACK)

#: The pacing of the composite cut's re-processing on a site (MAS-90): 25
#: files a batch, a minute between batches, and the live ingest's backlog
#: held under about twenty files.
DEFAULT_BATCH = 25
DEFAULT_GAP_S = 60.0
DEFAULT_BACKLOG = 20
#: How often the backlog guard looks again while it holds.
BACKLOG_POLL_S = 30.0

#: Where the ledger goes in the filestore, under the instrument's name.
LEDGER_ROOT = "tof_recalibration"
LEDGER_FILE = "ledger.jsonl"
#: The directory beside the ledger that keeps the axes an old record cannot
#: give back.
SNAPSHOTS = "axes"
#: The file in the ledger's directory that ends a run.
STOP_FILE = "STOP"
#: The file in the ledger's directory a run or a rollback holds locked.
LOCK_FILE = "lock"

#: What a run holds in memory of each ledger event: what happened to which
#: file, under which target or in which step, in which batch, and what that
#: touched. All the ledger's questions over every file read; the rest - the
#: records before and after, with their calibrant lines and residuals, the
#: restore plan, the axis change per band - is read back from the file for a
#: file acted on. A ledger of 50,000 files held whole is about 2 GB.
HELD = (
    "event",
    "seq",
    "sample_file_id",
    "batch",
    "mode_id",
    "target",
    "step",
    "apply_seq",
    "batches",
)
#: The key of an event held in memory that says where its line starts in the
#: ledger's file, from which :meth:`Ledger.read_back` reads it whole.
LINE_AT = "_line_at"

#: How many of the instrument's files the selection reads at a time.
SELECT_ROWS = 2000

#: The points of a file's axis its change per band is read at: evenly over
#: its samples. Ample for a change that moves smoothly with the index.
BAND_POINTS = 2000

#: The modes whose axis has a closed inverse, which finds the index the
#: converter's axis starts at (:func:`_index_of`).
_INVERTIBLE_MODES = (0, 1, 2)

#: What the report counts a file the live ingest is processing as: left to
#: the ingest, and offered again by a later run if it is not on target then.
BEING_PROCESSED = "being processed by the ingest"

#: Ledger events that settle a file under its target until a retry.
_SETTLED = ("applied", "kept", "failed", "skipped", "rollback")
#: Ledger events that close a file's open apply (:meth:`Ledger.open_apply`):
#: it landed, was undone, was put back, or another apply rewrote the file.
#: Nothing else does: an error, a kept or a failed fit leaves it open.
_CLOSES_APPLY = ("applied", "rollback", "restored", "superseded")


# --- Configuration ---


@dataclass(frozen=True)
class Config:
    action: str
    instrument: str
    first_day: date | None
    last_day: date | None
    mode: str | None
    batch_size: int
    gap_s: float
    backlog: int
    limit: int
    retry: bool
    rollback: tuple[str, ...]
    band_edges: tuple[float, ...]
    ledger_dir: str
    as_json: bool


def _parse_rollback(raw: str | None) -> tuple[str, ...]:
    if raw is None:
        return ()
    items = tuple(item.strip() for item in raw.split(",") if item.strip())
    for item in items:
        kind, _, value = item.partition(":")
        if kind not in ("batch", "file") or not value:
            raise ValueError(
                f"TOF_RECAL_ROLLBACK: '{item}' is not batch:<n> or file:<id>."
            )
        if kind == "batch" and not value.isdigit():
            raise ValueError(f"TOF_RECAL_ROLLBACK: '{item}' names no batch number.")
    return items


def _parse_bands(raw: str | None) -> tuple[float, ...]:
    if raw is None:
        return audit.DEFAULT_BAND_EDGES
    try:
        edges = tuple(float(edge) for edge in raw.split(","))
    except ValueError:
        raise ValueError(f"TOF_RECAL_BANDS={raw!r} is not a list of numbers.")
    if list(edges) != sorted(set(edges)):
        raise ValueError("TOF_RECAL_BANDS must rise.")
    return edges


def read_config() -> Config:
    """The runner's configuration, from the environment.

    :raises ValueError: On anything that cannot be read.
    """
    instrument = _env("TOF_RECAL_INSTRUMENT")
    if instrument is None:
        raise ValueError("Set TOF_RECAL_INSTRUMENT to the instrument to re-calibrate.")
    action = _env("TOF_RECAL_ACTION") or DRY_RUN
    if action not in ACTIONS:
        raise ValueError(
            f"TOF_RECAL_ACTION={action!r} is not one of {', '.join(ACTIONS)}."
        )
    first_day = _day_env("TOF_RECAL_FROM", None)
    last_day = _day_env("TOF_RECAL_TO", None)
    if first_day and last_day and first_day > last_day:
        raise ValueError("TOF_RECAL_FROM is after TOF_RECAL_TO.")
    rollback = _parse_rollback(_env("TOF_RECAL_ROLLBACK"))
    if action == ROLLBACK and not rollback:
        raise ValueError("Set TOF_RECAL_ROLLBACK to batch:<n> or file:<id>.")
    if action != ROLLBACK and rollback:
        raise ValueError("TOF_RECAL_ROLLBACK is read by TOF_RECAL_ACTION=rollback.")
    return Config(
        action=action,
        instrument=instrument,
        first_day=first_day,
        last_day=last_day,
        mode=_env("TOF_RECAL_MODE"),
        batch_size=_number_env("TOF_RECAL_BATCH", DEFAULT_BATCH, int, 1),
        gap_s=_number_env("TOF_RECAL_GAP", DEFAULT_GAP_S, float, 0.0),
        backlog=_number_env("TOF_RECAL_BACKLOG", DEFAULT_BACKLOG, int, 0),
        limit=_number_env("TOF_RECAL_LIMIT", 0, int, 0),
        retry=_env("TOF_RECAL_RETRY") == "1",
        rollback=rollback,
        band_edges=_parse_bands(_env("TOF_RECAL_BANDS")),
        ledger_dir=_env("TOF_RECAL_LEDGER")
        or file_runtime.filestore(LEDGER_ROOT, instrument),
        as_json=_env("TOF_RECAL_JSON") == "1",
    )


# --- The ledger ---


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class LedgerHeld(RuntimeError):
    """Another run or rollback holds the ledger's directory."""


def _try_lock(handle) -> bool:
    """Take an exclusive lock on an open file without waiting for it."""
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _held_message(directory: str, holder: str, refused: str) -> str:
    """The refusal: who holds the ledger, and how to start again after it.

    ``STOP`` ends a run, and must be gone before the next one starts: a run
    started while it is there refits nothing. A rollback does not heed it
    between files, so it is waited out. The lock file names the holder's
    action first; when it cannot be read, both ways are given.

    :param refused: The action refused. Only a run going on after a ``STOP``
        skips the pre-script dump; a rollback keeps its restore point.
    """
    action = holder.split(",", 1)[0].strip() if holder else ""
    again = (
        "start this again with --skip-backup: a run started while STOP is "
        "there refits nothing."
        if refused == RUN
        else "start this again."
    )
    run_way = (
        "To end the run, create the file STOP in that directory. Once it has "
        f"ended, remove STOP, then {again}"
    )
    rollback_way = (
        "A rollback does not heed STOP: it ends by itself once its files are "
        "done. Wait for it to end, then start this again."
    )
    ways = {RUN: [run_way], ROLLBACK: [rollback_way]}.get(
        action, [run_way, rollback_way]
    )
    return " ".join(
        [
            f"Another run or rollback holds the ledger in {directory}"
            + (f" ({holder})" if holder else "")
            + ". One goes on after the terminal that started it was "
            "interrupted or closed.",
            *ways,
        ]
    )


@contextmanager
def hold_ledger(directory: str, action: str) -> Iterator[None]:
    """The ledger's directory to this run or rollback alone, until it ends.

    An exclusive lock on :data:`LOCK_FILE`, which the system lets go of with
    the process: a run that was killed leaves nothing stale. The file says
    who holds it, for the refusal another gets meanwhile.

    :raises LedgerHeld: When another run or rollback holds it.
    """
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, LOCK_FILE)
    with open(path, "a+", encoding="utf-8") as handle:
        if not _try_lock(handle):
            try:
                handle.seek(0)
                holder = handle.read().strip()
            except OSError:
                holder = ""
            raise LedgerHeld(_held_message(directory, holder, action))
        handle.seek(0)
        handle.truncate()
        handle.write(f"{action}, process {os.getpid()}, since {_utc_now()}\n")
        handle.flush()
        # Closing the file at the end lets the lock go
        yield


class Ledger:
    """The run's record, one JSON event per line, appended and synced.

    Every event carries ``event``, ``at`` and its place in the ledger,
    ``seq``. The events about a file carry its ``sample_file_id``.

    In memory each event is held as far as :data:`HELD` goes, with where its
    line starts (:data:`LINE_AT`): what the ledger's questions over every
    file need. A value many events repeat, such as a target, is held once.
    What answers for one file - :meth:`open_apply`, :meth:`last_applied` - is
    read back whole, and :meth:`read_back` reads any other whole.
    """

    def __init__(self, directory: str, writable: bool):
        self.directory = directory
        self.path = os.path.join(directory, LEDGER_FILE)
        self.writable = writable
        self.events: list[dict] = []
        self._of_file: dict[str, list[dict]] = defaultdict(list)
        self._shared: dict[str, object] = {}
        if os.path.exists(self.path):
            with open(self.path, "rb") as ledger:
                end = 0
                for number, line in enumerate(ledger, 1):
                    start, end = end, end + len(line)
                    if not line.strip():
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        event = None
                    if not isinstance(event, dict):
                        # A line cut short by a run that died while writing
                        # it: only ever the last one, which the next write ends
                        runtime.logger.warning(
                            f"Ledger line {number} is not whole; it is passed over."
                        )
                        continue
                    self._hold(event, start)
        if writable:
            os.makedirs(os.path.join(directory, SNAPSHOTS), exist_ok=True)
            if os.path.exists(self.path) and os.path.getsize(self.path):
                with open(self.path, "rb") as ledger:
                    ledger.seek(-1, os.SEEK_END)
                    whole = ledger.read(1) == b"\n"
                if not whole:
                    with open(self.path, "a", encoding="utf-8") as ledger:
                        ledger.write("\n")

    def _share(self, value):
        """One object for every event that holds the same value."""
        if isinstance(value, str):
            return sys.intern(value)
        if isinstance(value, (dict, list)):
            key = json.dumps(value, sort_keys=True, default=_json_default)
            return self._shared.setdefault(key, copy.deepcopy(value))
        return value

    def _hold(self, event: dict, line_at: int) -> None:
        held = {key: self._share(event[key]) for key in HELD if key in event}
        held[LINE_AT] = line_at
        self.events.append(held)
        if held.get("sample_file_id"):
            self._of_file[held["sample_file_id"]].append(held)

    def write(self, event: dict) -> dict:
        """Append an event and sync it to disk before going on.

        :return: The event whole, as written.
        """
        if not self.writable:
            raise RuntimeError("A dry run writes no ledger.")
        event = {"event": event.pop("event"), "at": _utc_now(), **event}
        event["seq"] = (self.events[-1].get("seq", 0) if self.events else 0) + 1
        line = (json.dumps(event, default=_json_default) + "\n").encode("utf-8")
        with open(self.path, "ab") as ledger:
            line_at = ledger.seek(0, os.SEEK_END)
            ledger.write(line)
            ledger.flush()
            os.fsync(ledger.fileno())
        self._hold(event, line_at)
        return event

    def read_back(self, events: Iterable[dict]) -> Iterator[dict]:
        """Each of the events whole, read from its line in the file."""
        events = list(events)
        if not events:
            return
        with open(self.path, "rb") as ledger:
            for event in events:
                ledger.seek(event[LINE_AT])
                yield json.loads(ledger.readline())

    def whole(self, event: dict | None) -> dict | None:
        """One event whole (:meth:`read_back`)."""
        if event is None:
            return None
        return next(self.read_back([event]))

    def next_batch(self) -> int:
        return 1 + max((e.get("batch") or 0 for e in self.events), default=0)

    def of_file(self, sample_file_id: str) -> list[dict]:
        return list(self._of_file.get(sample_file_id, ()))

    def settled(self, target_of: Callable[[str], dict | None]) -> set[str]:
        """The files with an outcome under the target they would be run to.

        A file with an open apply is never settled, whatever came after it.
        The transfer step's outcomes settle nothing here: they carry no
        target, and a mode without calibrants has none either, so they would
        match. A file the step transferred is refit once its mode gets a
        calibration collection.

        :param target_of: The target a file's mode has now, by its mode id.
        """
        last: dict[str, dict] = {}
        for event in self.events:
            if (
                event.get("event") in _SETTLED
                and event.get("sample_file_id")
                and event.get("step") != TRANSFER_STEP
            ):
                last[event["sample_file_id"]] = event
        still_open = self.open_applies()
        return {
            file_id
            for file_id, event in last.items()
            if file_id not in still_open
            and (
                event["event"] == "rollback"
                or event.get("target") == target_of(event.get("mode_id"))
            )
        }

    def rolled_back(self) -> set[str]:
        """The files whose last outcome is a rollback, with no apply open
        since: those the transfer step leaves until a retry, as a run leaves
        a rolled-back refit (:meth:`settled`)."""
        last: dict[str, str] = {}
        for event in self.events:
            if event.get("event") in _SETTLED and event.get("sample_file_id"):
                last[event["sample_file_id"]] = event["event"]
        still_open = self.open_applies()
        return {
            file_id
            for file_id, kind in last.items()
            if kind == "rollback" and file_id not in still_open
        }

    def open_applies(self) -> dict[str, dict]:
        """Each file's apply event that nothing closed since (``applied``, a
        rollback, a put-back, or another apply over it): one a run that was
        cut off, or an apply that failed part-way, left. Such an apply may have
        written the file's axes, its ``.props``, its record, or all of them.

        As held in memory: :meth:`read_back` reads them whole."""
        still_open: dict[str, dict] = {}
        for event in self.events:
            kind, sample_file_id = event.get("event"), event.get("sample_file_id")
            if kind == "apply":
                still_open[sample_file_id] = event
            elif kind in _CLOSES_APPLY:
                still_open.pop(sample_file_id, None)
        return still_open

    def open_apply(self, sample_file_id: str) -> dict | None:
        """The file's open apply, if it has one (:meth:`open_applies`),
        whole."""
        open_event = None
        for event in self.of_file(sample_file_id):
            kind = event.get("event")
            if kind == "apply":
                open_event = event
            elif kind in _CLOSES_APPLY:
                open_event = None
        return self.whole(open_event)

    def last_applied(self, sample_file_id: str) -> dict | None:
        """The apply event of the file's last completed apply, if no rollback
        undid it since, whole."""
        return self.whole(self.last_applied_held(sample_file_id))

    def last_applied_held(self, sample_file_id: str) -> dict | None:
        """:meth:`last_applied` as held in memory."""
        applies: dict[int, dict] = {}
        last = None
        for event in self.of_file(sample_file_id):
            kind = event.get("event")
            if kind == "apply":
                applies[event["seq"]] = event
            elif kind == "applied":
                last = applies.get(event.get("apply_seq"))
            elif kind == "rollback":
                last = None
        return last

    def unmatched(self) -> list[dict]:
        """The applied or rolled-back files whose acquisition samples were not
        matched since: the outcome event of each."""
        pending: dict[str, dict] = {}
        for event in self.events:
            kind = event.get("event")
            if kind in ("applied", "rollback") and event.get("sample_file_id"):
                pending[event["sample_file_id"]] = event
            elif kind == "matched":
                pending.pop(event.get("sample_file_id"), None)
        return list(pending.values())

    def touched_batches(self) -> set[str]:
        """Every batch other than an acquisition one that an apply, a rollback
        or a put-back of the ledger set to ``rematch``, and every acquisition
        batch settling gave the current collections of its modes and set to
        ``rematch`` (``realigned``)."""
        return {
            batch_id
            for event in self.events
            if event.get("event") in ("apply", "rollback", "restored", "realigned")
            for batch_id in event.get("batches") or ()
        }

    def applied_batches(self) -> set[str]:
        """Every batch other than an acquisition one that holds a file an
        apply of the ledger began on: those that may wait on a recalibration
        the pass did (:func:`satisfy_pending`)."""
        return {
            batch_id
            for event in self.events
            if event.get("event") == "apply"
            for batch_id in event.get("batches") or ()
        }

    def lowered_after(self, seq: int) -> set[str]:
        """The batches the ledger took from ``recalibrate`` to ``rematch``
        (``lowered``) after the event ``seq``: those whose recalibration a
        fit applied by then satisfied."""
        return {
            batch_id
            for event in self.events
            if event.get("event") == "lowered" and event.get("seq", 0) > seq
            for batch_id in event.get("batches") or ()
        }

    def stop_requested(self) -> bool:
        return os.path.exists(os.path.join(self.directory, STOP_FILE))


def _json_default(value):
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} is not JSON")


# --- Which files ---


@dataclass(frozen=True)
class Candidate:
    """A TOF file and the sample of it ingest calibrates."""

    sample_file_id: str
    filename: str
    acquired: datetime
    #: What the selection keeps of the file's record (:func:`record_summary`):
    #: its ``status``, its ``verified`` and its stamp (``quality.collection``,
    #: ``quality.node_version`` and the exponent its fit held, in
    #: ``quality.model``), all that :func:`on_target` and
    #: :func:`record_status` read; None where it holds no record. Not the
    #: record itself, with its calibrant lines and its quality block: the
    #: file's turn reads that, in a run and a dry run alike, and weighs a fit
    #: against it (:func:`weigh_against_record`).
    record: dict | None
    range: list | None
    #: None for a blank: no instrument functions, no peaks
    instrument_function_id: str | None
    #: The acquisition samples of the file: id, name, current mode id, and
    #: whether that mode has a calibration collection.
    samples: tuple[dict, ...]
    #: How far the file's processing got, and when that was written
    processing_status: str | None = None
    processing_updated: datetime | None = None

    @property
    def calibrating(self) -> list[dict]:
        return [sample for sample in self.samples if sample["collection_id"]]

    @property
    def mode_id(self) -> str | None:
        calibrating = self.calibrating
        return calibrating[0]["mode_id"] if len(calibrating) == 1 else None


def being_processed(
    status: str | None, updated: datetime | None, now: datetime | None = None
) -> bool:
    """Whether the live ingest is processing the file: in progress, and not
    stalled, as :func:`fresh_in_progress` counts it."""
    if status not in {str(stage) for stage in IN_PROGRESS} or updated is None:
        return False
    return updated >= (now or datetime.now(UTC)) - STALLED_AFTER


def record_summary(record: dict | None) -> dict | None:
    """The parts of a file's record :class:`Candidate` holds: what
    :func:`on_target` and :func:`record_status` read of it, which they read
    of the summary the same. Not what a fit is weighed against
    (:func:`weigh_against_record`): that needs the whole quality block, which
    the file's turn reads."""
    if not isinstance(record, dict):
        return None
    summary = {key: record[key] for key in ("status", "verified") if key in record}
    quality = record.get("quality")
    if isinstance(quality, dict):
        summary["quality"] = {
            key: quality.get(key) for key in ("collection", "node_version")
        }
        fixed_p3 = recorded_fixed_p3(quality)
        if fixed_p3 is not None:
            summary["quality"]["model"] = {"fixed_p3": fixed_p3}
    return summary


async def _current_modes(
    session, mode_ids: set[str | None]
) -> Callable[[str | None], IonizationMode | None]:
    """Each mode's current version, as files' samples are calibrated under:
    a function of a mode id, None for no mode."""
    mode_ids = set(mode_ids) - {None}
    heads = await current_versions(session, mode_ids) if mode_ids else {}
    modes = {
        mode.ionization_mode_id: mode
        for mode in (
            await session.execute(
                select(IonizationMode).where(
                    IonizationMode.ionization_mode_id.in_(mode_ids)
                )
            )
        )
        .scalars()
        .all()
    }

    def current(mode_id: str | None) -> IonizationMode | None:
        if mode_id is None:
            return None
        return heads.get(mode_id) or modes.get(mode_id)

    return current


async def select_candidates(config: Config) -> list[Candidate]:
    """The instrument's TOF files in the range, newest first, each with its
    acquisition samples under the current versions of their modes.

    Each file's record is kept only as far as choosing the file needs
    (:func:`record_summary`): over tens of thousands of files, the records
    whole would hold a gigabyte for the length of the run. They are read a
    few thousand rows at a time, so only those are ever held whole; Postgres
    would parse a ``json`` record once for each part of it selected, which
    takes longer than reading it whole.
    """
    conditions = [
        SampleFile.instrument == config.instrument,
        SampleFile.instrument_type == "tof",
    ]
    if config.first_day:
        conditions.append(
            SampleFile.datetime_utc
            >= datetime.combine(config.first_day, day_time.min, tzinfo=UTC)
        )
    if config.last_day:
        conditions.append(
            SampleFile.datetime_utc
            < datetime.combine(
                config.last_day + timedelta(days=1), day_time.min, tzinfo=UTC
            )
        )
    async with async_session() as session:
        rows = await session.stream(
            select(
                SampleFile.sample_file_id,
                SampleFile.filename,
                SampleFile.datetime_utc,
                SampleFile.mz_calibration,
                SampleFile.range,
                SampleFile.instrument_function_id,
                SampleFile.processing_status,
                SampleFile.processing_updated_utc,
            )
            .where(*conditions)
            .order_by(SampleFile.datetime_utc.desc(), SampleFile.filename)
            .execution_options(yield_per=SELECT_ROWS)
        )
        files = [
            {
                "sample_file_id": row.sample_file_id,
                "filename": row.filename,
                "acquired": row.datetime_utc,
                "record": record_summary(row.mz_calibration),
                "range": row.range,
                "instrument_function_id": row.instrument_function_id,
                "processing_status": row.processing_status,
                "processing_updated": row.processing_updated_utc,
            }
            async for row in rows
        ]
        items = (
            await session.execute(
                select(
                    SampleItem.sample_file_id,
                    SampleItem.sample_item_id,
                    SampleItem.sample_item_name,
                    SampleItem.ionization_mode_id,
                )
                .join(
                    SampleBatch,
                    SampleBatch.sample_batch_id == SampleItem.sample_batch_id,
                )
                .join(
                    SampleFile, SampleFile.sample_file_id == SampleItem.sample_file_id
                )
                .where(*conditions, SampleBatch.sample_batch_type == "ACQUISITION")
                .order_by(SampleItem.sample_item_id)
            )
        ).all()
        current = await _current_modes(
            session, {item.ionization_mode_id for item in items}
        )

    samples_of = defaultdict(list)
    for item in items:
        mode = current(item.ionization_mode_id)
        samples_of[item.sample_file_id].append(
            {
                "sample_item_id": item.sample_item_id,
                "sample_item_name": item.sample_item_name,
                "mode_id": mode.ionization_mode_id if mode else None,
                "mode_name": mode.ionization_mode_name if mode else None,
                "collection_id": mode.calibration_collection_id if mode else None,
            }
        )
    return [
        Candidate(**file, samples=tuple(samples_of.get(file["sample_file_id"], ())))
        for file in files
    ]


# --- The target: the mode's collection as it is now, and this node ---


@dataclass
class ModeTarget:
    mode: IonizationMode
    params: CalibrationFitParams
    #: The collection's isotopes for the mode, labelled; None when it offers
    #: none, which leaves the mode's files nothing to fit against.
    isotopes: object
    #: What a record fitted to the target carries: ``collection`` and
    #: ``node_version``, as ``quality`` holds them, and ``fixed_p3`` where the
    #: instrument's exponent is fixed. Without one the key is absent: the
    #: ledger tells an outcome's target from today's by equality, and the
    #: outcomes of an instrument that has none must go on counting.
    target: dict | None
    #: The ids of the collection's optional anchors, sorted, as the target
    #: was prepared: they set the bar a fit is held to, and the collection's
    #: isotope hash leaves them out. An apply records them, and a batch that
    #: waited on a recalibration counts the fit only while they are the same
    #: (:func:`ledger_refits`).
    anchors: list[str] | None = None


async def prepare_target(mode_id: str, filename: str) -> ModeTarget:
    """The mode's collection as a fit would be given it now.

    :param filename: One of the mode's files, which tells the instrument type
        the isotopes are read at, and the instrument whose fixed exponent a
        fit would hold.
    """
    async with async_session() as session:
        mode = await session.get(IonizationMode, mode_id)
    fixed_p3 = await instrument_fixed_p3(filename)
    params = CalibrationFitParams(
        calibration_collection_id=mode.calibration_collection_id,
        ionization_mechanism_ids=mode.ionization_mechanism_ids,
        polarity=mode.ionization_mode_polarity,
        fixed_p3=fixed_p3,
        **calibration_params_factory(filename).model_dump(),
    )
    isotopes = await _collection_isotopes(
        filename, params, mode.calibration_collection_id
    )
    target = None
    anchors = None
    if isotopes is not None:
        anchors = await optional_anchor_ids(mode.calibration_collection_id)
        target = {
            "collection": {
                "id": mode.calibration_collection_id,
                "isotopes_sha256": calibration_isotopes_sha256(isotopes),
            },
            "node_version": TOF_CALIBRATION_NODE_VERSION,
        }
        if fixed_p3 is not None:
            target["fixed_p3"] = fixed_p3
    return ModeTarget(
        mode=mode, params=params, isotopes=isotopes, target=target, anchors=anchors
    )


def on_target(record: dict | None, target: dict | None) -> bool:
    """Whether an applied record was fitted by this node from the collection
    as it is now, holding the exponent its instrument has now, or none:
    re-fitting it would change nothing."""
    if not target or not isinstance(record, dict):
        return False
    quality = record.get("quality")
    return (
        record.get("status") in APPLIED_STATUSES
        and isinstance(quality, dict)
        and quality.get("collection") == target["collection"]
        and quality.get("node_version") == target["node_version"]
        and recorded_fixed_p3(quality) == target.get("fixed_p3")
    )


#: What a quality block that cannot be judged raises: a record whose block
#: says neither is judged by today's bar, one that says either is not
UNJUDGED = frozenset({"no_quality", "residual_unknown"})


def ok_record_issues(
    old: dict | None, quality: dict | None, filename: str
) -> list[dict]:
    """What today's quality bar finds in an ``ok`` record a fit would replace.

    The record's own ``quality`` block, judged as a fit is
    (:func:`calibration_quality_issues`) for the same file, but for
    ``extrapolated``: that is judged on the fit's strong peaks, so both are
    judged on the same peaks, and only where the record keeps its span. A
    record stored ``ok`` under an older bar - before MAS-189's 7 ppm and
    three ions, say - may raise any other issue today.

    :param old: The ``ok`` record the fit would replace.
    :param quality: The fit's quality block, whose ``strong_peaks`` the old
        record's span is judged on.
    :param filename: The file, which selects the instrument-class bounds.
    :return: One ``{"code", "message"}`` dict per criterion the record fails;
        ``no_quality`` or ``residual_unknown`` among them when its block
        cannot be judged (:data:`UNJUDGED`).
    """
    old_quality = (old or {}).get("quality")
    found = [
        issue
        for issue in calibration_quality_issues(old_quality, filename)
        if issue["code"] != "extrapolated"
    ]
    old_span = old_quality.get("span") if isinstance(old_quality, dict) else None
    if is_span(old_span):
        found += extrapolation_issues(
            {"span": old_span, "strong_peaks": (quality or {}).get("strong_peaks")}
        )
    return found


def issues_against_ok(
    issues: list[dict],
    quality: dict | None,
    old: dict,
    filename: str,
    old_issues: list[dict] | None = None,
) -> list[dict]:
    """The issues of a fit that keep an ``ok`` record from being replaced by it.

    The record is weighed by today's bar, as the fit is
    (:func:`ok_record_issues`): an issue holds the fit back only when the
    record does not raise it too. A record stored ``ok`` under an older bar
    that today's flags for the same reason - two ions, or 8 ppm against a
    7 ppm limit - does not keep a fit that is no worse on it.

    ``extrapolated`` counts only when the old record clears it on the same
    strong peaks. How far a file's strong peaks lie past the calibrants is
    the calibrant set's, not the fit's, and a record from before the reach
    was kept was never judged on it: held against such a record, every fit
    on a set that stops short of the file's peaks would read as worse, and
    the file would keep an axis just as extrapolated. A record whose own
    span is not kept cannot be told apart, so the fit is not held worse than
    it either.

    A record whose block cannot be judged (:data:`UNJUDGED`) keeps the rule
    from before it was weighed: every issue of the fit but ``extrapolated``
    holds it back.

    :param issues: The fit's quality issues
        (:func:`calibration_quality_issues`).
    :param quality: The fit's quality block, whose ``strong_peaks`` the old
        record is judged on.
    :param old: The ``ok`` record the fit would replace.
    :param filename: The file, which selects the instrument-class bounds.
    :param old_issues: :func:`ok_record_issues` of the record, when the
        caller has them already.
    """
    if old_issues is None:
        old_issues = ok_record_issues(old, quality, filename)
    raised = {issue["code"] for issue in old_issues}
    judged = not raised & UNJUDGED
    old_quality = (old or {}).get("quality")
    spanned = isinstance(old_quality, dict) and is_span(old_quality.get("span"))
    held = []
    for issue in issues:
        if issue["code"] == "extrapolated":
            if spanned and "extrapolated" not in raised:
                held.append(issue)
        elif not judged or issue["code"] not in raised:
            held.append(issue)
    return held


def weigh_against_record(
    issues: list[dict], quality: dict | None, old: dict | None, filename: str
) -> tuple[list[dict], list[dict]]:
    """What holds a fit back from replacing a file's record, as a run and a
    dry run both judge it: the fit's issues against an ``ok`` record
    (:func:`issues_against_ok`), and the record's own issues under today's
    bar (:func:`ok_record_issues`). Nothing holds a fit back from replacing
    any other record, and nothing is said of one.

    :return: The issues that hold the fit back, and the old record's.
    """
    if record_status(old) != "ok":
        return [], []
    old_issues = ok_record_issues(old, quality, filename)
    return issues_against_ok(issues, quality, old, filename, old_issues), old_issues


def record_status(record: dict | None) -> str:
    """What kind of record a file holds, as the ledger and the report say it."""
    if not isinstance(record, dict):
        return "none"
    if record.get("status"):
        return str(record["status"])
    if "verified" in record:
        return "legacy"
    return "unfitted"


# --- The axes before: what gives them back bit for bit ---


def _formula(index: np.ndarray, record: dict, offset: float = 0.0) -> np.ndarray:
    """The m/z a record gives a TOF index, the index counted from ``offset``."""
    index = np.asarray(index, dtype=np.float64) + offset
    return np.asarray(tof_to_mass(index, record["mode"], record["par"]), np.float64)


def _index_of(mz: float, record: dict) -> float | None:
    """The TOF index a record gives an m/z, where its mode has an inverse."""
    mode, par = record.get("mode"), record.get("par") or []
    try:
        match mode:
            case 0:
                return par[0] * np.sqrt(mz) + par[1]
            case 1:
                return par[0] / np.sqrt(mz) + par[1]
            case 2:
                return par[0] * mz ** par[2] + par[1]
    except (IndexError, TypeError, ValueError):
        return None
    return None


def _axis_vars(filename: str) -> list[str]:
    """The stores an apply writes the m/z axis of, but the peaks'."""
    path = m_name.parse_path_from_item_filename(filename)
    names = [
        var for var in m_io.get_file_data_vars(path) if var.startswith("sum_signal")
    ]
    if m_name.get_sample_file_type(filename) == "tof_zarr":
        names.append("signal")
    return sorted(names)


def _read_axes(filename: str) -> tuple[dict[str, np.ndarray], tuple | None]:
    """Every m/z axis an apply writes, and the peaks' TOF index and m/z."""
    axes = {var: m_io.load_coord(filename, var, "mz") for var in _axis_vars(filename)}
    try:
        peaks = (
            m_io.load_coord(filename, "peak_timeseries", "tof"),
            m_io.load_coord(filename, "peak_timeseries", "mz"),
        )
    except FileNotFoundError:
        peaks = None
    return axes, peaks


def restore_plan(filename: str, props_record: dict | None) -> tuple[dict, dict]:
    """How the file's m/z axes go back to what they are now, bit for bit.

    An apply writes the axes from the TOF index alone, so an old record that
    was an applied fit gives them all back: it made them. The converter's
    record does not. Its coefficients count samples from the start of the raw
    file's axis, which the converter cut, so the stored axes are the record's
    from the index where the cut ended: that index is found and checked. Its
    peaks' m/z are where the peaks were found on that axis, which no record
    gives exactly, so they are kept as they are.

    Synchronous: it reads the filestore.

    :return: The plan for the ledger - the ``offset`` the record's index
        starts at, None where no offset gives the axes back, and the stores
        ``kept`` as arrays - and the arrays to keep, by store.
    """
    axes, peaks = _read_axes(filename)
    offset = None
    record = props_record if isinstance(props_record, dict) else {}
    if record.get("mode") in _INVERTIBLE_MODES and axes:
        reference = next(iter(axes.values()))
        candidates = [0.0]
        if reference.size:
            start = _index_of(float(reference[0]), record)
            if start is not None and np.isfinite(start):
                candidates.append(float(round(start)))
        for candidate in dict.fromkeys(candidates):
            if all(
                np.array_equal(
                    _formula(np.arange(array.size), record, candidate).astype(
                        array.dtype
                    ),
                    array,
                )
                for array in axes.values()
            ):
                offset = candidate
                break
    kept = {} if offset is not None else dict(axes)
    if peaks is not None:
        tofs, mzs = peaks
        if offset is None or not np.array_equal(
            _formula(tofs, record, offset).astype(mzs.dtype), mzs
        ):
            kept["peak_timeseries"] = mzs
    return {"offset": offset, "kept": sorted(kept)}, kept


def _snapshot_path(ledger: Ledger, sample_file_id: str) -> str:
    """A new snapshot's path, relative to the ledger's directory."""
    count = sum(
        1 for event in ledger.of_file(sample_file_id) if event.get("event") == "apply"
    )
    return os.path.join(SNAPSHOTS, f"{sample_file_id}.{count + 1}.npz")


def write_snapshot(directory: str, relative: str, arrays: dict) -> None:
    """Keep the arrays an old record cannot give back, synced to disk."""
    path = os.path.join(directory, relative)
    with open(path, "wb") as target:
        np.savez_compressed(target, **arrays)
        target.flush()
        os.fsync(target.fileno())


# --- The axis change per band ---


def axis_change(
    old: Callable[[np.ndarray], np.ndarray],
    new_fit: dict,
    n_samples: int,
    edges,
) -> list[dict]:
    """How far a fit moves the m/z axis in each mass band, in ppm.

    Read at :data:`BAND_POINTS` samples evenly over the axis; each band, by
    the m/z it holds now, gets the median change and its smallest and
    largest.

    :param old: The m/z the file holds at a sample index
    """
    if n_samples <= 0:
        return []
    index = np.unique(
        np.linspace(0, n_samples - 1, min(n_samples, BAND_POINTS)).round()
    ).astype(np.int64)
    before = old(index)
    after = _formula(index, new_fit)
    with np.errstate(invalid="ignore", divide="ignore"):
        change = 1e6 * (after - before) / before
    good = np.isfinite(change) & (before > 0)
    labels = audit.band_labels(edges)
    bands = audit.band_of(before[good], edges)
    out = []
    for number, label in enumerate(labels):
        values = change[good][bands == number]
        if values.size:
            out.append(
                {
                    "band": label,
                    "median": float(np.median(values)),
                    "min": float(values.min()),
                    "max": float(values.max()),
                }
            )
    return out


def old_axis(filename: str, props_record: dict | None, offset: float | None):
    """The m/z the file holds at a sample index, and its number of samples."""
    axes, _ = _read_axes(filename)
    if not axes:
        return None, 0
    reference = next(iter(axes.values()))
    if offset is not None:
        return (
            lambda index: _formula(index, props_record, offset),
            int(reference.size),
        )
    stored = np.asarray(reference, dtype=np.float64)
    return (lambda index: stored[index]), int(reference.size)


# --- The fit as ingest makes it, read-only (the dry run) ---


@dataclass
class DryFit:
    fit: dict | None
    quality: dict | None
    issues: list
    reason: str | None
    attempts: int


async def dry_fit(candidate: Candidate, target: ModeTarget) -> DryFit:
    """The fit ingest's calibration would apply, made without writing.

    The audit's handler, which reads the stored peaks and ranks a candidate
    whose timeseries the store does not hold by its stored sum, attempt by
    attempt as ingest makes them (``calibration_attempts``, the tolerance
    widened between two by ``widen_mz_error_tolerance``), until one gives a
    fit with no warning. A TOF file has one attempt, at the mode's own
    tolerance.
    """
    stored = await asyncio.to_thread(audit.read_stored_peaks, candidate.filename)
    _, resolution = await read_instrument_functions(
        candidate.filename, polarity=target.mode.ionization_mode_polarity
    )
    params = target.params.model_copy(deep=True)
    attempts = calibration_attempts(candidate.filename)
    reason = None
    for attempt in range(1, attempts + 1):
        handler = audit.AuditCalibrationHandler(
            stored, params, target.isotopes, resolution, model=None
        )
        await handler.fit()
        if handler.fit_result is not None and not (handler.warning or handler.error):
            quality = fit_quality(handler.stats, params)
            if quality is not None and handler.fitted_on is not None:
                quality.update(handler.fitted_on)
            return DryFit(
                fit={
                    "mode": handler.fit_result["mode"],
                    "par": handler.fit_result["par"],
                },
                quality=quality,
                issues=calibration_quality_issues(quality, candidate.filename),
                reason=None,
                attempts=attempt,
            )
        reason = handler.error or handler.warning
        if attempt < attempts:
            widen_mz_error_tolerance(params)
    return DryFit(None, None, [], reason, attempts)


# --- Pacing ---


async def fresh_in_progress() -> int:
    """The files the live ingest is processing: in progress, and not stalled."""
    async with async_session() as session:
        return int(
            await session.scalar(
                select(func.count()).where(
                    SampleFile.processing_status.in_([str(s) for s in IN_PROGRESS]),
                    SampleFile.processing_updated_utc
                    >= datetime.now(UTC) - STALLED_AFTER,
                )
            )
            or 0
        )


async def hold_for_backlog(config: Config, ledger: Ledger, sleep=asyncio.sleep) -> bool:
    """Wait while the live ingest has more than its share in progress.

    :return: False when a ``STOP`` came while it waited.
    """
    said = False
    while True:
        waiting = await fresh_in_progress()
        if waiting <= config.backlog:
            if said:
                runtime.logger.info("Backlog cleared; going on.")
            return True
        if ledger.stop_requested():
            return False
        if not said:
            runtime.logger.info(
                f"The ingest has {waiting} files in progress, over "
                f"{config.backlog}: holding."
            )
            said = True
        await sleep(BACKLOG_POLL_S)


async def pause(seconds: float, ledger: Ledger, sleep=asyncio.sleep) -> bool:
    """The gap between batches. :return: False when a ``STOP`` came."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ledger.stop_requested():
            return False
        await sleep(min(1.0, end - time.monotonic()))
    return not ledger.stop_requested()


# --- What an apply touches ---


async def _file_state(sample_file_id: str):
    async with async_session() as session:
        return await session.get(SampleFile, sample_file_id)


async def _other_batches(sample_file_id: str) -> dict[str, str]:
    """The batches other than acquisition ones that hold a sample of the
    file, those an apply sets to ``rematch``, and the status of each."""
    async with async_session() as session:
        return dict(
            (
                await session.execute(
                    select(SampleBatch.sample_batch_id, SampleBatch.status)
                    .join(
                        SampleItem,
                        SampleItem.sample_batch_id == SampleBatch.sample_batch_id,
                    )
                    .where(
                        SampleItem.sample_file_id == sample_file_id,
                        SampleBatch.sample_batch_type != "ACQUISITION",
                    )
                    .distinct()
                    .order_by(SampleBatch.sample_batch_id)
                )
            ).all()
        )


async def _assignment_runs(sample_file_id: str) -> list[str]:
    """The peak-assignment runs on the file's samples, which the runner
    leaves as they are (MAS-192) and lists."""
    async with async_session() as session:
        return list(
            (
                await session.execute(
                    select(PeakAssignmentRun.peak_assignment_run_id)
                    .join(
                        SampleItem,
                        SampleItem.sample_item_id == PeakAssignmentRun.sample_item_id,
                    )
                    .where(SampleItem.sample_file_id == sample_file_id)
                    .order_by(PeakAssignmentRun.peak_assignment_run_id)
                )
            )
            .scalars()
            .all()
        )


def _compact(record: dict | None) -> dict | None:
    """A record's parameters, version, status and residuals, for the ledger."""
    if not isinstance(record, dict):
        return None
    quality = record.get("quality") if isinstance(record.get("quality"), dict) else {}
    fixed_p3 = recorded_fixed_p3(quality)
    return {
        "mode": record.get("mode"),
        "par": record.get("par"),
        "status": record_status(record),
        "verified": record.get("verified"),
        "node_version": quality.get("node_version"),
        "collection": quality.get("collection"),
        **({} if fixed_p3 is None else {"fixed_p3": fixed_p3}),
        "n_points": quality.get("n_points"),
        "post_fit_mz_error_ppm": quality.get("post_fit_mz_error_ppm"),
        "pre_fit_mz_error_ppm": quality.get("pre_fit_mz_error_ppm"),
        "residuals": [
            [p.get("ion"), p.get("target_mz"), p.get("residual_ppm"), p.get("retained")]
            for p in quality.get("points") or []
        ],
        "issues": [issue.get("code") for issue in record.get("quality_issues") or []],
    }


def _props_before(filename: str) -> dict:
    """The ``.props`` keys an apply writes, as they are; an absent key is left
    out, and a rollback takes it out again."""
    props = m_io.read_props(filename)
    return {key: props[key] for key in ("mz_calibration", "range") if key in props}


def _processing_before(stored) -> dict:
    """The file's processing status, its detail and when it was recorded, as
    stored at its turn: what a rollback puts back over the status
    :func:`settle` writes (:func:`put_back_processing`)."""
    return {
        "status": stored.processing_status,
        "detail": stored.processing_detail,
        "updated_utc": stored.processing_updated_utc,
    }


# --- One file, run ---


@dataclass
class Outcome:
    kind: str
    detail: dict = field(default_factory=dict)


async def run_file(
    candidate: Candidate,
    target: ModeTarget,
    ledger: Ledger,
    batch: int,
    edges,
) -> Outcome:
    """Calibrate one file as ingest does, keeping an ``ok`` record from a
    ``poor`` fit, with the ledger written before the apply.

    The file is read again at its turn, which can come a day after the run
    chose it: what it holds then is what the ``ok`` rule judges and what the
    ledger records as before. A file calibrated onto the target since is left,
    and so is one the live ingest is processing now, which it calibrates.
    """
    stored = await _file_state(candidate.sample_file_id)
    if stored is None:
        return Outcome("gone")
    if being_processed(stored.processing_status, stored.processing_updated_utc):
        return Outcome(BEING_PROCESSED)
    if on_target(stored.mz_calibration, target.target):
        return Outcome("on target already")
    candidate = replace(candidate, record=stored.mz_calibration, range=stored.range)
    processing = _processing_before(stored)
    sample = candidate.calibrating[0]
    old_record = copy.deepcopy(candidate.record)
    base = {
        "sample_file_id": candidate.sample_file_id,
        "acquired": candidate.acquired,
        "mode_id": target.mode.ionization_mode_id,
        "mode": target.mode.ionization_mode_name,
        "batch": batch,
        "target": target.target,
    }
    state: dict = {}

    async def judge(fit: dict) -> bool:
        issues = calibration_quality_issues(fit.get("quality"), candidate.filename)
        new_status = "poor" if issues else "ok"
        held, old_issues = weigh_against_record(
            issues, fit.get("quality"), old_record, candidate.filename
        )
        if held:
            ledger.write(
                {
                    "event": "kept",
                    **base,
                    "reason": "an ok record is not replaced by a poor fit",
                    "old": _compact(old_record),
                    "new": _compact({**fit, "status": new_status}),
                    "issues": [issue["code"] for issue in issues],
                    "held_by": [issue["code"] for issue in held],
                    "old_issues": [issue["code"] for issue in old_issues],
                }
            )
            state["kept"] = True
            return False
        carried = state.get("apply")
        if carried is not None:
            # An earlier attempt's apply that did not finish may have written
            # the axes and the props: what the file had is that attempt's
            before, plan = carried["before"], carried["restore"]
        else:
            props = await asyncio.to_thread(_props_before, candidate.filename)
            plan, kept = await asyncio.to_thread(
                restore_plan, candidate.filename, props.get("mz_calibration")
            )
            if kept:
                plan["snapshot"] = _snapshot_path(ledger, candidate.sample_file_id)
                await asyncio.to_thread(
                    write_snapshot, ledger.directory, plan["snapshot"], kept
                )
            before = {
                "record": old_record,
                "range": candidate.range,
                "props": props,
                "processing": processing,
            }
        axis, n_samples = await asyncio.to_thread(
            old_axis,
            candidate.filename,
            before["props"].get("mz_calibration"),
            plan["offset"],
        )
        batches = await _other_batches(candidate.sample_file_id)
        # A batch the unfinished attempt held at processing waited on a
        # recalibration if it did when that attempt began
        pending = {b for b, status in batches.items() if status == "recalibrate"}
        pending.update((carried or {}).get("recalibrate") or ())
        state["apply"] = ledger.write(
            {
                "event": "apply",
                **base,
                "before": before,
                "restore": plan,
                "old": _compact(old_record),
                "new": _compact({**fit, "status": new_status}),
                "bands": (axis_change(axis, fit, n_samples, edges) if axis else []),
                "batches": list(batches),
                "recalibrate": sorted(pending),
                "anchors": target.anchors,
                "assignment_runs": await _assignment_runs(candidate.sample_file_id),
            }
        )
        return True

    async def before_apply(fit: dict) -> bool:
        # The runner's own failure - a store it cannot read, a ledger or a
        # snapshot it cannot write - withholds the fit, so it never reaches
        # the node as the file's calibration failing: that would log an error
        # and leave a failure marker over a converter record
        try:
            return await judge(fit)
        except Exception as error:  # noqa: BLE001 - the runner's, not the file's
            runtime.logger.opt(exception=True).info(
                f"Recording {candidate.filename} before its apply raised"
            )
            state["hook_error"] = f"{type(error).__name__}: {error}"
            return False

    outcome = await calibrate_with_retry(
        sample={
            "sample_item_id": sample["sample_item_id"],
            "sample_item_name": sample["sample_item_name"],
            "filename": candidate.filename,
        },
        sample_file_id=candidate.sample_file_id,
        # A process of its own, as the pipeline gives each file: without one
        # a fit's warning has no parent to be raised to and never reaches
        # the retry loop
        process_id=gen_id(8),
        before_apply=before_apply,
    )
    stored = await _file_state(candidate.sample_file_id)
    record = stored.mz_calibration if stored else None
    if "apply" in state:
        apply = state["apply"]
        # A fault can come after the record landed, in the match removal or
        # the batches' status: the apply then has its tail still to do
        if _same_fit(record, apply["new"]) and not outcome.fault:
            ledger.write(
                {
                    "event": "applied",
                    **base,
                    "apply_seq": apply["seq"],
                    "status": record_status(record),
                    "verified": bool(record.get("verified")),
                }
            )
            return Outcome(record_status(record))
        error = state.get("hook_error") or outcome.reason
        ledger.write(
            {"event": "error", **base, "apply_incomplete": True, "error": error}
        )
        # Closed now, not by a later run: put back when its record did not
        # land, finished when it did
        if await _close_now(apply, ledger) == "applied":
            return Outcome(record_status(record), {"error": error})
        return Outcome("error", {"error": error})
    if "hook_error" in state:
        # The next run tries the file again
        ledger.write({"event": "error", **base, "error": state["hook_error"]})
        return Outcome("error", {"error": state["hook_error"]})
    if state.get("kept"):
        return Outcome("kept")
    if outcome.fault:
        # Not the spectrum's: the next run tries the file again
        ledger.write({"event": "error", **base, "error": outcome.reason})
        return Outcome("error", {"error": outcome.reason})
    ledger.write(
        {
            "event": "failed",
            **base,
            "reason": outcome.reason,
            "old": _compact(old_record),
            "record": record_status(record),
        }
    )
    return Outcome("failed", {"reason": outcome.reason})


async def _close_now(apply: dict, ledger: Ledger) -> str | None:
    """Close an apply that did not finish (:func:`close_open_apply`), or
    leave it for the next run's :func:`reconcile` when that fails too.

    :return: What :func:`close_open_apply` answered, or None when it raised.
    """
    try:
        return await close_open_apply(apply, ledger)
    except Exception as error:  # noqa: BLE001 - the next run tries again
        runtime.logger.opt(exception=True).info(
            f"Closing the open apply of {apply['sample_file_id']} raised"
        )
        ledger.write(
            {
                "event": "error",
                "sample_file_id": apply["sample_file_id"],
                "open_apply": apply["seq"],
                "error": f"{type(error).__name__}: {error}",
            }
        )
        return None


# --- Matching what was applied ---


async def _acquisition_samples(sample_file_id: str) -> list[str]:
    async with async_session() as session:
        return list(
            (
                await session.execute(
                    select(SampleItem.sample_item_id)
                    .join(
                        SampleBatch,
                        SampleBatch.sample_batch_id == SampleItem.sample_batch_id,
                    )
                    .where(
                        SampleItem.sample_file_id == sample_file_id,
                        SampleBatch.sample_batch_type == "ACQUISITION",
                    )
                    .order_by(SampleItem.sample_item_id)
                )
            )
            .scalars()
            .all()
        )


async def _acquisition_batches(sample_file_id: str) -> list[str]:
    async with async_session() as session:
        return list(
            (
                await session.execute(
                    select(SampleBatch.sample_batch_id)
                    .join(
                        SampleItem,
                        SampleItem.sample_batch_id == SampleBatch.sample_batch_id,
                    )
                    .where(
                        SampleItem.sample_file_id == sample_file_id,
                        SampleBatch.sample_batch_type == "ACQUISITION",
                    )
                    .distinct()
                    .order_by(SampleBatch.sample_batch_id)
                )
            )
            .scalars()
            .all()
        )


async def realign_acquisition_batches(
    sample_file_id: str, ledger: Ledger
) -> dict[str, str]:
    """Give the file's acquisition batches the collections of the current
    version of their modes, as ingest does when it files into an existing
    batch, before the file's samples are matched against them.

    The apply moved the file's samples onto the current version of their
    mode, but a batch keeps the collections of the version it was made
    under, and matching reads the batch's own rows. A batch whose collections
    changed goes to ``rematch``, a pending recalibration staying, since its
    other samples were matched against the old ones; the ledger records it
    (``realigned``), and :func:`settle` rematches it with the batches the
    applies touched.

    A batch that cannot be brought current is recorded under ``failed`` and
    logged as a warning: its samples are then matched against its old
    collections, and no later settle comes back to it, so the operator is
    the one to act on it.

    :return: The batches that could not be brought current, with the error.
    """
    realigned, failed = [], {}
    for sample_batch_id in await _acquisition_batches(sample_file_id):
        try:
            if await bring_batch_collections_current(sample_batch_id):
                realigned.append(sample_batch_id)
        except Exception as error:  # noqa: BLE001 - one batch's failure
            failed[sample_batch_id] = f"{type(error).__name__}: {error}"
            runtime.logger.warning(
                f"Acquisition batch {sample_batch_id} of file {sample_file_id} "
                f"could not be given its modes' current collections "
                f"({type(error).__name__}); its samples are matched against "
                "the collections it has"
            )
    if realigned:
        await update_sample_batch_status(
            sample_batch_ids=realigned,
            status="rematch",
            independent_transaction=True,
            never_lower=True,
        )
    if realigned or failed:
        ledger.write(
            {
                "event": "realigned",
                "sample_file_id": sample_file_id,
                "batches": realigned,
                "failed": failed,
            }
        )
    return failed


async def _batches_at_rematch(batch_ids) -> list[str]:
    if not batch_ids:
        return []
    async with async_session() as session:
        return list(
            (
                await session.execute(
                    select(SampleBatch.sample_batch_id)
                    .where(
                        SampleBatch.sample_batch_id.in_(sorted(batch_ids)),
                        SampleBatch.status == "rematch",
                    )
                    .order_by(SampleBatch.sample_batch_id)
                )
            )
            .scalars()
            .all()
        )


# --- Batches that waited on a recalibration ---


async def _waiting_samples(batch_ids) -> dict[str, list[tuple[str | None, str | None]]]:
    """The batches of ``batch_ids`` that are at ``recalibrate`` now, each with
    its samples' file and mode, the mode read at its current version (None
    for a sample of no mode).

    :param batch_ids: Batches other than acquisition ones: those an apply
        names (:meth:`Ledger.applied_batches`) or :func:`_batches_of_files`.
    """
    if not batch_ids:
        return {}
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    SampleItem.sample_batch_id,
                    SampleItem.sample_file_id,
                    SampleItem.ionization_mode_id,
                )
                .join(
                    SampleBatch,
                    SampleBatch.sample_batch_id == SampleItem.sample_batch_id,
                )
                .where(
                    SampleBatch.sample_batch_id.in_(sorted(batch_ids)),
                    SampleBatch.status == "recalibrate",
                )
                .order_by(SampleItem.sample_batch_id, SampleItem.sample_item_id)
            )
        ).all()
        current = await _current_modes(
            session, {row.ionization_mode_id for row in rows}
        )
    waiting: dict[str, list] = defaultdict(list)
    for row in rows:
        mode = current(row.ionization_mode_id)
        waiting[row.sample_batch_id].append(
            (row.sample_file_id, mode.ionization_mode_id if mode else None)
        )
    return dict(waiting)


async def _batches_of_files(sample_file_ids) -> set[str]:
    """The batches other than acquisition ones that hold a sample of any of
    the files."""
    if not sample_file_ids:
        return set()
    async with async_session() as session:
        return set(
            (
                await session.execute(
                    select(SampleItem.sample_batch_id)
                    .join(
                        SampleBatch,
                        SampleBatch.sample_batch_id == SampleItem.sample_batch_id,
                    )
                    .where(
                        SampleItem.sample_file_id.in_(sorted(sample_file_ids)),
                        SampleBatch.sample_batch_type != "ACQUISITION",
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )


async def ledger_refits(ledger: Ledger, sample_file_ids) -> dict[str, str]:
    """Which of the files this ledger re-fitted, as a batch waiting on a
    recalibration counts a file, and the mode each was fitted in.

    A file counts when the ledger's last completed apply of it is a refit's
    (not the transfer step's) that no rollback undid and no later apply left
    open, its stored record is still that fit (:func:`_same_fit`), and that
    record is on the current target of its mode (:func:`on_target`): the
    mode's collection as it is now, read at the mode's current version, with
    the optional anchors the apply recorded. A fit below the quality bar
    counts, as on the batch route. A file the pass kept, skipped, found on
    target already or left to the transfer step has no such apply.

    :return: Each file that counts, and the current version of the mode its
        fit was made in.
    """
    still_open = ledger.open_applies()
    held = {}
    for sample_file_id in sample_file_ids:
        if sample_file_id is None or sample_file_id in still_open:
            continue
        event = ledger.last_applied_held(sample_file_id)
        if event is not None and event.get("step") != TRANSFER_STEP:
            held[sample_file_id] = event
    if not held:
        return {}
    applies = {
        event["sample_file_id"]: event for event in ledger.read_back(held.values())
    }
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    SampleFile.sample_file_id,
                    SampleFile.filename,
                    SampleFile.mz_calibration,
                )
                .where(SampleFile.sample_file_id.in_(sorted(applies)))
                .order_by(SampleFile.sample_file_id)
            )
        ).all()
        current = await _current_modes(
            session, {apply.get("mode_id") for apply in applies.values()}
        )
    targets: dict[str, ModeTarget | None] = {}
    refits = {}
    for row in rows:
        apply = applies[row.sample_file_id]
        if not _same_fit(row.mz_calibration, apply.get("new")):
            continue
        mode = current(apply.get("mode_id"))
        if mode is None:
            continue
        mode_id = mode.ionization_mode_id
        if mode_id not in targets:
            try:
                targets[mode_id] = await prepare_target(mode_id, row.filename)
            except Exception as error:  # noqa: BLE001 - the batches keep waiting
                runtime.logger.warning(
                    f"The target of mode {mode_id} could not be read "
                    f"({type(error).__name__}); the batches that wait on a "
                    "recalibration of its files keep waiting"
                )
                targets[mode_id] = None
        target = targets[mode_id]
        if (
            target is None
            or not on_target(row.mz_calibration, target.target)
            or apply.get("anchors") is None
            or sorted(apply["anchors"]) != target.anchors
        ):
            continue
        refits[row.sample_file_id] = mode_id
    return refits


def judge_waiting(
    waiting: dict[str, list[tuple[str | None, str | None]]], refits: dict[str, str]
) -> tuple[list[str], list[dict]]:
    """Which batches waiting on a recalibration owe none after the pass.

    A batch owes none when each of its samples is a sample of a file the pass
    re-fitted, in the mode the sample has: the rule a batch **Recalibrate**
    gives the other batches it re-fitted every file of (MAS-1201).

    :param waiting: Each batch at ``recalibrate``, with its samples' file and
        current mode (:func:`_waiting_samples`).
    :param refits: Each file the pass re-fitted, and the mode of the fit.
    :return: The batches that owe none, and of the others each that holds a
        file the pass re-fitted, with how many of its files count
        (``refitted``) and how many it holds (``files``).
    """
    done, left = [], []
    for sample_batch_id, samples in sorted(waiting.items()):
        counts: dict[str | None, bool] = {}
        for sample_file_id, mode_id in samples:
            fitted = sample_file_id in refits and refits[sample_file_id] == mode_id
            counts[sample_file_id] = counts.get(sample_file_id, True) and fitted
        refitted = sum(counts.values())
        if refitted == len(counts):
            done.append(sample_batch_id)
        elif any(sample_file_id in refits for sample_file_id in counts):
            left.append(
                {
                    "sample_batch_id": sample_batch_id,
                    "refitted": refitted,
                    "files": len(counts),
                }
            )
    return done, left


async def satisfy_pending(ledger: Ledger) -> tuple[int, list[dict]]:
    """Take each batch the pass did the recalibration of from ``recalibrate``
    to ``rematch``, for :func:`settle` to rematch it.

    The batches judged are those other than acquisition ones that hold a file
    an apply of the ledger began on and are at ``recalibrate`` now: one that
    waited on a recalibration when the apply began, which the apply left
    there, or one flagged since. A batch whose every sample is of a file the
    pass re-fitted (:func:`ledger_refits`), in the mode the sample has
    (:func:`judge_waiting`), goes to ``rematch``, written only over
    ``recalibrate``: one a person or the app moved off it meanwhile is left
    alone. The ledger records the batches it lowered (``lowered``), which a
    rollback of one of their files gives the recalibration back
    (:func:`rollback_file`).

    :return: How many batches it lowered, and the batches it leaves at
        ``recalibrate`` that hold a file the pass re-fitted
        (:func:`judge_waiting`).
    """
    waiting = await _waiting_samples(ledger.applied_batches())
    if not waiting:
        return 0, []
    refits = await ledger_refits(
        ledger,
        {
            sample_file_id
            for samples in waiting.values()
            for sample_file_id, _ in samples
        },
    )
    done, left = judge_waiting(waiting, refits)
    if not done:
        return 0, left
    result = await update_sample_batch_status(
        sample_batch_ids=done,
        status="rematch",
        independent_transaction=True,
        only_over=["recalibrate"],
    )
    lowered = sorted(result["data"]["updated_batch_ids"])
    if lowered:
        ledger.write({"event": "lowered", "batches": lowered})
    return len(lowered), left


async def dry_pending(ledger: Ledger, would_refit: dict[str, str]) -> dict:
    """What a run would do to the batches waiting on a recalibration that
    hold a file it would refit, read only: judged as :func:`satisfy_pending`
    judges them, the files the dry run would apply a fit to counted as
    re-fitted beside those the ledger re-fitted.

    :param would_refit: Each file the dry run would apply a fit to, and its
        mode.
    :return: How many such batches are at ``recalibrate`` (``batches``), how
        many a run would satisfy (``would_satisfy``), and those it would
        leave (``would_leave``, as :func:`judge_waiting` gives them).
    """
    waiting = await _waiting_samples(await _batches_of_files(set(would_refit)))
    files = {
        sample_file_id for samples in waiting.values() for sample_file_id, _ in samples
    }
    refits = {**await ledger_refits(ledger, files), **would_refit}
    done, left = judge_waiting(waiting, refits)
    return {"batches": len(waiting), "would_satisfy": len(done), "would_leave": left}


#: The statuses of ``rematch_batch`` (``match_controller``) after which the
#: batch is ready: ``success``, matches removed or computed without a
#: failure, and ``skipped``, nothing left to remove or compute. ``partial``
#: and ``failed`` leave it at ``rematch`` with samples unmatched, and
#: ``locked`` means another rematch held it.
REMATCH_DONE = frozenset({"success", "skipped"})

#: The sentence that ends the processing detail :func:`settle` writes: the
#: runner cannot rebuild what ingest learned binding the file (its streams,
#: an undeclared record, a stale store), so the detail is the runner's own
RECALIBRATED = (
    "The stored file was re-calibrated after it was processed, so the notes "
    "of its processing are not repeated here."
)


def recalibrated_outcome(
    record: dict | None, samples: int, matched: int, failed: dict[str, str]
) -> tuple[ProcessingStatus, str | None]:
    """The processing status and detail of a file the runner calibrated and
    whose samples :func:`settle` then matched, as ingest ends a run: from the
    file's record and the matches alone.

    - A sample's match raised: ``failed``, as ingest's wrapper records a run
      whose match raised, saying the calibration was applied and for how
      many of the file's samples matching failed.
    - The record is not verified: ``calibration_failed``, with what is wrong
      with it; matching was skipped, as ingest skips it.
    - Otherwise ``done``: how many samples were matched, the transfer's note
      for a transferred record or the quality reasons for a ``poor`` one, and
      which scan ranges run on a neighbour's calibration.

    Only these finished statuses: one in progress would make the runner's
    own guards read the file as the live ingest's (:func:`being_processed`).

    :param record: The file's record after the apply.
    :param samples: How many acquisition samples the file has.
    :param matched: How many of them were matched.
    :param failed: The samples whose match raised, with the error.
    :return: The status and its detail.
    """
    if failed:
        first = next(iter(failed.values()))
        return ProcessingStatus.FAILED, compose_detail(
            "The m/z calibration was applied, but matching failed for "
            f"{len(failed)} of its {samples} sample{'s' if samples != 1 else ''}: "
            f"{first.rstrip('.')}.",
            RECALIBRATED,
        )
    if not _is_verified_record(record):
        return ProcessingStatus.CALIBRATION_FAILED, compose_detail(
            _calibration_failure_detail(record),
            "Matching and peak assignment were skipped.",
            RECALIBRATED,
        )
    note = tof_transfer.transfer_note(record)
    if note is None and (record or {}).get("status") == "poor":
        note = _calibration_failure_detail(record)
    return ProcessingStatus.DONE, compose_detail(
        f"Matched {matched} sample{'s' if matched != 1 else ''}." if matched else None,
        note,
        carried_calibration_note(record),
        RECALIBRATED,
    )


async def _write_recalibrated_status(
    sample_file_id: str, stored, samples: int, matched: list, failed: dict
) -> dict:
    """Write the processing status of a file an apply calibrated
    (:func:`recalibrated_outcome`), unless the live ingest claimed the file
    since its apply (:func:`being_processed`): its status is then that run's,
    which a finished one would show as done and release. No status is
    written then, so a rollback leaves the row as well.

    :return: What the ``matched`` event says of it: the status and detail
        written under ``processing``, or why none was under
        ``processing_left``.
    """
    if being_processed(stored.processing_status, stored.processing_updated_utc):
        return {"processing_left": BEING_PROCESSED}
    # What ingest's run left on the file is about the calibration the apply
    # replaced
    status, detail = recalibrated_outcome(
        stored.mz_calibration, samples, len(matched), failed
    )
    await record_processing_status(sample_file_id, status, detail)
    return {"processing": {"status": status.value, "detail": detail}}


#: The failures a run's settles count, as :func:`log_report` names them
SETTLE_FAILURES = (
    ("failed", "acquisition sample(s) whose match raised"),
    (
        "realign_failed",
        "acquisition batch(es) not given their modes' current collections",
    ),
    ("rematch_failed", "batch rematch(es) that raised or did not succeed"),
)


async def settle(config: Config, ledger: Ledger) -> dict:
    """Match what the applies and rollbacks cleared, under the backlog guard.

    The file's acquisition batches are first given the collections of the
    current version of their modes (:func:`realign_acquisition_batches`).
    Then the file's acquisition samples are matched as ingest matches them,
    where the file's record is verified (``match_compute_sample``). A file an
    apply calibrated then gets the processing status and detail of its new
    record (:func:`recalibrated_outcome`), written as ingest writes one, so
    the Raw files view and the instrument's notifications follow; the
    ``matched`` event records them. A file the live ingest claimed since its
    apply keeps the status of that run, and the event says so
    (:func:`_write_recalibrated_status`). A file a rollback put back gets none: the
    rollback gave it its own back. Every other batch an apply set to
    ``rematch``, and every acquisition batch whose collections changed, is
    rematched, which computes the matches its samples lack
    (``rematch_batch``).

    Before the rematches, each batch that waited on a recalibration the pass
    did goes from ``recalibrate`` to ``rematch`` (:func:`satisfy_pending`),
    and is rematched with the others.

    :return: Counts, the batches still at ``rematch``, and the batches still
        at ``recalibrate`` that hold a file the pass re-fitted
        (``left_at_recalibrate``, each with how many of its files the pass
        re-fitted and how many it holds). ``failed`` counts
        the acquisition samples whose match raised, ``realign_failed`` the
        batches that could not be given their modes' current collections, and
        ``rematch_failed`` the rematches that raised or ended other than in
        :data:`REMATCH_DONE`; ``batches`` counts only the rematches that did,
        and ``recalibrations_satisfied`` the batches taken from
        ``recalibrate``. The ledger names each.
    """
    # Present when none failed, so a run's JSON says so
    counts = Counter({key: 0 for key, _ in SETTLE_FAILURES})
    for event in ledger.unmatched():
        if not await hold_for_backlog(config, ledger):
            counts["stopped"] += 1
            break
        sample_file_id = event["sample_file_id"]
        stored = await _file_state(sample_file_id)
        if stored is None:
            ledger.write(
                {"event": "matched", "sample_file_id": sample_file_id, "gone": True}
            )
            continue
        counts["realign_failed"] += len(
            await realign_acquisition_batches(sample_file_id, ledger)
        )
        samples = await _acquisition_samples(sample_file_id)
        matched, failed = [], {}
        if _is_verified_record(stored.mz_calibration):
            for sample_item_id in samples:
                try:
                    await match_compute_sample(
                        sample_item_id=sample_item_id,
                        independent_transaction=False,
                        process_id=gen_id(8),
                    )
                    matched.append(sample_item_id)
                except Exception as error:  # noqa: BLE001 - one sample's failure
                    failed[sample_item_id] = f"{type(error).__name__}: {error}"
        written = {}
        # A rollback's file gets its own status back from the rollback
        # (:func:`put_back_processing`)
        if event.get("event") == "applied":
            written = await _write_recalibrated_status(
                sample_file_id, stored, len(samples), matched, failed
            )
        ledger.write(
            {
                "event": "matched",
                "sample_file_id": sample_file_id,
                "apply_seq": event.get("apply_seq"),
                "matched": matched,
                "failed": failed,
                "unverified": not _is_verified_record(stored.mz_calibration),
                **written,
            }
        )
        counts["files"] += 1
        counts["samples"] += len(matched)
        counts["failed"] += len(failed)

    counts["recalibrations_satisfied"], left_at_recalibrate = await satisfy_pending(
        ledger
    )
    for sample_batch_id in await _batches_at_rematch(ledger.touched_batches()):
        if counts["stopped"] or not await hold_for_backlog(config, ledger):
            counts["stopped"] += 1
            break
        try:
            result = await rematch_batch(
                sample_batch_id=sample_batch_id,
                full_remove=False,
                independent_transaction=False,
                process_id=gen_id(8),
            )
            status = (result or {}).get("status")
        except Exception as error:  # noqa: BLE001 - one batch's failure
            status = f"raised {type(error).__name__}"
        ledger.write(
            {"event": "rematched", "sample_batch_id": sample_batch_id, "status": status}
        )
        counts["batches" if status in REMATCH_DONE else "rematch_failed"] += 1
    left = await _batches_at_rematch(ledger.touched_batches())
    return {
        **counts,
        "left_at_rematch": left,
        "left_at_recalibrate": left_at_recalibrate,
    }


# --- Rollback ---


class CannotRestore(Exception):
    """A file's axes cannot all be given back as the ledger recorded them."""


def restore_axes(
    filename: str, before: dict, plan: dict, kept: dict
) -> tuple[dict[str, np.ndarray], np.ndarray | None]:
    """Every m/z axis of the file as it was before the apply, and its peaks',
    decided before any is written.

    A store the ledger kept takes the kept array; any other takes the old
    record's axis from the plan's offset. A store made since the apply, such
    as the ``sum_signal_<hash>`` cache a time window of the file leaves, is in
    neither when no offset gives the axes back: it takes the file's axis the
    ledger kept, which is what a cache is on, when one kept axis has its size.

    Synchronous: it reads the filestore.

    :raises CannotRestore: On a store no axis can be decided for, before
        anything is written.
    """
    record = before["props"].get("mz_calibration") or {}
    offset = plan.get("offset")
    kept_axes = [kept[name] for name in sorted(kept) if name != "peak_timeseries"]
    axes = {}
    for var in _axis_vars(filename):
        if var in kept:
            axes[var] = kept[var]
            continue
        size = m_io.load_coord(filename, var, "mz").size
        if offset is not None:
            axes[var] = _formula(np.arange(size), record, offset)
            continue
        same = [axis for axis in kept_axes if axis.size == size]
        if not same or any(not np.array_equal(same[0], axis) for axis in same[1:]):
            raise CannotRestore(
                f"the store {var} was made after the apply, and no axis the "
                "ledger kept is its size"
            )
        axes[var] = same[0]
    try:
        tofs = m_io.load_coord(filename, "peak_timeseries", "tof")
    except FileNotFoundError:
        tofs = None
    peaks = None
    if tofs is not None:
        if "peak_timeseries" in kept:
            peaks = kept["peak_timeseries"]
        elif offset is not None:
            peaks = _formula(tofs, record, offset)
        else:
            raise CannotRestore(
                "the peaks were stored after the apply, and no offset gives their m/z"
            )
    return axes, peaks


class RestoreHandler(TofCalibrationHandler):
    """Writes a file's m/z axes and ``.props`` back as the ledger recorded
    them, under the locks an apply holds (``_guarded_apply``)."""

    def __init__(self, filename: str, before: dict, plan: dict, kept: dict):
        super().__init__(filename, None, None)
        self._before = before
        self._plan = plan
        self._kept = kept

    def _apply_sync(self, fit: dict):
        # Every axis decided under the lock before the first is written, so a
        # store that cannot be given back leaves the file as it is
        axes, peaks = restore_axes(self.filename, self._before, self._plan, self._kept)
        for var, axis in axes.items():
            m_io.update_zarr_array_coord(self.filename, var, "mz", axis)
        if peaks is not None:
            m_io.update_zarr_array_coord(self.filename, "peak_timeseries", "mz", peaks)
        props_before = self._before["props"]
        path = os.path.join(
            m_name.parse_path_from_item_filename(self.filename), ".props"
        )
        props = m_io.read_props(self.filename)
        for key in ("mz_calibration", "range"):
            if key in props_before:
                props[key] = props_before[key]
            else:
                props.pop(key, None)
        write_json(path, props, indent=4)


def _same_fit(record: dict | None, other: dict | None) -> bool:
    """Whether two records hold the same fit: the same parameters, fitted by
    the same node version from the same collection.

    The parameters alone do not tell an apply that landed from one that did
    not: a refit from the same peaks and calibrants gives the parameters the
    file already had, and only the stamp of the collection or the node it was
    made by is new. Either may be a full record, whose stamp is in its
    ``quality``, or the ledger's compact one (:func:`_compact`).
    """

    def fingerprint(value):
        # No record, and a failure marker the node made of none, hold none
        value = value if isinstance(value, dict) else {}
        stamp = value["quality"] if isinstance(value.get("quality"), dict) else value
        return (
            value.get("mode"),
            value.get("par"),
            stamp.get("collection"),
            stamp.get("node_version"),
        )

    return fingerprint(record) == fingerprint(other)


def _kept_arrays(ledger: Ledger, plan: dict) -> dict:
    if not plan.get("snapshot"):
        return {}
    with np.load(os.path.join(ledger.directory, plan["snapshot"])) as arrays:
        return {name: arrays[name] for name in arrays.files}


async def _held_batches(sample_file_id: str, pending_before=(), owed=()):
    """The file's samples, the batches other than acquisition ones that hold
    them, and of those the ones that wait on a recalibration: at
    ``recalibrate`` now, at ``processing`` and at ``recalibrate`` when the
    apply began (``pending_before``), or owing again a recalibration the
    ledger took them off (``owed``, :meth:`Ledger.lowered_after`), whatever
    their status now."""
    affected = await fetch_affected_sample_data(
        sample_file_ids=[sample_file_id], include_objects=True
    )
    batches = [
        batch
        for batch in affected.affected_sample_batches or []
        if batch.sample_batch_type != "ACQUISITION"
    ]
    pending = [
        batch.sample_batch_id
        for batch in batches
        if batch.status == "recalibrate"
        or (batch.status == "processing" and batch.sample_batch_id in pending_before)
        or batch.sample_batch_id in owed
    ]
    return affected, [batch.sample_batch_id for batch in batches], pending


async def _release(held: list[str], pending: list[str]) -> None:
    """The batches back to waiting, as an apply leaves them: a pending
    recalibration kept, every other at ``rematch``."""
    if pending:
        await update_sample_batch_status(
            sample_batch_ids=pending, status="recalibrate", independent_transaction=True
        )
    await update_sample_batch_status(
        sample_batch_ids=held,
        status="rematch",
        independent_transaction=True,
        never_lower=True,
    )


async def _remove_matches(affected) -> None:
    for sample in affected.affected_samples or []:
        await match_remove_sample(
            sample_item_id=sample.sample_item_id,
            full_remove=True,
            independent_transaction=False,
            process_id=gen_id(8),
        )


async def _write_back(
    sample_file, event: dict, ledger: Ledger, *, remove_matches: bool, owed=()
) -> list[str]:
    """Write back what the file had before the apply the event records: its
    m/z axes and ``.props``, then its database record and range.

    Its batches other than acquisition ones are held at ``processing`` while
    it does, and go to ``rematch`` after, as around an apply
    (``calibration_mz_apply``). Not through the apply itself: it judges and
    stamps every fit it is given, and this writes the old record back as it
    was.

    :param remove_matches: Whether the file's samples lose their matches: they
        were made on the axes being taken back.
    :param owed: The batches that go back to ``recalibrate`` whatever their
        status (:func:`_held_batches`).
    :raises CannotRestore: Before anything is touched.
    :return: The batches it set to ``rematch``.
    """
    plan, before = event["restore"], event["before"]
    kept = await asyncio.to_thread(_kept_arrays, ledger, plan)
    # Decided before the batches are held: a refusal touches nothing
    await asyncio.to_thread(restore_axes, sample_file.filename, before, plan, kept)
    affected, held, pending = await _held_batches(
        sample_file.sample_file_id, event.get("recalibrate") or (), owed
    )
    await update_sample_batch_status(
        sample_batch_ids=held, status="processing", independent_transaction=True
    )
    try:
        await RestoreHandler(sample_file.filename, before, plan, kept).apply({})
        sample_file.mz_calibration = copy.deepcopy(before["record"])
        sample_file.range = copy.deepcopy(before["range"])
        await update_sample_file(
            sample_file.sample_file_id, SampleFileUpdate(**sample_file.to_dict())
        )
        if remove_matches:
            await _remove_matches(affected)
    finally:
        await _release(held, pending)
    return held


async def rollback_file(event: dict, ledger: Ledger) -> Outcome:
    """Put back what a file had before the apply the event records.

    The file's samples lose their matches and its batches other than
    acquisition ones go to ``rematch``, as after an apply; :func:`settle` then
    matches them again. A batch the ledger took from ``recalibrate`` after
    the apply (:func:`satisfy_pending`) owes that recalibration again and
    goes back to ``recalibrate``: the fit that satisfied it is taken back.
    The file's processing status and detail go back to what they were before
    the apply, where :func:`settle` wrote its own over them
    (:func:`put_back_processing`); the ``rollback`` event says which.

    A file that already holds its record from before the apply is one an
    earlier rollback wrote back, and then failed or was cut off before it
    said so: the match removal or the batches' status still to do. It is
    rolled back again in full, which writes the same axes and record, and
    finishes it.
    """
    sample_file_id = event["sample_file_id"]
    sample_file = await fetch_sample_file(sample_file_id=sample_file_id)
    record = sample_file.mz_calibration
    reason = None
    if not (
        _same_fit(record, event.get("new"))
        or _same_fit(record, event["before"]["record"])
    ):
        reason = "the record changed since the runner applied it"
    else:
        owed = ledger.lowered_after(event["seq"])
        try:
            held = await _write_back(
                sample_file, event, ledger, remove_matches=True, owed=owed
            )
        except CannotRestore as error:
            reason = str(error)
    if reason is not None:
        ledger.write(
            {
                "event": "rollback_refused",
                "sample_file_id": sample_file_id,
                "apply_seq": event["seq"],
                "reason": reason,
            }
        )
        return Outcome("refused", {"reason": reason})
    processing = await put_back_processing(event, ledger)
    ledger.write(
        {
            "event": "rollback",
            "sample_file_id": sample_file_id,
            "apply_seq": event["seq"],
            "of_batch": event.get("batch"),
            "mode_id": event.get("mode_id"),
            "batches": held,
            "recalibrate_again": [b for b in held if b in owed],
            "processing": processing,
        }
    )
    return Outcome("rolled_back")


#: Why a rollback leaves a file's processing status as it is
NO_PROCESSING_BEFORE = (
    "the apply was recorded by a runner that kept no processing status before it"
)
NO_PROCESSING_WRITTEN = "the runner wrote no processing status for this apply"
PROCESSING_NOT_WRITTEN = "the processing status could not be written back"


def _processing_written(ledger: Ledger, event: dict) -> dict | None:
    """The processing status :func:`settle` wrote for the apply the event
    records, if it wrote one."""
    matched = [
        held
        for held in ledger.of_file(event["sample_file_id"])
        if held.get("event") == "matched" and held.get("apply_seq") == event["seq"]
    ]
    for whole in ledger.read_back(matched):
        if whole.get("processing"):
            return whole["processing"]
    return None


async def put_back_processing(event: dict, ledger: Ledger) -> dict:
    """Write back the processing status and detail the file had before the
    apply the event records, when the runner wrote one over them
    (:func:`settle`), status and detail both, no status included.

    An apply event from a ledger written before the runner kept them has
    none to put back, and the status is left as it is; so is one whose file
    the runner wrote no status for, which still holds what it had, and one
    whose file the live ingest is processing now (:func:`being_processed`),
    whose status is that run's.

    :return: What the rollback event says of it: ``put_back`` with the
        status, its detail and when it was recorded, or ``left`` with why
        not.
    """
    before = event["before"].get("processing")
    if before is None:
        return {"left": NO_PROCESSING_BEFORE}
    if _processing_written(ledger, event) is None:
        return {"left": NO_PROCESSING_WRITTEN}
    stored = await _file_state(event["sample_file_id"])
    if stored is not None and being_processed(
        stored.processing_status, stored.processing_updated_utc
    ):
        return {"left": BEING_PROCESSED}
    updated = before.get("updated_utc")
    if not await restore_processing_status(
        event["sample_file_id"],
        before.get("status"),
        before.get("detail"),
        datetime.fromisoformat(updated) if isinstance(updated, str) else updated,
    ):
        return {"left": PROCESSING_NOT_WRITTEN}
    return {"put_back": before}


# --- An apply a run left open ---


async def close_open_apply(event: dict, ledger: Ledger) -> str:
    """Bring a file whose apply no outcome followed to a state the ledger
    knows, by what its database record holds now.

    - The apply's fit: the apply landed, and the run was cut off before it
      said so. What the apply had left undone after its record - the
      samples' matches removed, the batches at ``rematch`` - is done, and the
      apply is ``applied``: matched by :func:`settle`, and a rollback can
      undo it.
    - What the file had before: the apply did not land, but may have written
      some of the axes and the ``.props``. They are put back as the ledger
      recorded them, and the record too, over a failure marker the node may
      have left on a converter record (``restored``). The samples' matches
      are on those axes, and are kept. The file is then offered again.
    - Anything else: an apply since, by a person or a re-process, rewrote
      every axis of the file and its record, and the open apply is
      ``superseded``.

    :return: Which of them, or ``left open`` with the reason logged and in
        the ledger when the axes cannot be given back.
    """
    sample_file_id = event["sample_file_id"]
    ids = {
        "sample_file_id": sample_file_id,
        "apply_seq": event["seq"],
        "mode_id": event.get("mode_id"),
        "target": event.get("target"),
        "batch": event.get("batch"),
    }
    if event.get("step"):
        # A transfer's outcome stays the step's: :meth:`Ledger.settled` must
        # not read it as the refit's
        ids["step"] = event["step"]
    sample_file = await _file_state(sample_file_id)
    if sample_file is None:
        ledger.write({"event": "superseded", **ids, "reason": "the file is gone"})
        return "superseded"
    record = sample_file.mz_calibration
    if _same_fit(record, event.get("new")):
        affected, held, pending = await _held_batches(
            sample_file_id, event.get("recalibrate") or ()
        )
        try:
            await _remove_matches(affected)
        finally:
            await _release(held, pending)
        ledger.write(
            {
                "event": "applied",
                **ids,
                "status": record_status(record),
                "verified": bool(record.get("verified")),
                "reconciled": True,
            }
        )
        return "applied"
    if _same_fit(record, event["before"]["record"]):
        try:
            held = await _write_back(sample_file, event, ledger, remove_matches=False)
        except CannotRestore as error:
            runtime.logger.info(
                f"The open apply of {sample_file.filename} is left open: {error}."
            )
            ledger.write({"event": "restore_refused", **ids, "reason": str(error)})
            return "left open"
        ledger.write({"event": "restored", **ids, "batches": held})
        return "restored"
    ledger.write(
        {
            "event": "superseded",
            **ids,
            "reason": "another apply replaced the record since",
            "record": _compact(record),
        }
    )
    return "superseded"


async def reconcile(ledger: Ledger) -> Counter:
    """Close every apply the ledger has open (:func:`close_open_apply`), as
    the first thing a run or a rollback does."""
    counts = Counter()
    for event in list(ledger.read_back(ledger.open_applies().values())):
        try:
            counts[await close_open_apply(event, ledger)] += 1
        except Exception as error:  # noqa: BLE001 - one file's failure
            runtime.logger.opt(exception=True).info(
                f"Closing the open apply of {event['sample_file_id']} raised"
            )
            ledger.write(
                {
                    "event": "error",
                    "sample_file_id": event["sample_file_id"],
                    "open_apply": event["seq"],
                    "error": f"{type(error).__name__}: {error}",
                }
            )
            counts["left open"] += 1
    return counts


def rollback_events(ledger: Ledger, selection: tuple[str, ...]) -> list[dict]:
    """The apply events to undo: each named file's last, or a batch's."""
    wanted_files: set[str] = set()
    wanted_batches: set[int] = set()
    for item in selection:
        kind, _, value = item.partition(":")
        if kind == "file":
            wanted_files.add(value)
        else:
            wanted_batches.add(int(value))
    candidates = {
        event["sample_file_id"]
        for event in ledger.events
        if event.get("event") == "apply"
        and (
            event["sample_file_id"] in wanted_files
            or event.get("batch") in wanted_batches
        )
    }
    events = []
    for sample_file_id in sorted(candidates):
        last = ledger.last_applied(sample_file_id)
        if last is None:
            continue
        if sample_file_id in wanted_files or last.get("batch") in wanted_batches:
            events.append(last)
    return events


# --- The transfer step: files in modes without calibrants ---

#: The ``step`` of the transfer step's ledger events; a refit's have none.
TRANSFER_STEP = "transfer"

#: What the transfer step says of a file it leaves, or will take.
NO_NEIGHBOUR = "no fitted file within the window"
NEIGHBOURS_OFF_TARGET = "its fitted neighbours are not on target"
CANNOT_TAKE = "cannot take a transfer: "
TO_TRANSFER = "to transfer"
ON_TARGET = "on target already"
ROLLED_BACK = "rolled back, in the ledger already"
WAITING = "waiting for the refit"


def _from(count: int) -> str:
    return "two files" if count == 2 else "one file"


async def _lender_files(
    sample_file_ids: list[str],
) -> dict[str, tuple[dict | None, str | None]]:
    """Each file's record, and the mode it is fitted in now.

    The mode is the current version of the mode of the file's one
    acquisition sample in a mode with a calibration collection, as
    :attr:`Candidate.mode_id` reads it; None for a file with none, or with
    more than one, which ingest does not fit.
    """
    async with async_session() as session:
        records = dict(
            (
                await session.execute(
                    select(SampleFile.sample_file_id, SampleFile.mz_calibration).where(
                        SampleFile.sample_file_id.in_(sample_file_ids)
                    )
                )
            ).all()
        )
        items = (
            await session.execute(
                select(SampleItem.sample_file_id, SampleItem.ionization_mode_id)
                .join(
                    SampleBatch,
                    SampleBatch.sample_batch_id == SampleItem.sample_batch_id,
                )
                .where(
                    SampleItem.sample_file_id.in_(sample_file_ids),
                    SampleBatch.sample_batch_type == "ACQUISITION",
                )
            )
        ).all()
        current = await _current_modes(
            session, {item.ionization_mode_id for item in items}
        )
    fitted_in = defaultdict(list)
    for item in items:
        mode = current(item.ionization_mode_id)
        if mode is not None and mode.calibration_collection_id:
            fitted_in[item.sample_file_id].append(mode.ionization_mode_id)
    return {
        sample_file_id: (
            records.get(sample_file_id),
            modes[0] if len(modes := fitted_in[sample_file_id]) == 1 else None,
        )
        for sample_file_id in sample_file_ids
    }


class SourceJudge:
    """Which of a file's neighbours may lend it a calibration in the step: a
    source (``tof_calibration_transfer.is_transfer_source``) that is on target
    itself (:func:`on_target`), fitted by this node from its mode's
    collection, and with its instrument's exponent, as they are now. That is
    what "a transfer reads the new parameters" asks: a neighbour the run has
    not refit yet lends nothing.

    Each neighbour's record is read at the time it is judged; each mode's
    target is prepared once, on first need, as a neighbour may be of a mode
    the selection has no file of.
    """

    def __init__(self, targets: dict[str, "ModeTarget"]):
        self._targets = {mode_id: target.target for mode_id, target in targets.items()}

    async def _target(self, mode_id: str, filename: str) -> dict | None:
        if mode_id not in self._targets:
            self._targets[mode_id] = (await prepare_target(mode_id, filename)).target
        return self._targets[mode_id]

    async def lending(
        self, sources: list[tof_transfer.Source]
    ) -> tuple[list[tof_transfer.Source], dict[str, dict | None]]:
        """The sources that are on target, and every source's record."""
        if not sources:
            return [], {}
        files = await _lender_files([source.sample_file_id for source in sources])
        lending = []
        for source in sources:
            record, mode_id = files.get(source.sample_file_id, (None, None))
            if mode_id is not None and on_target(
                record, await self._target(mode_id, source.filename)
            ):
                lending.append(source)
        return lending, {key: record for key, (record, _) in files.items()}


def transfer_on_target(
    record: dict | None,
    chosen: list[tof_transfer.Source],
    records: dict[str, dict | None],
) -> bool:
    """Whether a file's transferred record is what the step would write now.

    It is when the record names, under ``transfer.sources``, the very files
    the step would take it from now (their ``sample_file_id``, before and
    after, in that order), and was written (``fitted_at``) no earlier than
    each of their records. The same sources give the same parameters: their
    weights follow from the files' times, and the raw index offsets from the
    files' own axes. A source refit since the transfer, as a refit of the
    instrument puts it on target, makes the transfer one to do again. A
    source whose record does not say when it was written is older than any
    record that does.
    """
    if not tof_transfer.is_transferred_record(record):
        return False
    lent = (record.get("transfer") or {}).get("sources")
    if not isinstance(lent, list):
        return False
    named = [
        source.get("sample_file_id") if isinstance(source, dict) else None
        for source in lent
    ]
    if named != [source.sample_file_id for source in chosen]:
        return False
    made = acquisition_axis.fitted_at(record)
    if made is None:
        return False
    for source in chosen:
        lender = records.get(source.sample_file_id)
        fitted = (
            acquisition_axis.fitted_at(lender) if isinstance(lender, dict) else None
        )
        if fitted is not None and fitted > made:
            return False
    return True


@dataclass
class TransferPlan:
    """What the step would do for a file."""

    #: :data:`TO_TRANSFER`, :data:`ON_TARGET`, or why the file is left
    outcome: str
    #: The files it would take the calibration from, before and after it
    sources: tuple = ()
    #: The record it would apply, when the raw axes were read
    record: dict | None = None


async def _raw_offsets(
    sample_file, sources: list[tof_transfer.Source]
) -> dict[str, int] | str:
    """The raw index offset of the file, under ``""``, and of each source,
    as ``plan_transfer`` reads them; or why one cannot be read.

    The reason names the read's error type when the read raised (a damaged
    ``.h5``), and otherwise what ``raw_index_offset`` returns None for: no
    Tofwerk ``.h5``, or a stored axis longer than the raw one. It is a count's
    key in the report, so it holds no file's name nor the error's text, which
    the log has.
    """
    offsets = {}
    for key, filename in [("", sample_file.filename)] + [
        (source.sample_file_id, source.filename) for source in sources
    ]:
        whose = "its" if key == "" else "a lending file's"
        try:
            offset = await asyncio.to_thread(tof_transfer.raw_index_offset, filename)
        except Exception as error:  # noqa: BLE001 - a reason, not the run's error
            runtime.logger.info(
                f"Cannot read the raw TOF axis of '{filename}' for a calibration "
                f"transfer: {error!r}"
            )
            return (
                f"{whose} raw TOF axis cannot be read (the read raised "
                f"{type(error).__name__})"
            )
        if offset is None:
            return (
                f"{whose} raw TOF axis cannot be read (no Tofwerk .h5, or a stored "
                "axis longer than the raw one)"
            )
        offsets[key] = offset
    return offsets


async def plan_step_transfer(
    sample_file, judge: SourceJudge, read_offsets: bool
) -> TransferPlan:
    """The transfer the step would apply to a file now, read-only.

    The transfer's own pieces (``tof_calibration_transfer``): the record it
    may replace (``transfer_replaces``), the files within the window that
    are sources (``candidate_sources``), the nearest before and after
    (``nearest_sources``) and the record they give (``transferred_record``),
    with only the sources that are on target (:class:`SourceJudge`) taken.
    ``plan_transfer`` takes any source, as ingest does.

    :param sample_file: The file's row.
    :param read_offsets: Read the raw axes and work out the record; without,
        the plan stops at the sources (a run's selection, which reads only
        the database).
    """
    refused = transfer_replaces(sample_file.mz_calibration)
    if refused is not None:
        return TransferPlan(CANNOT_TAKE + refused)
    if sample_file.polarity not in ("+", "-"):
        return TransferPlan(
            CANNOT_TAKE + "its scans are of both polarities, and a transfer is of one"
        )
    window_s = float(calibration_config.TOF_TRANSFER_WINDOW_S)
    candidates = await tof_transfer.candidate_sources(sample_file, window_s)
    if not candidates:
        return TransferPlan(NO_NEIGHBOUR)
    lending, records = await judge.lending(candidates)
    if not lending:
        return TransferPlan(NEIGHBOURS_OFF_TARGET)
    centre = tof_transfer.centre_time(sample_file.datetime_utc, sample_file.length)
    before, after = tof_transfer.nearest_sources(centre, lending, window_s)
    chosen = [source for source in (before, after) if source is not None]
    if transfer_on_target(sample_file.mz_calibration, chosen, records):
        return TransferPlan(ON_TARGET, tuple(chosen))
    if not read_offsets:
        return TransferPlan(TO_TRANSFER, tuple(chosen))
    offsets = await _raw_offsets(sample_file, chosen)
    if isinstance(offsets, str):
        return TransferPlan(CANNOT_TAKE + offsets, tuple(chosen))
    return TransferPlan(
        TO_TRANSFER,
        tuple(chosen),
        tof_transfer.transferred_record(centre, before, after, offsets, window_s),
    )


def _transfer_modes(candidate: Candidate) -> tuple[str | None, str]:
    """The file's mode id, where it has one sample, and its modes' names."""
    names = sorted({str(sample["mode_name"]) for sample in candidate.samples})
    mode_id = candidate.samples[0]["mode_id"] if len(candidate.samples) == 1 else None
    return mode_id, ", ".join(names)


def _transfer_entry(candidate: Candidate, outcome: str | None = None) -> dict:
    """A dry run's line for a file of the step."""
    entry = {
        "sample_file_id": candidate.sample_file_id,
        "acquired": candidate.acquired.isoformat(),
        "step": TRANSFER_STEP,
        "mode": _transfer_modes(candidate)[1],
        "old": record_status(candidate.record),
    }
    if outcome is not None:
        entry["outcome"] = outcome
    return entry


async def choose_transfers(
    candidates: list[Candidate],
    judge: SourceJudge,
    ledger: Ledger,
    still_open: dict,
    config: Config,
    report: "Report",
) -> list[Candidate]:
    """The files of the step that have a transfer to take, newest first.

    Every other is counted under why it is left, read from the database
    alone: so a file already on target takes no turn in the batches, nor a
    gap, and a second run over an instrument done does nothing. A file the
    ledger last rolled back is left until a retry, as a refit is.
    """
    rolled_back = set() if config.retry else ledger.rolled_back()
    chosen = []
    for candidate in candidates:
        sample_file_id = candidate.sample_file_id
        if candidate.instrument_function_id is None:
            outcome = CANNOT_TAKE + "a blank, with no instrument functions"
        elif sample_file_id in still_open:
            outcome = "an apply left open"
        elif being_processed(candidate.processing_status, candidate.processing_updated):
            outcome = BEING_PROCESSED
        elif sample_file_id in rolled_back:
            outcome = ROLLED_BACK
        else:
            try:
                stored = await _file_state(sample_file_id)
                outcome = (
                    "gone"
                    if stored is None
                    else (await plan_step_transfer(stored, judge, False)).outcome
                )
            except Exception:  # noqa: BLE001 - one file's failure
                runtime.logger.opt(exception=True).info(
                    f"Planning the transfer to {candidate.filename} raised"
                )
                outcome = "error"
        if outcome == TO_TRANSFER:
            chosen.append(candidate)
            continue
        report.transfer[outcome] += 1
        if not ledger.writable:
            report.files.append(_transfer_entry(candidate, outcome))
    return chosen


async def run_transfer(
    candidate: Candidate, judge: SourceJudge, ledger: Ledger, batch: int, edges
) -> Outcome:
    """Apply the step's transfer to one file, with the ledger written first.

    The file is read again at its turn and planned again in full: what it
    holds then is what the ledger records as before. The record is applied
    as ``calibration_mz_transfer`` applies one (``calibration_mz_apply`` with
    ``transferred``): the axes recomputed from the TOF index, the ``.props``
    written, the samples' matches removed and the other batches set to
    ``rematch``. The ledger's events are a refit's, with the ``step`` and the
    sources and their time gaps (``transfer``): :func:`rollback_file` and
    :func:`close_open_apply` read them as they read a refit's.
    """
    sample_file_id, filename = candidate.sample_file_id, candidate.filename
    stored = await _file_state(sample_file_id)
    if stored is None:
        return Outcome("gone")
    if being_processed(stored.processing_status, stored.processing_updated_utc):
        return Outcome(BEING_PROCESSED)
    plan = await plan_step_transfer(stored, judge, read_offsets=True)
    if plan.record is None:
        return Outcome(plan.outcome)
    record = plan.record
    mode_id, mode = _transfer_modes(candidate)
    base = {
        "sample_file_id": sample_file_id,
        "acquired": candidate.acquired,
        "step": TRANSFER_STEP,
        "mode_id": mode_id,
        "mode": mode,
        "batch": batch,
    }
    old_record = copy.deepcopy(stored.mz_calibration)
    props = await asyncio.to_thread(_props_before, filename)
    restore, kept = await asyncio.to_thread(
        restore_plan, filename, props.get("mz_calibration")
    )
    if kept:
        restore["snapshot"] = _snapshot_path(ledger, sample_file_id)
        await asyncio.to_thread(
            write_snapshot, ledger.directory, restore["snapshot"], kept
        )
    before = {
        "record": old_record,
        "range": copy.deepcopy(stored.range),
        "props": props,
        "processing": _processing_before(stored),
    }
    axis, n_samples = await asyncio.to_thread(
        old_axis, filename, props.get("mz_calibration"), restore["offset"]
    )
    batches = await _other_batches(sample_file_id)
    apply = ledger.write(
        {
            "event": "apply",
            **base,
            "before": before,
            "restore": restore,
            "old": _compact(old_record),
            "new": _compact(record),
            "transfer": copy.deepcopy(record["transfer"]),
            "bands": axis_change(axis, record, n_samples, edges) if axis else [],
            "batches": list(batches),
            "recalibrate": sorted(
                b for b, status in batches.items() if status == "recalibrate"
            ),
            "assignment_runs": await _assignment_runs(sample_file_id),
        }
    )
    error = None
    try:
        await calibration_mz_apply(
            fit=copy.deepcopy(record),
            filename=filename,
            transferred=True,
            independent_transaction=False,
            process_id=gen_id(8),
        )
    except Exception as raised:  # noqa: BLE001 - closed below, as a refit's
        runtime.logger.opt(exception=True).info(f"Transferring to {filename} raised")
        error = f"{type(raised).__name__}: {raised}"
    stored = await _file_state(sample_file_id)
    now = stored.mz_calibration if stored is not None else None
    done = f"transferred from {_from(len(plan.sources))}"
    if error is None and _same_fit(now, apply["new"]):
        ledger.write(
            {
                "event": "applied",
                **base,
                "apply_seq": apply["seq"],
                "status": record_status(now),
                "verified": bool(now.get("verified")),
            }
        )
        return Outcome(done)
    error = error or "the transferred record is not the file's after the apply"
    ledger.write({"event": "error", **base, "apply_incomplete": True, "error": error})
    # Closed now, as a refit's: put back when its record did not land,
    # finished when it did
    if await _close_now(apply, ledger) == "applied":
        return Outcome(done, {"error": error})
    return Outcome("error", {"error": error})


async def _run_transfer_one(candidate, judge, ledger, batch, config) -> Outcome:
    try:
        return await run_transfer(candidate, judge, ledger, batch, config.band_edges)
    except Exception as error:  # noqa: BLE001 - one file's failure
        runtime.logger.opt(exception=True).info(
            f"Transferring a calibration to {candidate.filename} raised"
        )
        ledger.write(
            {
                "event": "error",
                "sample_file_id": candidate.sample_file_id,
                "step": TRANSFER_STEP,
                "batch": batch,
                "error": f"{type(error).__name__}: {error}",
                "apply_incomplete": ledger.open_apply(candidate.sample_file_id)
                is not None,
            }
        )
        return Outcome("error")


async def dry_transfer(
    candidate: Candidate, judge: SourceJudge, config: Config, report: "Report"
) -> Outcome:
    """What a run's turn would do for a file of the step, read-only: the
    transfer planned in full, and how far it would move the axis."""
    entry = _transfer_entry(candidate)
    try:
        stored = await _file_state(candidate.sample_file_id)
        plan = (
            TransferPlan("gone")
            if stored is None
            else await plan_step_transfer(stored, judge, read_offsets=True)
        )
        if plan.record is not None:
            entry["new"] = {"mode": plan.record["mode"], "par": plan.record["par"]}
            entry["sources"] = [
                {key: source[key] for key in ("sample_file_id", "gap_s", "weight")}
                for source in plan.record["transfer"]["sources"]
            ]
            props_record = (
                await asyncio.to_thread(m_io.read_props, candidate.filename)
            ).get("mz_calibration")
            restore, _ = await asyncio.to_thread(
                restore_plan, candidate.filename, props_record
            )
            axis, n_samples = await asyncio.to_thread(
                old_axis, candidate.filename, props_record, restore["offset"]
            )
            entry["bands"] = (
                axis_change(axis, plan.record, n_samples, config.band_edges)
                if axis
                else []
            )
            entry["assignment_runs"] = len(
                await _assignment_runs(candidate.sample_file_id)
            )
    except Exception as error:  # noqa: BLE001 - one file's failure
        entry["outcome"] = "error"
        entry["error"] = type(error).__name__
        report.files.append(entry)
        return Outcome("error")
    if plan.record is None:
        entry["outcome"] = plan.outcome
        report.files.append(entry)
        return Outcome(plan.outcome)
    for band in entry["bands"]:
        report.transfer_bands[band["band"]].append(band["median"])
    report.assignment_runs += entry["assignment_runs"]
    entry["outcome"] = f"would transfer from {_from(len(plan.sources))}"
    report.files.append(entry)
    return Outcome(entry["outcome"])


# --- The runs ---


@dataclass
class Report:
    action: str
    instrument: str
    #: The refit's outcomes, by file
    counts: Counter = field(default_factory=Counter)
    #: The transfer step's outcomes, by file of a mode without calibrants
    transfer: Counter = field(default_factory=Counter)
    #: The fittable files of the selection still to refit, which hold the
    #: transfer step back; in a dry run, those a run refits first
    transfer_waits_for: int = 0
    files: list = field(default_factory=list)
    #: Per band: each refit file's median change
    bands: dict = field(default_factory=lambda: defaultdict(list))
    #: Per band: each transferred file's median change
    transfer_bands: dict = field(default_factory=lambda: defaultdict(list))
    assignment_runs: int = 0
    #: How the applies an earlier run left open were closed
    reconciled: Counter = field(default_factory=Counter)
    #: A dry run's files a run would apply a fit to, by where the fit's
    #: record would keep the acquisition axis from (``acquisition_axis.
    #: resolve``)
    acquisition: Counter = field(default_factory=Counter)
    settle: dict | None = None
    batches: list = field(default_factory=list)
    #: A dry run's refit files whose stored ``ok`` record today's bar flags
    #: (:func:`ok_record_issues`), by the issue: the records that no longer
    #: hold back a fit with that issue. A file flagged for two counts under
    #: both.
    ok_flagged: Counter = field(default_factory=Counter)
    #: How many files :attr:`ok_flagged` counts, each once
    ok_flagged_files: int = 0
    #: A dry run's refit files whose stored ``ok`` record's block cannot be
    #: judged (:data:`UNJUDGED`): any issue of a fit is held against them
    ok_unjudged: int = 0
    #: A dry run's files it would apply a fit to, and the mode of each
    would_refit: dict = field(default_factory=dict)
    #: A dry run's batches at ``recalibrate`` that hold one of them, and what
    #: a run would do to them (:func:`dry_pending`)
    recalibrate: dict | None = None

    def count_ok_record(self, old_issues: list[dict]) -> None:
        """Count a file's stored ``ok`` record by what today's bar finds in
        it (:func:`ok_record_issues`)."""
        codes = list(dict.fromkeys(issue["code"] for issue in old_issues))
        if UNJUDGED.intersection(codes):
            self.ok_unjudged += 1
        elif codes:
            self.ok_flagged_files += 1
            self.ok_flagged.update(codes)

    def as_dict(self) -> dict:
        return {
            "action": self.action,
            "instrument": self.instrument,
            "counts": dict(self.counts),
            "transfer": {
                "counts": dict(self.transfer),
                "waits_for": self.transfer_waits_for,
                "bands": {
                    band: audit.spread(values)
                    for band, values in self.transfer_bands.items()
                },
            },
            "bands": {
                band: audit.spread(values) for band, values in self.bands.items()
            },
            "assignment_runs": self.assignment_runs,
            "reconciled": dict(self.reconciled),
            "acquisition": dict(self.acquisition),
            "ok_flagged": {
                "files": self.ok_flagged_files,
                "issues": dict(self.ok_flagged),
                "unjudged": self.ok_unjudged,
            },
            "settle": self.settle,
            "recalibrate": self.recalibrate,
            "batches": self.batches,
            "files": self.files,
        }


async def _targets(candidates: list[Candidate], config: Config) -> dict:
    """Each fittable mode's target, prepared once."""
    targets: dict[str, ModeTarget] = {}
    for candidate in candidates:
        mode_id = candidate.mode_id
        if mode_id is None or mode_id in targets:
            continue
        targets[mode_id] = await prepare_target(mode_id, candidate.filename)
    if config.mode is not None:
        targets = {
            mode_id: target
            for mode_id, target in targets.items()
            if target.mode.ionization_mode_name == config.mode
        }
    return targets


def _why_not_fitted(candidate: Candidate) -> str | None:
    """Why ingest would not calibrate the file, if it would not."""
    if not candidate.samples:
        return "no sample"
    if len(candidate.calibrating) > 1:
        return "more than one sample to calibrate"
    if candidate.instrument_function_id is None:
        return "a blank: no instrument functions"
    return None


def _refit_ready(filename: str) -> str | None:
    """Why the file's stores cannot be refitted, if they cannot."""
    path = m_name.parse_path_from_item_filename(filename)
    if not os.path.isdir(path):
        return "no directory"
    if not os.path.isfile(os.path.join(path, ".props")):
        return "no .props"
    if not os.path.isdir(os.path.join(path, "peak_timeseries.zarr")):
        return "no peak store"
    if not any(var.startswith("sum_signal") for var in m_io.get_file_data_vars(path)):
        return "no sum signal"
    return None


async def run_runner(config: Config) -> Report:
    """A dry run or a run over the instrument's files, the refit and then the
    transfer step; a run holds the ledger's directory (:func:`hold_ledger`) from before it reads the ledger
    until it ends."""
    if config.action != RUN:
        return await _run_files(config, writable=False)
    with hold_ledger(config.ledger_dir, config.action):
        return await _run_files(config, writable=True)


async def _run_files(config: Config, writable: bool) -> Report:
    ledger = Ledger(config.ledger_dir, writable=writable)
    report = Report(action=config.action, instrument=config.instrument)
    log = runtime.logger.info

    if writable and ledger.stop_requested():
        runtime.logger.warning(
            f"The file {STOP_FILE} is in {config.ledger_dir}: this run will "
            "match what an earlier one left and stop before its first file. "
            f"Remove {STOP_FILE} and start it again to refit."
        )
    if writable:
        # What a stopped run left goes first: its open applies closed, then
        # what it left unmatched matched
        report.reconciled = await reconcile(ledger)
        report.settle = await settle(config, ledger)

    candidates = await select_candidates(config)
    targets = await _targets(candidates, config)
    target_of = {mode_id: t.target for mode_id, t in targets.items()}
    settled = set() if config.retry else ledger.settled(target_of.get)
    still_open = ledger.open_applies()
    log(
        f"TOF re-calibration of {config.instrument} ({config.action}): "
        f"{len(candidates)} TOF file(s)"
        + (
            f", acquired {config.first_day} to {config.last_day}"
            if config.first_day or config.last_day
            else ""
        )
        + f"; ledger {ledger.path}."
    )
    held = {
        target["fixed_p3"]
        for target in target_of.values()
        if target is not None and "fixed_p3" in target
    }
    for fixed_p3 in held:
        log(f"  The instrument's exponent is fixed: every fit holds p3 = {fixed_p3}.")

    queue: list[tuple[Candidate, ModeTarget]] = []
    transfers: list[Candidate] = []
    for candidate in candidates:
        if candidate.samples and not candidate.calibrating:
            # The transfer step's, of the mode asked for
            if config.mode is None or any(
                sample["mode_name"] == config.mode for sample in candidate.samples
            ):
                transfers.append(candidate)
            continue
        why = _why_not_fitted(candidate)
        mode_id = candidate.mode_id
        if why is None and mode_id not in targets:
            # Another mode than the one asked for
            continue
        if why is None and targets[mode_id].target is None:
            why = "the mode's collection offers no isotopes"
        if why is not None:
            report.counts[f"not fitted by ingest: {why}"] += 1
            continue
        target = targets[mode_id]
        if candidate.sample_file_id in still_open:
            # One the run could not close: the log and the ledger say why
            report.counts["an apply left open"] += 1
            continue
        if being_processed(candidate.processing_status, candidate.processing_updated):
            report.counts[BEING_PROCESSED] += 1
            continue
        if on_target(candidate.record, target.target):
            report.counts["on target already"] += 1
            continue
        if candidate.sample_file_id in settled:
            report.counts["in the ledger already"] += 1
            continue
        # Before the batches, so a file with nothing to refit takes no turn
        # in them, nor a gap
        if (
            why := await asyncio.to_thread(_refit_ready, candidate.filename)
        ) is not None:
            report.counts[f"not refit-ready: {why}"] += 1
            if writable:
                ledger.write(
                    {
                        "event": "skipped",
                        "sample_file_id": candidate.sample_file_id,
                        "mode_id": target.mode.ionization_mode_id,
                        "target": target.target,
                        "reason": f"not refit-ready: {why}",
                    }
                )
            else:
                report.files.append(
                    {
                        "sample_file_id": candidate.sample_file_id,
                        "outcome": f"not refit-ready: {why}",
                    }
                )
            continue
        queue.append((candidate, target))
    if config.limit:
        report.counts["left for a later run"] += max(0, len(queue) - config.limit)
        queue = queue[: config.limit]
    log(
        f"  {len(queue)} file(s) to {'refit' if writable else 'read'}; "
        f"{len(transfers)} in modes without calibrants, for the transfer step "
        "once the refit is done."
    )

    async def refit(job, batch):
        candidate, target = job
        if writable:
            return await _run_one(candidate, target, ledger, batch, config)
        return await _dry_one(candidate, target, config, report)

    batch = ledger.next_batch() if writable else 1
    taken, batch, stopped = await _paced(
        config, ledger, report, queue, refit, report.counts, batch, gap_first=False
    )

    # The transfer step reads the refit's parameters, so it waits for every
    # file of the selection the refit is still to do: one it did not reach
    # (a STOP always leaves one), one a limit left, one that raised, one whose
    # apply is still open. Not one the ingest is processing, which the ingest
    # calibrates.
    report.transfer_waits_for = (
        (len(queue) - taken if writable else len(queue))
        + report.counts.get("left for a later run", 0)
        + report.counts.get("an apply left open", 0)
        + (report.counts.get("error", 0) if writable else 0)
    )
    if transfers and writable and report.transfer_waits_for:
        report.transfer[WAITING] += len(transfers)
    elif transfers and not stopped:
        log(
            f"  The transfer step: {len(transfers)} file(s) in modes without calibrants."
        )
        judge = SourceJudge(targets)
        chosen = await choose_transfers(
            transfers, judge, ledger, still_open, config, report
        )
        if config.limit:
            room = max(0, config.limit - len(queue))
            report.transfer["left for a later run"] += max(0, len(chosen) - room)
            chosen = chosen[:room]

        async def lend(candidate, batch):
            if writable:
                return await _run_transfer_one(candidate, judge, ledger, batch, config)
            return await dry_transfer(candidate, judge, config, report)

        await _paced(
            config,
            ledger,
            report,
            chosen,
            lend,
            report.transfer,
            batch,
            gap_first=bool(queue),
        )

    if not writable:
        report.recalibrate = await dry_pending(ledger, report.would_refit)
    if writable:
        applies = [
            event
            for event in ledger.events
            if event.get("event") == "apply" and event.get("batch") in report.batches
        ]
        # One at a time from the file, so the run's applies are never all
        # held whole at once
        for event in ledger.read_back(applies):
            report.assignment_runs += len(event.get("assignment_runs") or [])
            bands = (
                report.transfer_bands
                if event.get("step") == TRANSFER_STEP
                else report.bands
            )
            for band in event.get("bands") or []:
                bands[band["band"]].append(band["median"])
    return report


async def _paced(
    config: Config,
    ledger: Ledger,
    report: Report,
    jobs: list,
    turn: Callable,
    counts: Counter,
    batch: int,
    gap_first: bool,
) -> tuple[int, int, bool]:
    """Take each job's turn in batches of ``TOF_RECAL_BATCH``, with the gap
    between them, the backlog guard and ``STOP`` before each file, and in a
    run the batch settled (:func:`settle`) as it ends.

    :param turn: A job's turn, of the job and its batch number; its outcome
        is counted in ``counts``.
    :param gap_first: Whether a gap comes before the first batch too: one
        after the batches of the refit.
    :return: How many jobs took their turn, the next batch number, and
        whether a ``STOP`` ended it.
    """
    writable = ledger.writable
    taken, stopped = 0, False
    for start in range(0, len(jobs), config.batch_size):
        chunk = jobs[start : start + config.batch_size]
        if (start or gap_first) and writable and not await pause(config.gap_s, ledger):
            stopped = True
            break
        in_batch = 0
        for job in chunk:
            if ledger.stop_requested() or not await hold_for_backlog(config, ledger):
                stopped = True
                break
            in_batch += 1
            outcome = await turn(job, batch)
            counts[outcome.kind] += 1
        taken += in_batch
        if writable:
            report.batches.append(batch)
            settled_now = await settle(config, ledger)
            report.settle = _merge_settle(report.settle, settled_now)
            runtime.logger.info(
                f"  batch {batch}: {in_batch} file(s); "
                + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
            )
            batch += 1
        if stopped:
            break
    if stopped:
        report.counts["stopped"] += 1
    return taken, batch, stopped


def _merge_settle(total: dict | None, more: dict) -> dict:
    merged = dict(total or {})
    for key, value in more.items():
        if key in ("left_at_rematch", "left_at_recalibrate"):
            merged[key] = value
        else:
            merged[key] = merged.get(key, 0) + value
    return merged


async def _run_one(candidate, target, ledger, batch, config) -> Outcome:
    try:
        return await run_file(candidate, target, ledger, batch, config.band_edges)
    except Exception as error:  # noqa: BLE001 - one file's failure
        runtime.logger.opt(exception=True).info(
            f"Re-calibrating {candidate.filename} raised"
        )
        ledger.write(
            {
                "event": "error",
                "sample_file_id": candidate.sample_file_id,
                "mode_id": target.mode.ionization_mode_id,
                "batch": batch,
                "error": f"{type(error).__name__}: {error}",
                "apply_incomplete": ledger.open_apply(candidate.sample_file_id)
                is not None,
            }
        )
        return Outcome("error")


async def _acquisition_source(candidate: Candidate, result: DryFit) -> str:
    """Where the record a run would write keeps the acquisition axis from:
    what the apply would stamp (``acquisition_axis.resolve``), read now."""
    state = await _file_state(candidate.sample_file_id)
    record = state.mz_calibration if state is not None else None
    fit = {**result.fit, "quality": result.quality}
    resolved = await asyncio.to_thread(
        acquisition_axis.resolve,
        candidate.filename,
        record,
        fit,
        not previous_fit_moved_the_axis(record),
    )
    return resolved.source


async def _dry_one(candidate, target, config, report) -> Outcome:
    # The record whole, as a run reads it at the file's turn: the selection
    # holds only its summary, which a fit cannot be weighed against
    stored = await _file_state(candidate.sample_file_id)
    record = stored.mz_calibration if stored is not None else None
    entry = {
        "sample_file_id": candidate.sample_file_id,
        "acquired": candidate.acquired.isoformat(),
        "mode": target.mode.ionization_mode_name,
        "old": record_status(record),
    }
    if stored is None:
        entry["outcome"] = "gone"
        report.files.append(entry)
        return Outcome("gone")
    try:
        result = await dry_fit(candidate, target)
    except Exception as error:  # noqa: BLE001 - one file's failure
        entry["outcome"] = "error"
        entry["error"] = type(error).__name__
        report.files.append(entry)
        return Outcome("error")
    if result.fit is None:
        entry["outcome"] = "would fail"
        entry["reason"] = result.reason
        report.files.append(entry)
        return Outcome("would fail")
    new_status = "poor" if result.issues else "ok"
    entry["new"] = {"mode": result.fit["mode"], "par": result.fit["par"]}
    entry["attempts"] = result.attempts
    held, old_issues = weigh_against_record(
        result.issues, result.quality, record, candidate.filename
    )
    if record_status(record) == "ok":
        entry["old_issues"] = [issue["code"] for issue in old_issues]
        report.count_ok_record(old_issues)
    if held:
        entry["outcome"] = "would keep its ok record"
        entry["issues"] = [issue["code"] for issue in result.issues]
        entry["held_by"] = [issue["code"] for issue in held]
        report.files.append(entry)
        return Outcome(entry["outcome"])
    props_record = (await asyncio.to_thread(m_io.read_props, candidate.filename)).get(
        "mz_calibration"
    )
    plan, _ = await asyncio.to_thread(restore_plan, candidate.filename, props_record)
    axis, n_samples = await asyncio.to_thread(
        old_axis, candidate.filename, props_record, plan["offset"]
    )
    entry["bands"] = (
        axis_change(axis, result.fit, n_samples, config.band_edges) if axis else []
    )
    for band in entry["bands"]:
        report.bands[band["band"]].append(band["median"])
    entry["outcome"] = f"would apply {new_status}"
    report.would_refit[candidate.sample_file_id] = target.mode.ionization_mode_id
    entry["acquisition"] = await _acquisition_source(candidate, result)
    report.acquisition[entry["acquisition"]] += 1
    entry["assignment_runs"] = len(await _assignment_runs(candidate.sample_file_id))
    report.assignment_runs += entry["assignment_runs"]
    report.files.append(entry)
    return Outcome(entry["outcome"])


async def run_rollback(config: Config) -> Report:
    """A rollback, holding the ledger's directory as a run does."""
    with hold_ledger(config.ledger_dir, config.action):
        return await _roll_back(config)


async def _roll_back(config: Config) -> Report:
    ledger = Ledger(config.ledger_dir, writable=True)
    report = Report(action=ROLLBACK, instrument=config.instrument)
    # A file a run left half-applied is closed first, so the last completed
    # apply of each file is the one to undo
    report.reconciled = await reconcile(ledger)
    events = rollback_events(ledger, config.rollback)
    runtime.logger.info(
        f"Rolling back {len(events)} file(s) of {config.instrument} from {ledger.path}."
    )
    for event in events:
        try:
            outcome = await rollback_file(event, ledger)
        except Exception as error:  # noqa: BLE001 - one file's failure
            runtime.logger.opt(exception=True).info(
                f"Rolling back {event['sample_file_id']} raised"
            )
            ledger.write(
                {
                    "event": "error",
                    "sample_file_id": event["sample_file_id"],
                    "rollback_of": event["seq"],
                    "error": f"{type(error).__name__}: {error}",
                }
            )
            outcome = Outcome("error")
        report.counts[outcome.kind] += 1
    report.settle = await settle(config, ledger)
    return report


def _log_bands(title: str, bands: dict) -> None:
    if not bands:
        return
    runtime.logger.info(f"{title}, ppm: median of the files' medians [IQR], files")
    indent = " " * (len(title) - len(title.lstrip()) + 2)
    for band, values in bands.items():
        stats = audit.spread(values)
        if stats:
            runtime.logger.info(
                f"{indent}{band:>9}: {stats['median']:+.2f} "
                f"[{stats['q25']:+.2f}, {stats['q75']:+.2f}], {stats['n']}"
            )


def _waiting_names(batches: list[dict]) -> str:
    """The batches left at ``recalibrate``, each with how many of its files
    the pass re-fitted, as the summary names them."""
    return ", ".join(
        f"{batch['sample_batch_id']} ({batch['refitted']} of {batch['files']} files)"
        for batch in batches
    )


def log_report(report: Report) -> None:
    log = runtime.logger.info
    log("=" * 80)
    log(f"TOF RE-CALIBRATION ({report.action.upper()}) of {report.instrument}")
    for kind, count in sorted(report.reconciled.items()):
        log(f"  an apply an earlier run left open, now {kind}: {count}")
    for kind, count in sorted(report.counts.items()):
        log(f"  {kind}: {count}")
    if report.action != ROLLBACK:
        log(
            f"  peak-assignment runs on the files, left as they are: "
            f"{report.assignment_runs}"
        )
    for source, count in sorted(report.acquisition.items()):
        log(f"  would keep the acquisition axis from {source}: {count}")
    if report.ok_flagged_files:
        log(
            f"  stored ok records today's quality bar flags: "
            f"{report.ok_flagged_files}; a fit with the same issue replaces one"
        )
        for code, count in sorted(report.ok_flagged.items()):
            log(f"    {code}: {count}")
    if report.ok_unjudged:
        log(
            f"  stored ok records whose quality cannot be judged: "
            f"{report.ok_unjudged}; any issue of a fit keeps one"
        )
    _log_bands("  Axis change per band", report.bands)
    if report.recalibrate is not None:
        leave = report.recalibrate["would_leave"]
        log(
            f"  analysis batches at recalibrate holding a file it would refit: "
            f"{report.recalibrate['batches']}; a run would satisfy "
            f"{report.recalibrate['would_satisfy']} and leave {len(leave)}"
            + (f": {_waiting_names(leave)}" if leave else "")
        )
    if report.action != ROLLBACK and (report.transfer or report.transfer_waits_for):
        log("  The transfer step, files in modes without calibrants:")
        for kind, count in sorted(report.transfer.items()):
            log(f"    {kind}: {count}")
        if report.transfer_waits_for and report.action == RUN:
            log(
                f"    held back: {report.transfer_waits_for} fittable file(s) of "
                "the selection are still to refit; a run transfers once they "
                "are on target"
            )
        elif report.transfer_waits_for:
            log(
                f"    planned on the neighbours as they are now: a run "
                f"transfers once the {report.transfer_waits_for} fittable "
                "file(s) to refit are on target"
            )
        _log_bands("    Axis change per band", report.transfer_bands)
    if report.settle:
        left = report.settle.get("left_at_rematch") or []
        log(
            f"  Matched {report.settle.get('samples', 0)} acquisition sample(s) of "
            f"{report.settle.get('files', 0)} file(s); rematched "
            f"{report.settle.get('batches', 0)} batch(es); "
            f"{len(left)} touched batch(es) still at rematch"
            + (f": {', '.join(left)}" if left else "")
        )
        failures = [(report.settle.get(key, 0), what) for key, what in SETTLE_FAILURES]
        if any(count for count, _ in failures):
            for count, what in failures:
                if count:
                    log(f"    {what}: {count}")
            log(
                "    The ledger names them: under failed in its matched and "
                "realigned events, and by the status of its rematched events"
            )
        if "left_at_recalibrate" in report.settle:
            waiting = report.settle["left_at_recalibrate"]
            log(
                f"  Satisfied {report.settle.get('recalibrations_satisfied', 0)} "
                f"pending recalibration(s); {len(waiting)} batch(es) still at "
                "recalibrate hold a file the pass re-fitted"
                + (f": {_waiting_names(waiting)}" if waiting else "")
            )
    log("=" * 80)


async def run() -> None:
    config = read_config()
    await configure_database_engine()
    # Nobody asked for this run in the app, so nobody is told: what the
    # controllers report goes to the rooms of the pages open on it, if any
    with without_audience():
        if config.action == ROLLBACK:
            report = await run_rollback(config)
        else:
            report = await run_runner(config)
    log_report(report)
    if config.as_json:
        await runtime.logger.complete()
        sys.stdout.write(json.dumps(report.as_dict(), default=_json_default) + "\n")
        sys.stdout.flush()


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except LedgerHeld as held:
        # A refusal, not a failure: nothing was read or written
        runtime.logger.error(str(held))
        sys.exit(1)
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
