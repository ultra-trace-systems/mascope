"""
Maintenance script to detect the peaks of a TOF instrument's stored files
again, with a neighbouring file's peak width and shape, where the files' own
are missing or wrong.

Since this release a TOF file takes its instrument function (the width of
its peaks across m/z, and their shape) from a neighbouring file of a mode
with calibrants when its own spectrum cannot carry one
(``api.new.instrument_configs.borrow``, MAS-1667). That changes what a new
file gets. The files stored before it keep what they got: an ambient file
whose own fit failed is stored as a blank, with no instrument function and
no peaks, and one whose fit passed on noise carries a peak list detected
with a width narrower than any ion's. Neither the re-calibration nor a
re-processing repairs them: ``recalibrate_tof`` recomputes m/z axes and
detects nothing, and its transfer step leaves a blank alone; re-processing
never detects a blank's peaks (``redetection_decision``). This brings them
to what ingest gives a file now (MAS-1668):

- **Which files.** The TOF files of one instrument with a sample in one of
  the ionization modes named, newest first. For each the choice ingest makes
  is made from what is stored (:func:`plan_file`): the lender is found as
  ingest finds it (``lender.find_lender``), the nearest file of a mode with
  calibrants within ``TOF_TRANSFER_WINDOW_S``, centre to centre, on either
  side of the file, as a stored file has neighbours after it as well. A file
  is detected again when that choice is the lender's function: it is a blank
  with a lender, or its own width differs from the lender's by more than 1.3
  times (``borrow.choose_instrument_functions``). Every other file is left
  as it is, and counted under why: no lender, its own width agrees, its
  function is already borrowed, an earlier run found no peak in it with the
  same lender's function, or the live ingest is processing it.
- **What a file gets.** Its peaks are detected again with the lender's
  function, on the m/z calibration it has (``mascope_signal.peak
  .compute_peaks``). Once they are detected, before the store is written,
  each sample's TIC is read again, every batch holding one of the file's
  samples is set to ``rematch`` (one waiting on ``recalibrate`` keeps it),
  every match of those samples is removed and the batch's aligned-peak cache
  dropped, as ``rebuild_stale_peak_stores`` does: the new peak list has new
  peak ids. Then the peak store is written. Last, the file gets an
  instrument function row of its own holding the lender's function and the
  record of where it came from, exactly as ingest writes one
  (``borrow.borrowed_record``); a row of its own fit that it had is deleted.
  The samples keep their id, name, batch and workspace. No calibration is
  refitted: the transfer step of ``recalibrate_tof`` takes these files
  afterwards, as they have a function and are no longer blanks.
- **Order and failure.** The row is what says a file is done: a file whose
  function is borrowed is left alone. It is written after the store, so a
  run that stops partway, wherever it stops, leaves a file the next run
  chooses again and does again whole. A file whose detection fails is left
  as it was, named, and the run goes on to the next; the next run tries it
  again. A detection that finds no peak with the lender's function leaves
  the file as it was too: ingest would store such a file as a blank, and
  this does not take a stored peak list away. Such a file is written to the
  file ``no_peaks.tsv`` in the run's directory, with the lender's function,
  and later runs leave it while its lender is the same one. So a second run
  over an instrument already done detects nothing, but the files that failed
  in the first.

**Pacing**, as ``recalibrate_tof``'s: a backlog guard before each file that
holds while the live ingest has more than ``TOF_REDETECT_BACKLOG`` files in
progress, a gap of ``TOF_REDETECT_GAP`` seconds after each file, and a file
``STOP`` in the run's directory that ends the run before the next file. The
directory is ``<filestore>/tof_redetection/<instrument>/``
(``TOF_REDETECT_DIR`` names another). ``STOP`` is removed before the next
run starts: a run started while it is there detects nothing. A run holds an
exclusive lock on the file ``lock`` in that directory and refuses to start
while another holds it. ``TOF_REDETECT_LIMIT`` caps how many files one run
finishes: detected again, or found with no peak. A file that fails, or that
the ingest took up since the run chose it, does not count, so files that
fail every time never keep a limited run from the files after them.

**The dry run** (the default) writes nothing: no row, no store, no batch,
no match, no ``no_peaks.tsv`` (reading a file's summed spectrum may cache
it, as any read of it does). It counts the files per mode
and outcome, and detects the peaks of a few of the files it would detect
again (``TOF_REDETECT_SAMPLE``, 3) without writing them, to say how many
peaks they find and to estimate how long a run takes.

**Once the run is done**, run ``recalibrate_tof`` on the instrument: its
transfer step gives the files a calibration from their neighbours, and
rematches the batches of the files it calibrates. The batches of a file it
does not calibrate stay at ``rematch``: their status icon, **Refresh
matches**, or a dataset's rematch.

**Undoing it.** The pre-script ``pg_dump`` covers the instrument function
rows, the batch statuses, the matches and the TICs. The peak stores are in
the filestore: a file detected again holds the store ingest would write now.

Configuration, all through the environment:

- ``TOF_REDETECT_INSTRUMENT``: the instrument, as files name it. Required.
- ``TOF_REDETECT_MODES``: the ionization modes, by name, comma separated.
  Required.
- ``TOF_REDETECT_ACTION``: ``dry-run`` (default) or ``run``.
- ``TOF_REDETECT_LIMIT``: at most this many files finished this run; 0
  (default) for all.
- ``TOF_REDETECT_GAP`` (2 s), ``TOF_REDETECT_BACKLOG`` (20): the pacing.
- ``TOF_REDETECT_SAMPLE`` (3): the files a dry run detects to estimate the
  time; 0 for none.
- ``TOF_REDETECT_DIR``: the run's directory, for ``STOP``, the lock and
  ``no_peaks.tsv``.

Usage:
    TOF_REDETECT_INSTRUMENT=<name> TOF_REDETECT_MODES=<mode> \\
        mascope prod db script run redetect_tof_borrowed_peaks
    TOF_REDETECT_INSTRUMENT=<name> TOF_REDETECT_MODES=<mode> \\
        TOF_REDETECT_ACTION=run \\
        mascope prod db script run redetect_tof_borrowed_peaks

Date: 2026-12-15
"""

