"""
Maintenance script to rebuild the raw Orbitrap peak stores their files no
longer read back, in place, keeping every sample.

A raw Orbitrap file's peak store keeps the scans it was built on, while the
scans the reader selects are decided anew on every read. The rule that leaves
a file's first scan out as an outlier is one of those decisions, and it has
changed more than once: it once compared the first scan with every other scan
of the file, and since 1.15.0 with those of its own MS order and polarity.
Since this release it also leaves out a first scan far above the other scans
of its own experiment (``mascope_thermo.first_scan``), where it kept anything
under five times their median. A store built under an earlier rule holds one
scan more, or one fewer, than its file now reads, and every read that divides
the store's sums by the file's scans refuses it as stale
(``mascope_signal.compute.StalePeakStoreError``): the file's peak list fails,
and so does every alignment of a batch that holds one of its samples.

Re-processing repairs such a file, but it makes all of the file's samples
anew, and it refuses a file a person made a sample from - which every file
copied into a workspace's batch is. *Detect peaks* repairs a file and keeps
its samples, one file at a time. This does what *Detect peaks* does, to every
file that needs it:

- **Which files.** Every raw Orbitrap file whose peak store holds peaks. The
  store's scan axis is compared with the scans the file reads now, from the
  raw file's scan index alone: a pooled store against every scan of the file,
  a per-stream store stream by stream, each against its own stream's scans -
  the check the reads make (``mascope_signal.compute.check_stored_scan_axis``).
  A store that agrees is not touched. A store that keeps no peak ids is
  stale too, whatever its scans: one written before peak ids were kept and
  missed by the migration that gave stores their ids, which every read of
  its peaks refuses (``mascope_signal.compute.check_peak_ids``).
- **What a rebuild does.** The file's peaks are detected again by the
  decision its ``.props`` records, whole or per stream, and on the m/z
  calibration it has (``mascope_signal.peak.compute_peaks``, as *Detect
  peaks* runs it). Every sample of the file keeps its definition, in every
  batch and every workspace: nothing is deleted or made anew, and no
  calibration is refit.
- **Once the peaks are detected, before the store is written** (the
  ``before_write`` of ``compute_peaks``), each sample's TIC is read again
  from the file, as a new sample's is (``fix_sample_item_tic``), and a file
  with an MS2 store has it written again with its group inventory, as a
  re-processing writes them: both hold the scans the reader selects. Then
  every batch holding one of the file's samples is set to ``rematch`` - one
  already waiting on ``recalibrate`` keeps it, as its recalibration
  rematches it too - every match of those samples is removed and the batch's
  aligned-peak cache is dropped: the new peak list has new peak ids, which
  nothing made on the old one finds. The peak store is written last, so a
  run that stops partway leaves the file stale, and the next run does all of
  it again. A file whose instrument configuration cannot be read, or whose
  detection fails, fails before any of this: its batches and matches are
  left as they were, however many runs fail on it.
- **A failure in those steps, or in the write of the store, puts back what
  they changed**, before the file's detection lock is let go (the
  ``on_failure`` of ``compute_peaks``), as a failed conversion of the file
  does (``file_converter.reconvert.PutBack``). So a *Detect peaks* waiting
  for the lock begins on the file as it was, and nothing is put back over
  what it writes.
- **It holds the file's processing claim** while it rebuilds it, the claim
  that Re-process and the pipeline's own starts take
  (``process.status.claim_keeping_status``): neither starts on the file
  meanwhile, and the file shows as queued. A file whose run is queued or
  going is skipped and named, and the next run reads it again. Once the
  rebuild ends, whichever way, the file gets back the status it had, unless
  another writer has set one since (``process.status.release_claim``). A run
  that is killed leaves the file queued, as a run of the pipeline that dies
  does: the next start of the backend marks it failed, and a later claim
  takes it over after a day. A dry run takes no claim.
- **A SIGINT stops a run after the file under way** (``_to_its_end``): the
  file's detection runs in a thread nothing stops, and it gives the file
  back its status only once its store is written. A second SIGINT leaves
  the file queued, as a killed run does.
- **Once the run is done**, rematch the batches it set to ``rematch``: their
  status icon, **Refresh matches**, or a dataset's rematch, which takes every
  batch of the dataset in turn.

**A store without scan counts.** A raw Orbitrap file's store keeps, per
peak, how many of the scans averaged into it hold it
(``mascope_signal.peak.N_SCANS``), and the fit score of peak assignment reads
a dim isotope line by it. A store detected before the count was kept reads as
it always did, and is not stale: the run counts such stores and says how many,
and rebuilds them only when asked, with ``FILL_SCAN_COUNTS=1``. Their rebuild
is the one above, so every batch holding one of their samples is set to
rematch: ask for it when those batches can be matched again.

A file whose store is rebuilt reads it back, so the next run leaves it alone:
run it again until it reports nothing to rebuild. ``REBUILD_LIMIT`` caps how
many files one run rebuilds. A file whose rebuild fails, or whose rebuilt
store still disagrees with its file, is counted and named, and read again by
the next run. It does not count against the cap: a capped run goes on to
older stale files until it has rebuilt as many as the cap, so files that keep
failing at the top of the list do not hold every later run back. A capped
run says to run again only when it stopped before the oldest file; one that
reached it says so, and names what it could not rebuild.

``DRY_RUN=1`` reads the same files and writes nothing: each file whose store
is stale, the scans it holds against those its file reads, and how many
samples would have their matches removed and how many batches would be set
to rematch, with the totals per instrument.

**Undoing it.** The pre-script ``pg_dump`` covers the batch statuses, the
matches and the TICs. The stores are in the filestore: a rebuilt one is the
store *Detect peaks* would write, and the stale one it replaces was refused by
every read that checks it.

Usage:
    DRY_RUN=1 mascope prod db script run rebuild_stale_peak_stores
    mascope prod db script run rebuild_stale_peak_stores

    REBUILD_LIMIT=500 mascope prod db script run rebuild_stale_peak_stores

    FILL_SCAN_COUNTS=1 DRY_RUN=1 mascope prod db script run rebuild_stale_peak_stores
    FILL_SCAN_COUNTS=1 mascope prod db script run rebuild_stale_peak_stores

    python -m mascope_backend.db.scripts.rebuild_stale_peak_stores

Date: 2026-11-05
"""