import asyncio
import os
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable

from sqlalchemy import delete, func, select

from mascope_backend.api.new.instrument_configs.borrow import (
    InstrumentFunctions,
    Lender,
    choose_instrument_functions,
)
from mascope_backend.api.new.instrument_configs.lib import (
    parse_instrument_functions,
)
from mascope_backend.api.new.instrument_configs.schemas import (
    CreateInstrumentConfigBody,
    PeakShape,
)
from mascope_backend.db import InstrumentFunction as InstrumentConfig
from mascope_backend.db import (
    IonizationMode,
    SampleFile,
    SampleItem,
    async_session,
    configure_database_engine,
)
from mascope_backend.db.id import gen_id
from mascope_backend.db.scripts.audit_tof_calibration import _env, _number_env
from mascope_backend.db.scripts.rebuild_stale_peak_stores import (
    _queue_rematch,
    _refresh_tic,
    _remove_matches,
    _samples_of,
)
from mascope_backend.db.scripts.recalibrate_tof import (
    LedgerHeld,
    _try_lock,
    being_processed,
    hold_for_backlog,
    pause,
)
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import without_audience
from mascope_file.runtime import runtime as file_runtime


DRY_RUN, RUN = "dry-run", "run"
ACTIONS = (DRY_RUN, RUN)

DEFAULT_GAP_S = 2.0
DEFAULT_BACKLOG = 20
DEFAULT_SAMPLE = 3

#: Where the run's directory goes in the filestore, under the instrument.
DIRECTORY_ROOT = "tof_redetection"
#: The file in the run's directory that ends a run.
STOP_FILE = "STOP"
#: The file in the run's directory a run holds locked.
LOCK_FILE = "lock"
#: The file in the run's directory that names the files a run found no peak
#: in, each with its lender's function.
NO_PEAKS_FILE = "no_peaks.tsv"