import asyncio
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Collection

import numpy as np
from sqlalchemy import text

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.compute as m_compute
import mascope_thermo.thermo as m_thermo
from mascope_backend.db import async_session, configure_database_engine
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import without_audience
from mascope_signal.peak import N_SCANS


#: The instrument class whose files carry the rule.
ORBITRAP = "orbi"

#: The sample file type whose scans the reader selects anew on every read.
ORBITRAP_RAW = "orbi_raw"

#: What :func:`check` calls a file. A store that is :data:`UNCOUNTED` is
#: current but for the scan counts it predates.
NO_STORE = "no_store"
NO_PEAKS = "no_peaks"
CURRENT = "current"
STALE = "stale"
UNCOUNTED = "uncounted"

#: What a file's status says while its peak store is rebuilt.
CLAIM_DETAIL = "Its peak store is being rebuilt."

#: What a store that keeps no peak ids is said to be, file by file.
NO_PEAK_IDS = "keeps no peak ids"

#: Files checked at once: each opens its raw file's scan index, a few
#: milliseconds of reading, on a server that keeps serving.
_CHECK_CONCURRENCY = 4

#: Files checked per gathered batch.
_CHECK_BATCH = 500

#: A progress line every this many files checked.
_PROGRESS_EVERY = 5000

#: Read failures logged with a traceback.
_TRACEBACK_LIMIT = 3

#: Every Orbitrap file, newest first: a bounded run reaches the files a
#: person is most likely to be looking at.
_CANDIDATES_SQL = """
    SELECT sf.sample_file_id AS sample_file_id, sf.filename AS filename,
           sf.instrument AS instrument
    FROM sample_file sf
    WHERE sf.instrument_type = :instrument_type
    ORDER BY sf.datetime_utc DESC, sf.filename DESC
"""


class BadLimit(ValueError):
    """``REBUILD_LIMIT`` was set to something that is not a bound."""


@dataclass(frozen=True)
class Checked:
    """What one file's store is against the scans its file reads."""

    #: :data:`NO_STORE`, :data:`NO_PEAKS`, :data:`CURRENT`, :data:`STALE` or
    #: :data:`UNCOUNTED`.
    state: str
    #: The scans the store holds, and those the file reads; 0 where the file
    #: was not read for them.
    stored: int = 0
    reads: int = 0
    #: Why a :data:`STALE` store is, where it is not its scans.
    why: str | None = None


def _stream_scans(filename: str, key: str) -> np.ndarray | None:
    """The scan times one stream of a file reads, or None where the file
    holds no stream under that key any more."""
    try:
        return m_compute.get_scan_timestamps(filename, stream=key)
    except m_thermo.UnknownStreamError:
        return None


def check_store(
    store,
    file_scans: Callable[[], np.ndarray],
    stream_scans: Callable[[str], np.ndarray | None],
) -> Checked:
    """Whether a peak store is the scans its file reads now.

    :param store: The file's whole peak store, as ``mascope_file.io.load_array``
        opens it.
    :param file_scans: The scan times the file reads, of no one polarity: what
        a pooled store's axis was allocated from.
    :param stream_scans: The scan times one stream reads, by its key, or None
        where the file holds no stream under it.
    :return: :data:`STALE` for a store that keeps no peak ids, which every
        read refuses (``mascope_signal.compute.check_peak_ids``); else
        :data:`NO_PEAKS` for a store with nothing to divide (a blank's), else
        :data:`STALE`, or for one its file reads back :data:`CURRENT`, or
        :data:`UNCOUNTED` where it keeps no scan counts.
    """
    try:
        m_compute.check_peak_ids(store)
    except m_compute.StalePeakStoreError:
        return Checked(STALE, why=NO_PEAK_IDS)
    if not store.mz.size:
        return Checked(NO_PEAKS)
    checked = _check_axis(store, file_scans, stream_scans)
    if checked.state == CURRENT and N_SCANS not in store.data_vars:
        return Checked(UNCOUNTED)
    return checked