#: Why a file is detected again: the choice ingest makes is the lender's.
BLANK_WITH_LENDER = "to detect: a blank, with a neighbour"
WIDTH_DIFFERS = "to detect: its own width differs from its neighbour's"
TO_DETECT = (BLANK_WITH_LENDER, WIDTH_DIFFERS)

#: Why a file is left as it is.
BORROWED = "left: its function is already borrowed"
BLANK_NO_LENDER = "left: a blank, with no neighbour"
NO_LENDER = "left: no neighbour"
WIDTH_AGREES = "left: its own width agrees with its neighbour's"
UNREADABLE = "left: its own function cannot be read"
NO_PEAKS_BEFORE = "left: an earlier run found no peak with this neighbour's function"
BEING_PROCESSED = "left: the ingest is processing it"

#: What a run did to a file it took.
DETECTED = "detected again"
NO_PEAKS = "left: no peak found with its neighbour's function"
FAILED = "failed"


# --- Configuration ---


@dataclass(frozen=True)
class Config:
    action: str
    instrument: str
    modes: tuple[str, ...]
    limit: int
    gap_s: float
    backlog: int
    sample: int
    directory: str


def read_config() -> Config:
    """The script's configuration, from the environment.

    :raises ValueError: On anything that cannot be read.
    """
    instrument = _env("TOF_REDETECT_INSTRUMENT")
    if instrument is None:
        raise ValueError("Set TOF_REDETECT_INSTRUMENT to the instrument.")
    modes = tuple(
        name.strip()
        for name in (_env("TOF_REDETECT_MODES") or "").split(",")
        if name.strip()
    )
    if not modes:
        raise ValueError(
            "Set TOF_REDETECT_MODES to the ionization modes whose files to "
            "detect again, by name, comma separated."
        )
    action = _env("TOF_REDETECT_ACTION") or DRY_RUN
    if action not in ACTIONS:
        raise ValueError(
            f"TOF_REDETECT_ACTION={action!r} is not one of {', '.join(ACTIONS)}."
        )
    return Config(
        action=action,
        instrument=instrument,
        modes=modes,
        limit=_number_env("TOF_REDETECT_LIMIT", 0, int, 0),
        gap_s=_number_env("TOF_REDETECT_GAP", DEFAULT_GAP_S, float, 0.0),
        backlog=_number_env("TOF_REDETECT_BACKLOG", DEFAULT_BACKLOG, int, 0),
        sample=_number_env("TOF_REDETECT_SAMPLE", DEFAULT_SAMPLE, int, 0),
        directory=_env("TOF_REDETECT_DIR")
        or file_runtime.filestore(DIRECTORY_ROOT, instrument),
    )


class Pacer:
    """The run's directory: its ``STOP`` file and its lock.

    ``recalibrate_tof``'s backlog guard and gap ask it whether a ``STOP``
    came (:meth:`stop_requested`), as they ask that script's ledger.
    """

    def __init__(self, directory: str):
        self.directory = directory
        self._lock = None

    def stop_requested(self) -> bool:
        return os.path.exists(os.path.join(self.directory, STOP_FILE))

    def lock(self) -> None:
        """Hold the directory's lock for as long as the process lives.

        :raises LedgerHeld: Another run holds it.
        """
        os.makedirs(self.directory, exist_ok=True)
        handle = open(os.path.join(self.directory, LOCK_FILE), "a+")
        if not _try_lock(handle):
            handle.close()
            raise LedgerHeld(
                f"Another run holds {self.directory}: wait for it to end, or "
                f"end it with the file {STOP_FILE} there."
            )
        self._lock = handle

    def unlock(self) -> None:
        if self._lock is not None:
            self._lock.close()
            self._lock = None


class NoPeaks:
    """The files a run found no peak in with their lender's function: the
    file ``no_peaks.tsv`` in the run's directory, one line per file, its id
    and the lender's ``instrument_function_id`` separated by a tab.

    A file named there is left while its lender is the same function: a
    detection with it would find no peak again. A file whose lender has
    changed since, a new neighbour nearer to it, is detected again.
    """

    def __init__(self, directory: str):
        self.path = os.path.join(directory, NO_PEAKS_FILE)
        self._held: set[tuple[str, str]] = set()
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as handle:
                for line in handle:
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) == 2:
                        self._held.add((parts[0], parts[1]))

    def holds(self, sample_file_id: str, lender: Lender) -> bool:
        return (sample_file_id, lender.instrument_function_id) in self._held

    def add(self, sample_file_id: str, lender: Lender) -> None:
        """Name a file, and keep the line before the next file is taken."""
        key = (sample_file_id, lender.instrument_function_id)
        if key in self._held:
            return
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write("\t".join(key) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self._held.add(key)


def remembered(candidate: "Candidate", plan: "Plan", no_peaks: NoPeaks | None):
    """The plan, or :data:`NO_PEAKS_BEFORE` for a file to detect that an
    earlier run found no peak in with the same lender's function."""
    if (
        no_peaks is not None
        and plan.outcome in TO_DETECT
        and no_peaks.holds(candidate.sample_file_id, plan.lender)
    ):
        return Plan(NO_PEAKS_BEFORE, plan.lender)
    return plan


# --- Which files ---


@dataclass(frozen=True)
class Candidate:
    """A TOF file with a sample in one of the modes named."""

    sample_file_id: str
    filename: str
    instrument: str
    polarity: str | None
    datetime_utc: datetime
    length: float | None
    method_file: str | None
    #: None for a blank: no instrument function, no peaks.
    instrument_function_id: str | None
    #: The modes named that the file's samples are in, by name, sorted.
    modes: tuple[str, ...]
    processing_status: str | None = None
    processing_updated: datetime | None = None

    @property
    def mode_key(self) -> str:
        return ", ".join(self.modes)


async def select_candidates(config: Config) -> list[Candidate]:
    """The instrument's TOF files with a sample in a mode named, newest
    first."""
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    SampleFile.sample_file_id,
                    SampleFile.filename,
                    SampleFile.instrument,
                    SampleFile.polarity,
                    SampleFile.datetime_utc,
                    SampleFile.length,
                    SampleFile.method_file,
                    SampleFile.instrument_function_id,
                    SampleFile.processing_status,
                    SampleFile.processing_updated_utc,
                    IonizationMode.ionization_mode_name,
                )
                .join(
                    SampleItem, SampleItem.sample_file_id == SampleFile.sample_file_id
                )
                .join(
                    IonizationMode,
                    IonizationMode.ionization_mode_id == SampleItem.ionization_mode_id,
                )
                .where(
                    SampleFile.instrument == config.instrument,
                    SampleFile.instrument_type == "tof",
                    IonizationMode.ionization_mode_name.in_(config.modes),
                )
                .order_by(SampleFile.datetime_utc.desc(), SampleFile.filename)
            )
        ).all()
    files: dict[str, dict] = {}
    modes: dict[str, set] = defaultdict(set)
    for row in rows:
        modes[row.sample_file_id].add(row.ionization_mode_name)
        files.setdefault(
            row.sample_file_id,
            {
                "sample_file_id": row.sample_file_id,
                "filename": row.filename,
                "instrument": row.instrument,
                "polarity": row.polarity,
                "datetime_utc": row.datetime_utc,
                "length": row.length,
                "method_file": row.method_file,
                "instrument_function_id": row.instrument_function_id,
                "processing_status": row.processing_status,
                "processing_updated": row.processing_updated_utc,
            },
        )
    return [
        Candidate(**file, modes=tuple(sorted(modes[file_id])))
        for file_id, file in files.items()
    ]


# --- The choice, as ingest makes it ---


@dataclass(frozen=True)
class Plan:
    """What the choice is for one file, and why."""

    outcome: str
    lender: Lender | None = None
    #: The lender's function and the record of it, for a file to detect.
    functions: InstrumentFunctions | None = None