def _check_axis(
    store,
    file_scans: Callable[[], np.ndarray],
    stream_scans: Callable[[str], np.ndarray | None],
) -> Checked:
    """Whether a store with peaks holds the scans its file reads now
    (:func:`check_store`): :data:`CURRENT` or :data:`STALE`."""
    stored_time = np.asarray(store.time.values)
    try:
        streams = m_compute.peak_store_streams(store)
    except ValueError:
        # Labelled in part, which nothing reads: a detection writes all of it
        return Checked(STALE, stored_time.size, 0)
    if not streams:
        live = file_scans()
        try:
            m_compute.check_stored_scan_axis(live, stored_time)
        except m_compute.StalePeakStoreError:
            return Checked(STALE, stored_time.size, live.size)
        return Checked(CURRENT)

    try:
        m_compute.peak_store_stitch_map(store)
    except m_compute.StalePeakStoreError:
        return Checked(STALE, stored_time.size, 0)
    scan_stream = np.asarray(store.scan_stream.values, dtype=int)
    stored = reads = 0
    stale = False
    for index, key in enumerate(streams):
        own = stored_time[scan_stream == index]
        live = stream_scans(key)
        stored += own.size
        if live is None:
            stale = True
            continue
        reads += live.size
        try:
            m_compute.check_stored_scan_axis(live, own)
        except m_compute.StalePeakStoreError:
            stale = True
    return Checked(STALE, stored, reads) if stale else Checked(CURRENT)


def check(filename: str) -> Checked:
    """One file's store against the scans its file reads now.

    :param filename: The sample file's stored name.
    :raises Exception: If the store or the file's scans cannot be read.
    """
    try:
        store = m_io.load_array(filename, var="peak_timeseries")
    except FileNotFoundError:
        return Checked(NO_STORE)
    return check_store(
        store,
        lambda: m_compute.get_scan_timestamps(filename),
        lambda key: _stream_scans(filename, key),
    )


def _is_raw(filename: str) -> bool:
    """Whether a file keeps its raw Orbitrap file, asked without opening it.
    An Orbitrap file converted to zarr reads the scans its conversion stored,
    and its store never goes stale this way."""
    try:
        return m_name.get_sample_file_type(filename) == ORBITRAP_RAW
    except Exception:  # noqa: BLE001
        return False


async def survey(
    candidates: list[dict],
    is_raw: Callable[[str], bool],
    check_one: Callable[[str], Checked],
    limit: int | None = None,
    start: int = 0,
    counts: dict[str, Counter] | None = None,
    uncounted: bool = False,
) -> tuple[list[dict], dict[str, Counter], int]:
    """The files whose store is to be rebuilt, and every file counted per
    instrument.

    Stops as soon as ``limit`` such files are found, between batches, so
    repeated capped runs do not each read every file on the server. The
    batch it stops in is checked to its end, so it can return more than
    ``limit``.

    :param candidates: Rows from :func:`_candidates`, newest first.
    :param is_raw: :func:`_is_raw`, or a stand-in.
    :param check_one: :func:`check`, or a stand-in.
    :param limit: Stop once this many are found; None checks them all.
    :param start: The first candidate to check: where an earlier call
        stopped.
    :param counts: An earlier call's counts, to go on counting into.
    :param uncounted: Rebuild the stores that keep no scan counts too, beside
        the stale ones.
    :return: The files to rebuild, newest first, each with its ``state``,
        ``stored`` and ``reads``; per instrument, how many files were found
        of each kind: ``not_raw``, ``unreadable`` and those :func:`check`
        returns; and the candidate the next call starts at,
        ``len(candidates)`` once every one is checked.
    """
    wanted = {STALE, UNCOUNTED} if uncounted else {STALE}
    gate = asyncio.Semaphore(_CHECK_CONCURRENCY)
    if counts is None:
        counts = defaultdict(Counter)
    # Go on from an earlier call: its progress, and its unreadable files
    # against the traceback budget, which is the run's, not the call's.
    traced = min(
        _TRACEBACK_LIMIT, sum(found["unreadable"] for found in counts.values())
    )
    done = start

    async def one(candidate: dict) -> tuple[dict, str, Checked | None]:
        nonlocal traced, done
        filename = candidate["filename"]
        async with gate:
            try:
                if not await asyncio.to_thread(is_raw, filename):
                    return candidate, "not_raw", None
                found = await asyncio.to_thread(check_one, filename)
            except Exception as exc:  # noqa: BLE001 - one file, never the run
                message = f"  {filename}: could not be read: {exc}"
                if traced < _TRACEBACK_LIMIT:
                    traced += 1
                    runtime.logger.opt(exception=exc).info(message)
                else:
                    runtime.logger.info(message)
                return candidate, "unreadable", None
            finally:
                done += 1
                if done % _PROGRESS_EVERY == 0:
                    runtime.logger.info(f"  ... {done} of {len(candidates)} checked")
            return candidate, found.state, found

    stale: list[dict] = []
    for begin in range(start, len(candidates), _CHECK_BATCH):
        batch = candidates[begin : begin + _CHECK_BATCH]
        for candidate, kind, found in await asyncio.gather(*map(one, batch)):
            counts[candidate.get("instrument") or "(none)"][kind] += 1
            if kind in wanted:
                stale.append(
                    {
                        **candidate,
                        "state": kind,
                        "stored": found.stored,
                        "reads": found.reads,
                        "why": found.why,
                    }
                )
        if limit is not None and len(stale) >= limit:
            return stale, counts, min(begin + _CHECK_BATCH, len(candidates))
    return stale, counts, len(candidates)