def choose(own_row, lender: Lender | None) -> Plan:
    """The choice ingest makes for a file, from what is stored.

    :param own_row: The file's instrument function row; None for a blank,
        which has none.
    :param lender: The file it may borrow from (``lender.find_lender``).
    """
    if own_row is not None and own_row.borrowed_from is not None:
        return Plan(BORROWED)
    if lender is None:
        return Plan(BLANK_NO_LENDER if own_row is None else NO_LENDER)
    if own_row is None:
        # A blank's own fit failed, or the blank test held it a blank: with a
        # lender, ingest detects it with the lender's function either way
        return Plan(
            BLANK_WITH_LENDER, lender, choose_instrument_functions(None, lender)
        )
    try:
        own = parse_instrument_functions(own_row)
        if own[1] is None:
            raise ValueError("no resolution function")
    except Exception:  # noqa: BLE001 - one file's record
        return Plan(UNREADABLE, lender)
    chosen = choose_instrument_functions(own, lender)
    if chosen.borrowed_from is None:
        return Plan(WIDTH_AGREES, lender)
    return Plan(WIDTH_DIFFERS, lender, chosen)


async def _own_row(instrument_function_id: str | None):
    if instrument_function_id is None:
        return None
    async with async_session() as session:
        return await session.get(InstrumentConfig, instrument_function_id)


async def _find_lender(candidate: Candidate) -> Lender | None:
    from mascope_backend.api.new.instrument_configs.lender import find_lender

    return await find_lender(
        candidate.instrument,
        candidate.polarity,
        candidate.datetime_utc,
        candidate.length,
        exclude_sample_file_id=candidate.sample_file_id,
    )


async def _fresh(candidate: Candidate) -> Candidate | None:
    """The file as it is stored now, or None where it is gone."""
    async with async_session() as session:
        row = await session.get(SampleFile, candidate.sample_file_id)
        if row is None:
            return None
        return Candidate(
            sample_file_id=row.sample_file_id,
            filename=row.filename,
            instrument=row.instrument,
            polarity=row.polarity,
            datetime_utc=row.datetime_utc,
            length=row.length,
            method_file=row.method_file,
            instrument_function_id=row.instrument_function_id,
            modes=candidate.modes,
            processing_status=row.processing_status,
            processing_updated=row.processing_updated_utc,
        )


@dataclass
class Reads:
    """What choosing reads of a file, each a stand-in in the tests."""

    own_row: Callable[[str | None], Awaitable] = _own_row
    find_lender: Callable[[Candidate], Awaitable[Lender | None]] = _find_lender


async def plan_file(candidate: Candidate, reads: Reads | None = None) -> Plan:
    """The choice ingest makes for a stored file, read from the database.

    A file whose function is borrowed is left before a lender is looked for:
    it is done, and a second run over an instrument reads no lender for it.
    """
    reads = reads or Reads()
    if being_processed(candidate.processing_status, candidate.processing_updated):
        return Plan(BEING_PROCESSED)
    own_row = await reads.own_row(candidate.instrument_function_id)
    if own_row is not None and own_row.borrowed_from is not None:
        return Plan(BORROWED)
    return choose(own_row, await reads.find_lender(candidate))


# --- What a file gets ---


async def redetect(candidate: Candidate, plan: Plan, steps: "Steps") -> str:
    """Detect one file's peaks again with its lender's function.

    :return: :data:`DETECTED`, or :data:`NO_PEAKS` where the detection found
        none, which leaves the file as it was.
    :raises Exception: Whatever a step raised. A detection that fails has
        reset nothing.
    """
    sample_file_id, filename = candidate.sample_file_id, candidate.filename
    samples, batches = await steps.samples_of(sample_file_id)

    async def reset() -> None:
        # Once the peaks are detected, before the store is written: the new
        # peak list has new peak ids, which no match made on the old one finds
        await steps.refresh_tic(sample_file_id, filename)
        if batches:
            await steps.queue_rematch(batches)
        if samples:
            await steps.remove_matches(samples)

    if not await steps.detect(filename, plan.functions.detection, reset):
        return NO_PEAKS
    # Last: the row is what says the file is done, so a run that stopped
    # before it leaves the file to the next run
    await steps.store_function(candidate, plan)
    return DETECTED