@dataclass
class Steps:
    """What a rebuild does to one file, each step a stand-in in the tests.

    A dry run has none of them but :attr:`samples_of`.
    """

    #: The samples of a file, and the batches holding them, by its id.
    samples_of: Callable[[str], Awaitable[tuple[list[str], list[str]]]]
    #: Sets batches to rematch and drops their aligned-peak caches.
    queue_rematch: Callable[[list[str]], Awaitable[None]] | None = None
    #: Removes every match of samples.
    remove_matches: Callable[[list[str]], Awaitable[None]] | None = None
    #: Reads a file's samples' TIC again and stores it, by file id and name.
    refresh_tic: Callable[[str, str], Awaitable[int]] | None = None
    #: Writes a file's MS2 store and its inventory again, where it has one.
    refresh_ms2: Callable[[str, str], Awaitable[bool]] | None = None
    #: Detects a file's peaks again and writes its store, by file name,
    #: awaiting the second argument between the two: the steps above, which
    #: are for a file whose peaks could be detected. When they or the write
    #: fail, it awaits the third with the error, None where there is nothing
    #: to put back.
    rebuild: (
        Callable[
            [
                str,
                Callable[[], Awaitable[None]],
                Callable[[Exception], Awaitable[None]] | None,
            ],
            Awaitable[None],
        ]
        | None
    ) = None
    #: Makes what records a file as it is before the steps above change it,
    #: and puts that back, by file id and name
    #: (``file_converter.reconvert.PutBack``).
    put_back: Callable[[str, str], Any] | None = None
    #: The check, asked again once the store is written.
    check_one: Callable[[str], Checked] | None = None
    #: Takes a file's processing claim, by its id: the claim, or None for a
    #: file whose run is queued or going. Then gives it back, whichever way
    #: the rebuild ended.
    claim: Callable[[str], Awaitable[Any]] | None = None
    release: Callable[[Any], Awaitable[Any]] | None = None


@dataclass
class Outcome:
    """What a run did, file by file and in total."""

    counts: Counter = field(default_factory=Counter)
    #: Per instrument: files rebuilt, or to be.
    instruments: Counter = field(default_factory=Counter)
    #: Every batch set, or to be set, to rematch.
    batches: set = field(default_factory=set)
    #: Every sample whose matches were, or would be, removed.
    samples: set = field(default_factory=set)
    #: Files whose rebuild failed or did not take, by name.
    failed: list = field(default_factory=list)
    #: Files skipped as their processing was queued or under way, by name.
    busy: list = field(default_factory=list)
    #: Files found to rebuild, and how many of them were taken.
    found: int = 0
    taken: int = 0
    #: Of the files found, those whose store keeps no scan counts.
    uncounted: int = 0
    #: Whether a capped run stopped with stale files, or files to check,
    #: left for a later run.
    left_over: bool = False


async def rebuild_all(
    stale: list[dict],
    steps: Steps,
    limit: int | None = None,
    outcome: Outcome | None = None,
) -> Outcome:
    """Rebuild each stale file, one at a time.

    One at a time: a detection averages the file's scans and fits its peaks
    in a process pool of its own, and this runs on a server that keeps
    serving and ingesting.

    :param stale: Files from :func:`survey`.
    :param steps: What a rebuild does; a dry run's has only ``samples_of``.
    :param limit: Stop once this many files are rebuilt, in ``outcome``
        too; a file that fails does not count.
    :param outcome: An earlier call's, to go on adding to.
    :return: What was done.
    """
    if outcome is None:
        outcome = Outcome()
    counts = outcome.counts
    dry_run = steps.rebuild is None
    outcome.found += len(stale)
    outcome.uncounted += sum(row.get("state") == UNCOUNTED for row in stale)
    for candidate in stale:
        if limit is not None and counts["rebuilt"] >= limit:
            outcome.left_over = True
            break
        outcome.taken += 1
        position = outcome.taken
        filename = candidate["filename"]
        claim = None
        if not dry_run and steps.claim is not None:
            claim = await steps.claim(candidate["sample_file_id"])
            if claim is None:
                counts["busy"] += 1
                outcome.busy.append(filename)
                runtime.logger.info(
                    f"  {candidate['sample_file_id']}  {filename}: skipped, as "
                    "its processing is queued or under way; the next run tries "
                    "again"
                )
                continue
        await _to_its_end(
            candidate["sample_file_id"],
            _claimed(
                claim,
                _rebuild_one(candidate, position, steps, outcome),
                steps.release,
            ),
        )
    return outcome


async def _claimed(
    claim: Any,
    rebuild: Awaitable[None],
    release: Callable[[Any], Awaitable[Any]] | None,
) -> None:
    """Rebuild a file under its claim, and give the claim back once the
    rebuild has ended, whichever way it ended - but not when it is cancelled
    itself. The MS2 store backfill writes a file's store under it too.

    A cancelled rebuild may still be writing: its detection runs in a thread
    (:func:`_detect_and_write`), which nothing stops, and which goes on to
    reset the file's batches and matches and to write its store. So it
    keeps the claim, as a run that is killed does. A first Ctrl+C never
    cancels it (:func:`_to_its_end`); a second one does.
    """
    try:
        await rebuild
    except asyncio.CancelledError:
        raise
    except BaseException:
        await _give_back(claim, release)
        raise
    await _give_back(claim, release)


async def _give_back(
    claim: Any, release: Callable[[Any], Awaitable[Any]] | None
) -> None:
    if claim is not None and release is not None:
        await release(claim)


async def _to_its_end(
    sample_file_id: str, rebuild: Awaitable[None], step: str = "rebuild"
) -> None:
    """Await the rebuild of a file, and when cancelled wait for it to end all
    the same, as ``file_converter.reconvert`` waits for a conversion.

    On Ctrl+C, or a SIGINT, ``asyncio.run`` cancels the run. The file's
    detection goes on in its thread all the same, and gives the claim back
    only once it has written the store (:func:`_claimed`): given back at
    the cancel, it would let a Re-process start on the file while the
    rebuild still writes. The run stops after this file.

    :param step: What is done to the file, as the log names it.
    """
    task = asyncio.ensure_future(rebuild)
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        what = f"The {step} of file {sample_file_id}"
        runtime.logger.info(
            f"{what} was cancelled, but it cannot be stopped: waiting for its end"
        )
        await asyncio.wait([task])
        if not task.cancelled() and (error := task.exception()) is not None:
            runtime.logger.opt(exception=error).error(
                f"{what} failed after it was cancelled: {error}"
            )
        else:
            runtime.logger.info(f"{what} ran to its end")
        raise


async def _rebuild_one(
    candidate: dict, position: int, steps: Steps, outcome: Outcome
) -> None:
    """Rebuild one stale file, or say what that would do (:func:`rebuild_all`),
    and add it to ``outcome``."""
    counts = outcome.counts
    dry_run = steps.rebuild is None
    filename = candidate["filename"]
    samples, batches = await steps.samples_of(candidate["sample_file_id"])
    if candidate.get("state") == UNCOUNTED:
        what = "keeps no scan counts"
    elif candidate.get("why"):
        what = candidate["why"]
    else:
        what = f"{candidate['stored']} scans stored, {candidate['reads']} read"
    line = (
        f"  {candidate['sample_file_id']}  {filename}: {what}; "
        f"{len(samples)} sample(s), {len(batches)} batch(es)"
    )
    if not dry_run:
        before = (
            None
            if steps.put_back is None
            else steps.put_back(candidate["sample_file_id"], filename)
        )

        # What the steps wrote again, counted once the rebuild has worked: a
        # failed one is put back
        written: Counter = Counter()

        def begin(step: str) -> None:
            if before is not None:
                before.begin(step)

        async def reset(
            file_id=candidate["sample_file_id"],
            filename=filename,
            samples=samples,
            batches=batches,
        ) -> None:
            # Once the peaks are detected, before the store is written:
            # a file whose detection fails keeps its batches and its
            # matches. The resets come last, after the steps that read
            # the file again and can fail on it too.
            if before is not None:
                await before.record(samples, batches)
            if steps.refresh_tic is not None:
                begin("tic")
                written["tic_items"] = await steps.refresh_tic(file_id, filename)
            if steps.refresh_ms2 is not None:
                begin("ms2")
                if await steps.refresh_ms2(file_id, filename):
                    written["ms2_stores"] = 1
            if batches and steps.queue_rematch is not None:
                begin("statuses")
                await steps.queue_rematch(batches)
            if samples and steps.remove_matches is not None:
                begin("matches")
                await steps.remove_matches(samples)

        try:
            await steps.rebuild(
                filename, reset, None if before is None else before.put_back
            )
            if before is not None:
                await before.settle()
        except Exception as exc:  # noqa: BLE001 - one file, never the run
            counts["failed"] += 1
            outcome.failed.append(filename)
            runtime.logger.opt(exception=exc).info(
                f"  {filename}: could not be rebuilt; the next run tries again"
            )
            return
        counts.update(written)
        if steps.check_one is not None:
            try:
                again = await asyncio.to_thread(steps.check_one, filename)
            except Exception:  # noqa: BLE001
                again = None
            if again is None or again.state in (STALE, UNCOUNTED):
                counts["still_stale"] += 1
                outcome.failed.append(filename)
                runtime.logger.warning(
                    f"The peak store rebuilt for '{filename}' still "
                    + (
                        "keeps no scan counts."
                        if again is not None and again.state == UNCOUNTED
                        else "disagrees with the file it was detected on."
                    )
                )
                return
    runtime.logger.info(f"[{position}/{outcome.found}]{line}")
    counts["rebuilt"] += 1
    outcome.instruments[candidate.get("instrument") or "(none)"] += 1
    outcome.batches.update(batches)
    outcome.samples.update(samples)