async def _detect(
    filename: str,
    functions: tuple,
    before_write: Callable[[], Awaitable[None]],
) -> bool:
    """Detect a file's peaks in a thread of its own, await ``before_write``
    on this loop once they are detected, and write the store, as
    ``rebuild_stale_peak_stores`` does; write nothing where none was found.
    """
    from mascope_signal.peak import compute_peaks

    loop = asyncio.get_running_loop()

    def in_loop() -> None:
        asyncio.run_coroutine_threadsafe(before_write(), loop).result()

    return await asyncio.to_thread(
        compute_peaks,
        filename,
        functions,
        before_write=in_loop,
        write_if=lambda found: found > 0,
    )


async def _detect_dry(filename: str, functions: tuple) -> int:
    """Detect a file's peaks and write nothing: how many were found."""
    from mascope_signal.peak import compute_peaks

    found = []

    def count(n: int) -> bool:
        found.append(n)
        return False

    await asyncio.to_thread(compute_peaks, filename, functions, write_if=count)
    return found[0]


def instrument_function_body(
    candidate: Candidate, plan: Plan
) -> CreateInstrumentConfigBody:
    """The row ingest writes for a file that borrows its function
    (``file_converter.api.create_instrument_config_db_record``)."""
    return CreateInstrumentConfigBody(
        instrument=candidate.instrument,
        datetime_utc=candidate.datetime_utc,
        peakshape=PeakShape(**plan.lender.peakshape),
        resolution_function=list(plan.lender.resolution_function),
        method_file=candidate.method_file or "",
        borrowed_from=plan.functions.borrowed_from,
    )


async def _store_function(candidate: Candidate, plan: Plan) -> None:
    """Give the file a row of its own holding the lender's function and the
    record of it, in one transaction: the row, the file's link to it, and
    the deletion of the row of its own fit it had, which no other file
    links to."""
    from mascope_backend.api.new.instruments.registry import instrument_id_for

    body = instrument_function_body(candidate, plan)
    async with async_session() as session:
        sample_file = await session.get(
            SampleFile, candidate.sample_file_id, with_for_update=True
        )
        if sample_file is None:
            raise LookupError(f"{candidate.filename} is gone")
        old = sample_file.instrument_function_id
        row = InstrumentConfig(
            instrument_function_id=gen_id(32),
            **body.model_dump(),
            instrument_id=await instrument_id_for(session, body.instrument),
        )
        session.add(row)
        await session.flush()
        sample_file.instrument_function_id = row.instrument_function_id
        await session.flush()
        if old is not None:
            others = await session.scalar(
                select(func.count()).where(SampleFile.instrument_function_id == old)
            )
            if not others:
                await session.execute(
                    delete(InstrumentConfig).where(
                        InstrumentConfig.instrument_function_id == old
                    )
                )
        await session.commit()


@dataclass
class Steps:
    """What detecting a file again does, each step a stand-in in the tests."""

    #: The samples of a file, and the batches holding them, by its id.
    samples_of: Callable[[str], Awaitable[tuple[list[str], list[str]]]] = _samples_of
    #: Reads a file's samples' TIC again and stores it, by file id and name.
    refresh_tic: Callable[[str, str], Awaitable[int]] = _refresh_tic
    #: Sets batches to rematch and drops their aligned-peak caches.
    queue_rematch: Callable[[list[str]], Awaitable[None]] = _queue_rematch
    #: Removes every match of samples.
    remove_matches: Callable[[list[str]], Awaitable[None]] = _remove_matches
    #: Detects a file's peaks with the functions given, awaits the third
    #: argument once they are detected, and writes the store; returns False,
    #: with nothing awaited or written, where it found no peak.
    detect: Callable[[str, tuple, Callable[[], Awaitable[None]]], Awaitable[bool]] = (
        _detect
    )
    #: Writes the file's instrument function row of the plan.
    store_function: Callable[[Candidate, Plan], Awaitable[None]] = _store_function
    #: Detects a file's peaks without writing them: how many it found.
    detect_dry: Callable[[str, tuple], Awaitable[int]] = _detect_dry


# --- A run ---