# --- the steps, against the database and the filestore -------------------------


async def find_and_rebuild(
    candidates: list[dict],
    is_raw: Callable[[str], bool],
    check_one: Callable[[str], Checked],
    steps: Steps,
    limit: int | None = None,
    uncounted: bool = False,
) -> tuple[Outcome, dict[str, Counter]]:
    """Survey the files and rebuild the stale ones, up to ``limit`` rebuilt.

    A capped run surveys until it has found as many stale files as it still
    has to rebuild, rebuilds them, and surveys on for as many as failed: a
    file that cannot be rebuilt stays stale and stays at the top of the
    list, and counting it against the cap would have every later run stop
    on it before reaching anything older.

    A file whose detection fails has had nothing reset (:func:`rebuild_all`),
    so a file that keeps failing costs a later run its detection alone.

    :param uncounted: Rebuild the stores that keep no scan counts too
        (:func:`survey`).
    :return: What was done, with ``left_over`` set when a capped run left
        stale files, or files to check, for a later run; and the counts of
        every file checked, per instrument.
    """
    outcome = Outcome()
    counts: dict[str, Counter] = defaultdict(Counter)
    start = 0
    while True:
        want = None if limit is None else limit - outcome.counts["rebuilt"]
        stale, counts, start = await survey(
            candidates,
            is_raw,
            check_one,
            want,
            start=start,
            counts=counts,
            uncounted=uncounted,
        )
        await rebuild_all(stale, steps, limit=limit, outcome=outcome)
        if start >= len(candidates):
            return outcome, counts
        if outcome.counts["rebuilt"] >= limit:
            # Files are left to check, if no stale file is left to rebuild.
            outcome.left_over = True
            return outcome, counts


async def _candidates() -> list[dict]:
    async with async_session() as session:
        result = await session.execute(
            text(_CANDIDATES_SQL), {"instrument_type": ORBITRAP}
        )
        return [dict(row._mapping) for row in result]


async def _samples_of(sample_file_id: str) -> tuple[list[str], list[str]]:
    """The samples of one file, in every workspace, and the batches holding
    them."""
    from mascope_backend.api.controllers.sample.lib.fetch_affected_sample_data import (
        fetch_affected_sample_data,
    )

    affected = await fetch_affected_sample_data(sample_file_ids=[sample_file_id])
    return affected.affected_sample_item_ids, affected.affected_sample_batch_ids


async def _queue_rematch(sample_batch_ids: list[str]) -> None:
    """Set batches to ``rematch``, and drop the peaks each aligned: they name
    the peak ids being replaced.

    A request for work, as the ionization-mode and target-collection
    flaggers make: a batch already waiting on a stronger one, a
    ``recalibrate``, keeps it (``never_lower``), since its recalibration
    rematches it as well. Its aligned peaks go all the same.
    """
    from mascope_backend.api.controllers.sample.batches.status.service import (
        update_sample_batch_status,
    )

    await update_sample_batch_status(
        sample_batch_ids=sample_batch_ids,
        status="rematch",
        independent_transaction=False,
        never_lower=True,
    )
    for sample_batch_id in sample_batch_ids:
        await asyncio.to_thread(m_io.delete_batch_cache, sample_batch_id)


async def _remove_matches(sample_item_ids: list[str]) -> None:
    """Remove every match of the samples, as *Detect peaks* does before it
    rematches them: they were made on the peak ids being replaced."""
    from mascope_backend.api.controllers.match.match_controller import (
        match_remove_sample,
    )

    for sample_item_id in sample_item_ids:
        await match_remove_sample(
            sample_item_id=sample_item_id,
            full_remove=True,
            independent_transaction=False,
        )


async def _refresh_tic(
    sample_file_id: str, filename: str, skip: Collection[str | None] = ()
) -> int:
    """Read the TIC of a file's samples again, polarity by polarity, as a new
    sample's is read, and store it on every one of them that stores one.

    :param skip: Polarities whose samples keep the TIC they have: those the
        file holds no scan of, which cannot be read.
    :return: How many samples were updated.
    """
    from mascope_backend.api.controllers.sample.items.sample_items_controller import (
        _sample_item_tic,
    )

    async with async_session() as session:
        result = await session.execute(
            text(
                "SELECT DISTINCT polarity FROM sample_item "
                "WHERE sample_file_id = :id AND tic IS NOT NULL"
            ),
            {"id": sample_file_id},
        )
        polarities = [row[0] for row in result if row[0] not in skip]
    updated = 0
    for polarity in polarities:
        tic = await _sample_item_tic(filename=filename, polarity=polarity)
        if tic is None:
            continue
        async with async_session() as session:
            result = await session.execute(
                text("""
                    UPDATE sample_item
                    SET tic = :tic, sample_item_utc_modified = NOW()
                    WHERE sample_file_id = :id
                      AND polarity IS NOT DISTINCT FROM :polarity
                      AND tic IS NOT NULL
                """),
                {"tic": tic, "id": sample_file_id, "polarity": polarity},
            )
            await session.commit()
            updated += result.rowcount
    return updated


async def _refresh_ms2(sample_file_id: str, filename: str) -> bool:
    """Write the MS2 store of a file that has one again, and list its groups,
    as a re-processing does (``process.service._rewrite_ms2_store``). A file
    with none is left without: the MS2 store backfill writes those.

    :return: Whether the file had a store to write again.
    """
    from mascope_backend.api.new.ms2.inventory import write_ms2_inventory
    from mascope_signal.ms2_store import refresh_ms2_store

    props = await asyncio.to_thread(m_io.read_props, filename)
    if not props.get("ms2_store"):
        return False
    await asyncio.to_thread(refresh_ms2_store, filename)
    await write_ms2_inventory(sample_file_id, filename)
    return True


def _put_back(sample_file_id: str, filename: str) -> Any:
    """What puts a file back when its rebuild fails, as a failed conversion
    of it does."""
    from mascope_backend.file_converter.reconvert import PutBack

    return PutBack(sample_file_id, filename)


async def _rebuild(
    filename: str,
    before_write: Callable[[], Awaitable[None]],
    on_failure: Callable[[Exception], Awaitable[None]] | None = None,
) -> None:
    """Detect a file's peaks again and write its store, as *Detect peaks*
    does: by the decision its props record, on the calibration it has.

    :param before_write: Awaited once the peaks are detected, before the
        store is written; not at all when the file's instrument
        configuration cannot be read or its detection fails.
    :param on_failure: See :func:`_detect_and_write`.
    """
    from mascope_backend.api.new.instrument_configs.lib import (
        read_instrument_functions,
    )

    instrument_functions = await read_instrument_functions(filename=filename)
    await _detect_and_write(
        filename, instrument_functions, before_write, on_failure=on_failure
    )


async def _detect_and_write(
    filename: str,
    instrument_functions: tuple,
    before_write: Callable[[], Awaitable[None]],
    per_stream: bool | None = None,
    on_failure: Callable[[Exception], Awaitable[None]] | None = None,
) -> None:
    """Detect a file's peaks in a thread of its own, await ``before_write``
    on this loop once they are detected, and write the store.

    The detection holds the file's detection lock from reading its recorded
    decision to the store's last write (``mascope_signal.peak.compute_peaks``),
    so ``before_write`` runs inside it, on this loop, while the thread waits.

    :param per_stream: The decision to detect them by, and record
        (``mascope_signal.peak.compute_peaks``). None, as a rebuild asks,
        goes by the one the file's ``.props`` records.
    :param on_failure: Awaited on this loop with the error when
        ``before_write`` or the write fails, inside the detection lock too.
    """
    from mascope_signal.peak import compute_peaks

    loop = asyncio.get_running_loop()

    def in_loop() -> None:
        asyncio.run_coroutine_threadsafe(before_write(), loop).result()

    def failed(error: Exception) -> None:
        asyncio.run_coroutine_threadsafe(on_failure(error), loop).result()

    await asyncio.to_thread(
        compute_peaks,
        filename,
        instrument_functions,
        per_stream=per_stream,
        before_write=in_loop,
        on_failure=None if on_failure is None else failed,
    )


async def _claim(sample_file_id: str) -> Any:
    """Take a file's processing claim for its rebuild, keeping the status it
    had: the claim, or None for a file whose run is queued or going."""
    from mascope_backend.api.controllers.sample.files.process.status import (
        claim_keeping_status,
    )

    return await claim_keeping_status(sample_file_id, CLAIM_DETAIL)


async def _release(claim: Any) -> None:
    """Give a file back the status it had before its rebuild claimed it,
    unless another writer has set one since."""
    from mascope_backend.api.controllers.sample.files.process.status import (
        release_claim,
    )

    if not await release_claim(claim):
        runtime.logger.info(
            f"  The processing status of file {claim.sample_file_id} was not "
            "put back after its rebuild: another writer set one meanwhile, or "
            "it could not be written"
        )


def _limit() -> int | None:
    """How many files one run may rebuild, from ``REBUILD_LIMIT``.

    :raises BadLimit: The variable is set to something that is not a
        positive whole number: an operator who set it wanted a bounded run.
    """
    raw = os.environ.get("REBUILD_LIMIT")
    if not raw:
        return None
    try:
        limit = int(raw)
    except ValueError as exc:
        raise BadLimit(
            f"REBUILD_LIMIT={raw!r} is not a whole number. Unset it to rebuild "
            "every stale store."
        ) from exc
    if limit <= 0:
        raise BadLimit(
            f"REBUILD_LIMIT={raw!r} is not a positive number. Unset it to "
            "rebuild every stale store."
        )
    return limit