@dataclass
class Report:
    action: str
    instrument: str
    #: Per mode, how many files of each outcome.
    counts: dict = field(default_factory=lambda: defaultdict(Counter))
    #: What the run did to the files it took.
    done: Counter = field(default_factory=Counter)
    #: Files that failed, by name.
    failed: list = field(default_factory=list)
    #: Files the run took, and those left for a later run by a limit or STOP.
    taken: int = 0
    #: Files the run finished, which the limit counts: detected again, or
    #: found with no peak.
    finished: int = 0
    left_over: int = 0
    stopped: bool = False
    #: The dry run's detections: (seconds, peaks found) per file.
    sampled: list = field(default_factory=list)


async def plan_all(
    candidates: list[Candidate],
    report: Report,
    reads: Reads | None = None,
    no_peaks: NoPeaks | None = None,
) -> list[tuple[Candidate, Plan]]:
    """The files to detect again, newest first; every file counted per mode
    under its outcome."""
    chosen = []
    for number, candidate in enumerate(candidates, 1):
        try:
            plan = remembered(candidate, await plan_file(candidate, reads), no_peaks)
        except Exception:  # noqa: BLE001 - one file's failure
            runtime.logger.opt(exception=True).info(
                f"  {candidate.filename}: could not be read"
            )
            plan = Plan(FAILED)
            report.failed.append(candidate.filename)
        report.counts[candidate.mode_key][plan.outcome] += 1
        if plan.outcome in TO_DETECT:
            chosen.append((candidate, plan))
        if number % 1000 == 0:
            runtime.logger.info(f"  ... {number} of {len(candidates)} read")
    return chosen


async def dry_run(
    chosen: list[tuple[Candidate, Plan]], config: Config, steps: Steps, report: Report
) -> None:
    """Detect a few of the files without writing them, for the estimate."""
    for candidate, plan in chosen[: config.sample]:
        start = time.monotonic()
        try:
            found = await steps.detect_dry(candidate.filename, plan.functions.detection)
        except Exception:  # noqa: BLE001 - one file's failure
            runtime.logger.opt(exception=True).info(
                f"  {candidate.filename}: its detection failed"
            )
            report.failed.append(candidate.filename)
            continue
        seconds = time.monotonic() - start
        report.sampled.append((seconds, found))
        runtime.logger.info(
            f"  {candidate.sample_file_id}  {candidate.filename}: {found} peaks "
            f"with its neighbour's function, {seconds:.1f} s"
        )


async def run_files(
    chosen: list[tuple[Candidate, Plan]],
    config: Config,
    steps: Steps,
    report: Report,
    pacer: Pacer,
    reads: Reads | None = None,
    fresh: Callable[[Candidate], Awaitable[Candidate | None]] = _fresh,
    sleep=asyncio.sleep,
    no_peaks: NoPeaks | None = None,
) -> None:
    """Detect each chosen file again, one at a time, paced.

    Each file is read again and its choice made again at its turn: the
    ingest, or another run, may have taken it up since it was chosen. A file
    that found no peak is named in ``no_peaks``, which later runs read.
    """
    for index, (candidate, _) in enumerate(chosen):
        if config.limit and report.finished >= config.limit:
            report.left_over = len(chosen) - index
            return
        if pacer.stop_requested() or not await hold_for_backlog(
            config, pacer, sleep=sleep
        ):
            report.stopped = True
            report.left_over = len(chosen) - index
            return
        report.taken += 1
        position = f"[{report.taken}/{len(chosen)}]"
        try:
            now = await fresh(candidate)
            plan = (
                Plan("gone")
                if now is None
                else remembered(now, await plan_file(now, reads), no_peaks)
            )
            if plan.outcome in TO_DETECT:
                outcome = await redetect(now, plan, steps)
                if outcome == NO_PEAKS and no_peaks is not None:
                    no_peaks.add(now.sample_file_id, plan.lender)
                report.finished += 1
            else:
                outcome = plan.outcome
        except Exception as exc:  # noqa: BLE001 - one file, never the run
            report.done[FAILED] += 1
            report.failed.append(candidate.filename)
            runtime.logger.opt(exception=exc).info(
                f"{position} {candidate.filename}: failed; it is left as it was "
                "before its store was written, and the next run tries again"
            )
        else:
            report.done[outcome] += 1
            runtime.logger.info(
                f"{position} {candidate.sample_file_id}  {candidate.filename}: "
                f"{outcome}"
            )
        if not await pause(config.gap_s, pacer, sleep=sleep):
            report.stopped = True
            report.left_over = len(chosen) - index - 1
            return