def _fill_scan_counts() -> bool:
    """Whether ``FILL_SCAN_COUNTS=1`` asks for the stores without scan counts
    to be rebuilt too."""
    return os.environ.get("FILL_SCAN_COUNTS") == "1"


def _counts_line(found: Counter) -> str:
    return (
        f"{found[STALE]} stale, {found[CURRENT]} current, "
        f"{found[UNCOUNTED]} current without scan counts, "
        f"{found[NO_PEAKS]} with no peaks, {found[NO_STORE]} with no store, "
        f"{found['unreadable']} unreadable, {found['not_raw']} with no raw file"
    )


def _steps(dry_run: bool) -> Steps:
    """The steps of a run, against the database and the filestore."""
    if dry_run:
        return Steps(samples_of=_samples_of)
    return Steps(
        samples_of=_samples_of,
        queue_rematch=_queue_rematch,
        remove_matches=_remove_matches,
        refresh_tic=_refresh_tic,
        refresh_ms2=_refresh_ms2,
        rebuild=_rebuild,
        put_back=_put_back,
        check_one=check,
        claim=_claim,
        release=_release,
    )


async def run() -> None:
    """Find the raw Orbitrap stores their files no longer read back, and
    rebuild them."""
    dry_run = os.environ.get("DRY_RUN") == "1"
    uncounted = _fill_scan_counts()
    limit = _limit()
    await configure_database_engine()

    candidates = await _candidates()
    if not candidates:
        runtime.logger.info("No Orbitrap files.")
        return
    runtime.logger.info(f"Orbitrap files: {len(candidates)}")

    outcome, counts = await find_and_rebuild(
        candidates, _is_raw, check, _steps(dry_run), limit, uncounted
    )
    done = outcome.counts

    total: Counter = Counter()
    runtime.logger.info("Per instrument:")
    for instrument in sorted(counts):
        total.update(counts[instrument])
        runtime.logger.info(f"  {instrument}: {_counts_line(counts[instrument])}")
    checked = sum(total.values())
    runtime.logger.info(
        f"  Checked {checked} of {len(candidates)}: {_counts_line(total)}"
        + (" (DRY_RUN=1: nothing is written)" if dry_run else "")
    )
    if total[UNCOUNTED] and not uncounted:
        runtime.logger.info(
            f"  {total[UNCOUNTED]} store(s) predate the scan counts peak "
            "assignment reads a dim isotope line by. FILL_SCAN_COUNTS=1 "
            "rebuilds them too, and sets every batch holding one of their "
            "samples to rematch."
        )
    if not outcome.found:
        runtime.logger.info("No peak store to rebuild.")
        return

    runtime.logger.info("=" * 80)
    runtime.logger.info(
        "REBUILD STALE PEAK STORES COMPLETE" + (" (DRY RUN)" if dry_run else "")
    )
    verb = "would rebuild" if dry_run else "rebuilt"
    runtime.logger.info(
        f"Stale stores found: {outcome.found - outcome.uncounted}, without "
        f"scan counts: {outcome.uncounted}; {verb} {done['rebuilt']}"
        + (
            ""
            if dry_run
            else f", failed {done['failed']}, still stale {done['still_stale']}, "
            f"skipped as their processing was queued or under way {done['busy']}; "
            f"TIC read again for {done['tic_items']} sample(s), MS2 store written "
            f"again for {done['ms2_stores']} file(s)"
        )
    )
    for instrument, files in sorted(outcome.instruments.items()):
        runtime.logger.info(f"  {instrument}: {files} file(s)")
    runtime.logger.info(
        f"Samples {'to have' if dry_run else 'that had'} their matches removed: "
        f"{len(outcome.samples)}; batches {'to set' if dry_run else 'set'} to "
        f"rematch: {len(outcome.batches)}"
    )
    if outcome.batches and not dry_run:
        runtime.logger.info(
            "  Rematch them (their status icon, Refresh matches, or a "
            "dataset's rematch) to match their samples on the rebuilt peaks."
        )
    if outcome.failed:
        runtime.logger.warning(
            f"{len(outcome.failed)} peak store(s) could not be rebuilt to "
            "match their file; see the lines above. The next run tries them "
            "again"
            + (
                "."
                if outcome.left_over or outcome.busy
                else ", and fails on them again: every other stale store was "
                "rebuilt. A rebuild that failed names its cause above; a store "
                "still stale after its rebuild needs looking into, as "
                "detecting it again does not change it."
            )
        )
    if outcome.busy:
        runtime.logger.warning(
            f"{len(outcome.busy)} file(s) were skipped, as their processing "
            "was queued or under way; the next run reads them again: "
            + ", ".join(outcome.busy)
        )
    if outcome.left_over:
        runtime.logger.info(
            f"REBUILD_LIMIT={limit} may have left stores for later runs: run "
            "this again until it reports nothing to rebuild."
        )
    runtime.logger.info("=" * 80)


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    try:
        # Nobody asked for this run in the app, so nobody is told: the match
        # removals have no user to report to, and say so at DEBUG
        with without_audience():
            asyncio.run(run())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