def summarize(report: Report, config: Config, to_detect: int) -> None:
    """Log what the run found and did."""
    dry = report.action == DRY_RUN
    runtime.logger.info("=" * 80)
    runtime.logger.info(
        f"DETECT TOF PEAKS AGAIN WITH A NEIGHBOUR'S FUNCTION: {report.instrument}"
        + (" (DRY RUN: nothing is written)" if dry else "")
    )
    runtime.logger.info("Files per mode:")
    for mode in sorted(report.counts):
        runtime.logger.info(f"  {mode}:")
        for outcome, n in sorted(report.counts[mode].items()):
            runtime.logger.info(f"    {outcome}: {n}")
    runtime.logger.info(f"To detect again: {to_detect}")
    if dry:
        if report.sampled:
            mean = sum(s for s, _ in report.sampled) / len(report.sampled)
            files = min(to_detect, config.limit) if config.limit else to_detect
            estimate = files * (mean + config.gap_s)
            peaks = sorted(n for _, n in report.sampled)
            runtime.logger.info(
                f"Detected {len(report.sampled)} without writing: "
                f"{mean:.1f} s each, peaks found {peaks}. A run of {files} "
                f"file(s) takes about {estimate / 3600:.1f} h with the "
                f"{config.gap_s:g} s gap, more while the ingest holds it."
            )
    else:
        for outcome, n in sorted(report.done.items()):
            runtime.logger.info(f"  {outcome}: {n}")
        if report.done[DETECTED]:
            runtime.logger.info(
                "The batches of their samples are set to rematch. Run "
                "recalibrate_tof on the instrument next: its transfer step "
                "calibrates these files and rematches what it calibrates."
            )
        if report.left_over:
            why = "STOP" if report.stopped else f"TOF_REDETECT_LIMIT={config.limit}"
            runtime.logger.info(
                f"{why} left {report.left_over} file(s) for a later run: run "
                "this again until 'To detect again' counts only the files "
                "named as failed."
            )
    if report.failed:
        runtime.logger.warning(
            f"{len(report.failed)} file(s) failed, each left as it was; see the "
            "lines above. The next run tries them again: " + ", ".join(report.failed)
        )
    runtime.logger.info("=" * 80)


async def run(config: Config | None = None, steps: Steps | None = None) -> Report:
    """Choose the instrument's files, and in a run detect them again."""
    config = config or read_config()
    steps = steps or Steps()
    report = Report(action=config.action, instrument=config.instrument)
    pacer = Pacer(config.directory)
    if config.action == RUN:
        if pacer.stop_requested():
            runtime.logger.warning(
                f"The file {STOP_FILE} is in {config.directory}: this run will "
                f"detect nothing. Remove {STOP_FILE} and start it again."
            )
            report.stopped = True
            return report
        pacer.lock()
    try:
        candidates = await select_candidates(config)
        runtime.logger.info(
            f"{config.instrument}: {len(candidates)} TOF file(s) in "
            f"{', '.join(config.modes)}"
        )
        no_peaks = NoPeaks(config.directory)
        chosen = await plan_all(candidates, report, no_peaks=no_peaks)
        if config.action == DRY_RUN:
            await dry_run(chosen, config, steps, report)
        else:
            await run_files(chosen, config, steps, report, pacer, no_peaks=no_peaks)
        summarize(report, config, len(chosen))
    finally:
        pacer.unlock()
    return report


async def _main() -> None:
    await configure_database_engine()
    await run()


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    try:
        # Nobody asked for this run in the app, so nobody is told: the match
        # removals have no user to report to, and say so at DEBUG
        with without_audience():
            asyncio.run(_main())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
