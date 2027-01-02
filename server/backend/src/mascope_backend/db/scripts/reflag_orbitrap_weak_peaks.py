"""
Maintenance script to flag the peaks of raw Orbitrap files weak under the
local floor, in the peak stores written before the floor existed.

An Orbitrap peak is weak when its signal-to-noise is under
``SIGNAL_TO_NOISE_THRESHOLD``, or when it sits under the floor of a dense
stretch of its own spectrum
(``mascope_tools.alignment.utils.below_local_floor``, #2752). The flag is set
when a file's peaks are detected, so every store written before the floor
keeps the signal-to-noise flag alone until its file is detected again.
Around the reagent ions of a file averaged over many microscans that leaves a
floor of maxima, tens of thousands of peaks a file, which the peak list,
calibration and matching all read as peaks.

The rule reads only what the store holds - each peak's m/z,
``sum_peak_heights`` and ``signal_to_noise``, and its ``polarity``, or its
``stream`` in a per-stream store - so this recomputes the flag in place,
exactly as ``OrbiPeakDetector._flag_weak_peaks`` does, with no raw file and
no new detection. It writes ``is_weak`` back only to a store where it
differs.

**What else a new flag changes.**

* A per-stream store's ``stitch_overlaps`` attribute is what two streams
  read of the ions both hold among the peaks a load keeps
  (``OrbiPeakDetector._stitch``), so it is computed again along with the
  flag, from the store's own stream keys, which state each stream's
  polarity and scan ranges: all the reading takes of a stream.
* The matches of a file's samples were made on the old peak list. Before
  the flag is written, every batch holding a sample of a file whose flag
  changed is set to ``rematch`` and every match of those samples is
  removed, as a calibration apply does for its file. A batch in
  ``rematch`` shows that it is out of date, and its status icon or
  **Refresh matches** computes the matches its samples lack: all of them,
  on the new list. Set to ``rematch`` alone, that would keep the matches on
  the peaks now weak. A run that stops before the write leaves nothing
  worse than a rematch on the same peaks, and the file is read again.
* The calibration is left as it was fit, on the peaks it had then: this
  writes no fit. **Recalibrate** in a batch's context menu fits its files
  again on the new peak list.

**Raw Orbitrap files only** (``sample_file.instrument_type = 'orbi'`` whose
raw file is kept): an Orbitrap file converted to zarr is detected on another
path, which flags no peak weak, and is left as it is.

**Bounded and resumable**, as the axis fingerprint backfill is. Every file
read is recorded in its ``.props`` with the rule's parameters, whatever came
of it, so a later run moves past it; ``REFLAG_LIMIT`` caps how many files
one run reads. Run it again until it reports nothing left to do. A change
of the rule's parameters reaches every file again. ``REFLAG_RETRY=1`` reads
again the files a run could not read.

The flag is written under the file's detection lock, and only where the
store and the calibration in its props still hold what it was computed
from, read once before it: a detection or a calibration of the file that
landed in between is counted as moved, and the file is read again by the
next run. The overlaps are written before the flag and the record after
it, so a write that stops partway is finished by the next run. A raw file
with no peak store yet is not offered: it gets the rule when its peaks are
detected.

``DRY_RUN=1`` reads the same files and writes nothing: per file whose flag
would change, how many peaks would turn weak (and kept), how many samples
would have their matches removed and how many batches would be set to
rematch, with the totals per instrument.

**Undoing it.** The pre-script ``pg_dump`` covers the batch statuses and
the matches; the flags are in the filestore. The flag before the floor was the
signal-to-noise cutoff alone, which the store still holds, so it can be
computed back from it if ever needed.

Usage:
    DRY_RUN=1 mascope prod db script run reflag_orbitrap_weak_peaks
    mascope prod db script run reflag_orbitrap_weak_peaks

    REFLAG_LIMIT=2000 mascope prod db script run reflag_orbitrap_weak_peaks
    REFLAG_RETRY=1 mascope prod db script run reflag_orbitrap_weak_peaks

Date: 2026-11-03
Issue: #2754
"""

import asyncio
import json
import os
from collections import Counter
from dataclasses import dataclass
from typing import Awaitable, Callable

import numpy as np
import zarr

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.compute as m_compute
import mascope_signal.mz_factor as m_factor
import mascope_signal.peak as m_peak
import mascope_signal.stitch as m_stitch
import mascope_tools.alignment.utils as m_floor
from mascope_backend.db import configure_database_engine
from mascope_backend.db.scripts import _reflag_weak_peaks as m_reflag
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import without_audience
from mascope_thermo.scan_filter import parse_stream_key


#: The props field recording that a file was read under the rule, and what
#: came of it. Written by this script alone; nothing reads it but this
#: script.
RECORD_FIELD = "weak_flag_reflag"

#: The instrument class whose files carry the rule.
ORBITRAP = "orbi"

#: The sample file type the raw Orbitrap detector writes stores for.
ORBITRAP_RAW = "orbi_raw"

#: What a file's read came to, as its record says it.
CHANGED = m_reflag.CHANGED
CURRENT = m_reflag.CURRENT
UNREADABLE = m_reflag.UNREADABLE

BadLimit = m_reflag.BadLimit
Moved = m_reflag.Moved
Outcome = m_reflag.Outcome
has_store = m_reflag.has_store
_load_store = m_reflag.load_store
_read_props = m_reflag.read_props
_same = m_reflag.same
_samples_of = m_reflag.samples_of
_remove_matches = m_reflag.remove_matches
_queue_rematch = m_reflag.queue_rematch
_limit = m_reflag.limit


def rule() -> dict:
    """The parameters of the weak flag, as a file's record holds them: a
    file read under other parameters is read again."""
    return {
        "signal_to_noise": m_peak.SIGNAL_TO_NOISE_THRESHOLD,
        "window_ppm": m_floor.LOCAL_FLOOR_WINDOW_PPM,
        "min_neighbours": m_floor.LOCAL_FLOOR_MIN_NEIGHBOURS,
        "factor": m_floor.LOCAL_FLOOR_FACTOR,
    }


@dataclass(frozen=True)
class Reflag:
    """The flag one store gets under the rule, and what it changes."""

    #: The new flag, one per row of the store.
    is_weak: np.ndarray
    #: Rows that turn weak, and rows weak before that are kept now.
    turned_weak: int
    turned_kept: int
    #: The store's new ``stitch_overlaps``, or None where it records none.
    overlaps: list | None
    #: What it was computed from (:func:`snapshot`), to tell at the write
    #: whether the store still holds it.
    inputs: dict

    @property
    def changed(self) -> bool:
        return bool(self.turned_weak or self.turned_kept)


#: The store's variables the flag and the overlaps are computed from, and
#: the flag they replace.
_VARIABLES = (
    "mz",
    "sum_peak_heights",
    "signal_to_noise",
    "polarity",
    "is_weak",
    "is_satellite",
    "stream",
    "scan_stream",
)


def snapshot(store, props: dict) -> dict:
    """Everything the flag and the overlaps are computed from, read once.

    A store opened by ``mascope_file.io.load_array`` is lazy: each
    ``.values`` reads the disk again. So the computation takes its arrays
    from here, and the write compares a fresh snapshot against this one: a
    detection or a calibration that lands while the floor is computed is
    caught.

    :param store: A raw Orbitrap file's whole peak store.
    :param props: The file's ``.props``: the calibration the overlaps place
        each stream's peaks by.
    """
    found = {
        name: np.asarray(store[name].values)
        for name in _VARIABLES
        if name in store.variables
    }
    found["streams"] = m_compute.peak_store_streams(store)
    found["records_overlaps"] = m_stitch.STITCH_OVERLAPS_ATTR in store.attrs
    found["mz_calibration"] = props.get("mz_calibration")
    return found


def _json(value):
    """A value as the store's attributes hand it back: JSON."""
    return json.loads(json.dumps(value))


def recompute(store, props: dict) -> Reflag:
    """The weak flag of one store under the rule.

    :param store: A raw Orbitrap file's whole peak store, weak and satellite
        peaks included (``mascope_file.io.load_array``).
    :param props: The file's ``.props``, for the calibration its streams'
        peaks carry.
    :raises KeyError: If the store lacks a variable the rule reads.
    :return: The flag, and the overlaps of a per-stream store that records
        them, read among the peaks the new flag keeps.
    """
    inputs = snapshot(store, props)
    mz = inputs["mz"]
    heights = inputs["sum_peak_heights"]
    keys = inputs["streams"]
    # One spectrum per stream for a store detected per stream, else one per
    # polarity: OrbiPeakDetector._flag_weak_peaks
    spectrum = inputs["stream"] if keys else inputs["polarity"]
    is_weak = (
        inputs["signal_to_noise"] < m_peak.SIGNAL_TO_NOISE_THRESHOLD
    ) | m_peak.below_local_floor(mz, heights, spectrum)
    before = inputs["is_weak"].astype(bool)

    overlaps = None
    if keys and inputs["records_overlaps"]:
        stream = inputs["stream"]
        # A stream's reading takes its polarity and its scan ranges, which
        # its key states as the census does (four decimals, as the map
        # reads an edge)
        streams = [
            {"signature": parse_stream_key(key).scan_filter.signature()} for key in keys
        ]
        overlaps = m_stitch.overlap_readings(
            streams,
            mz,
            stream,
            heights,
            ~(is_weak | inputs["is_satellite"].astype(bool)),
            np.bincount(inputs["scan_stream"], minlength=len(keys)),
            calibration=m_factor.stream_factors(inputs["mz_calibration"], keys)[stream],
        )
    return Reflag(
        is_weak=is_weak,
        turned_weak=int(np.count_nonzero(is_weak & ~before)),
        turned_kept=int(np.count_nonzero(~is_weak & before)),
        overlaps=overlaps,
        inputs=inputs,
    )


def read(filename: str) -> Reflag | None:
    """The new flag of one file's store, or None where it has no store.

    :raises Exception: If the store or the props cannot be read.
    """
    store = _load_store(filename)
    if store is None:
        return None
    return recompute(store, m_io.read_props(filename))


def _write_overlaps(filename: str, overlaps: list) -> None:
    path = m_name.filename_to_zarr_path(filename, "peak_timeseries")
    with m_io.zarr_write_lock(path):
        group = m_io.open_zarr_store(path, mode="r+")
        group.attrs[m_stitch.STITCH_OVERLAPS_ATTR] = _json(overlaps)
        zarr.consolidate_metadata(path)


def _record_of(result: str, reflag: Reflag | None = None) -> dict:
    return m_reflag.record_of(rule(), result, reflag)


def write(filename: str, reflag: Reflag) -> None:
    """Write a store's new flag and its overlaps, where it still holds what
    they were computed from, and record the file.

    Under the file's detection lock, which a detection and a calibration of
    the file take as well (``mascope_file.io.peak_detection_lock_path``):
    the store, and the calibration in the props, are compared against what
    the flag was computed from under it. The overlaps are written first and
    the flag after them, so the flag is what tells a later run the file is
    done: a write that stops after the overlaps leaves the flag as it was,
    and the next run reads the file again and writes both. The record is
    last, under the same lock, since a calibration writes the props under it.

    :raises Moved: If the store or its calibration changed since it was read.
    :raises TimeoutError: If a detection or a calibration of the file held
        it for longer than ``mascope_file.io.ZARR_PROCESS_LOCK_TIMEOUT``.
    """
    with m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)):
        store = _load_store(filename)
        if store is None or not _same(
            snapshot(store, m_io.read_props(filename)), reflag.inputs
        ):
            raise Moved(filename)
        if reflag.overlaps is not None:
            _write_overlaps(filename, reflag.overlaps)
        m_io.write_peak_variable(filename, "is_weak", reflag.is_weak)
        m_io.update_props(filename, {RECORD_FIELD: _record_of(CHANGED, reflag)})


def _record(filename: str, result: str) -> None:
    """Record that a file was read under the rule and left as it was, or
    could not be read; under its detection lock, as :func:`write` records."""
    with m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)):
        m_io.update_props(filename, {RECORD_FIELD: _record_of(result)})


def _is_raw(filename: str) -> bool:
    """Whether a file is a raw Orbitrap file, asked without opening it."""
    try:
        return m_name.get_sample_file_type(filename) == ORBITRAP_RAW
    except Exception:  # noqa: BLE001
        return False


def is_current(props: dict, retry: bool = False) -> bool:
    """Whether a file was read under the rule of this build already.

    :param props: Its ``.props``.
    :param retry: Whether a file that could not be read is read again.
    """
    return m_reflag.is_current(props, RECORD_FIELD, rule(), retry)


async def _candidates() -> list[dict]:
    return await m_reflag.candidates(ORBITRAP)


async def survey(
    candidates: list[dict],
    read_props: Callable[[str], dict | None],
    is_raw: Callable[[str], bool],
    has_store: Callable[[str], bool],
    limit: int | None = None,
    retry: bool = False,
) -> tuple[list[dict], Counter]:
    """The files to read, and counts for the candidates left out
    (``_reflag_weak_peaks.survey``): a file that is not a raw Orbitrap file
    is counted as ``not_raw``.

    :param is_raw: Whether a file is a raw Orbitrap file, or a stand-in.
    """
    return await m_reflag.survey(
        candidates,
        read_props,
        lambda filename: None if is_raw(filename) else "not_raw",
        has_store,
        is_current,
        limit,
        retry,
    )


def _tally(found: Reflag, counts: Counter) -> None:
    if found.overlaps is not None:
        counts["overlaps"] += 1


async def reflag(
    pending: list[dict],
    read_store: Callable[[str], Reflag | None],
    write_store: Callable[[str, Reflag], None] | None,
    record: Callable[[str, str], None] | None,
    samples_of: Callable[[str], Awaitable[tuple[list[str], list[str]]]],
    queue_rematch: Callable[[list[str]], Awaitable[None]] | None,
    remove_matches: Callable[[list[str]], Awaitable[None]] | None,
) -> Outcome:
    """Read each pending file's store, and write what changed
    (``_reflag_weak_peaks.reflag``). A per-stream store whose overlaps are
    computed again is counted as ``overlaps``.

    :param read_store: :func:`read`, or a stand-in, run in a worker thread.
    :param write_store: :func:`write`, a stand-in, or None.
    :param record: :func:`_record`, a stand-in, or None.
    """
    return await m_reflag.reflag(
        pending,
        m_reflag.in_thread(read_store),
        write_store,
        record,
        samples_of,
        queue_rematch,
        remove_matches,
        tally=_tally,
    )


async def run() -> None:
    """Find the raw Orbitrap stores not yet read under the rule, and flag
    their peaks by it."""
    dry_run = os.environ.get("DRY_RUN") == "1"
    retry = os.environ.get("REFLAG_RETRY") == "1"
    limit = _limit()
    await configure_database_engine()

    candidates = await _candidates()
    if not candidates:
        runtime.logger.info("No Orbitrap files.")
        return
    runtime.logger.info(f"Orbitrap files: {len(candidates)}")

    pending, surveyed = await survey(
        candidates, _read_props, _is_raw, has_store, limit, retry
    )
    capped = surveyed["surveyed"] < len(candidates) or surveyed["beyond_cap"] > 0
    m_reflag.log_survey(
        surveyed,
        len(candidates),
        len(pending),
        f"not a raw Orbitrap file {surveyed['not_raw']}",
        dry_run,
    )
    if not pending:
        runtime.logger.info("Nothing left to do.")
        return

    if dry_run:
        outcome = await reflag(pending, read, None, None, _samples_of, None, None)
    else:
        outcome = await reflag(
            pending,
            read,
            write,
            _record,
            _samples_of,
            _queue_rematch,
            _remove_matches,
        )
    m_reflag.log_outcome(
        "REFLAG ORBITRAP WEAK PEAKS COMPLETE",
        len(pending),
        outcome,
        dry_run,
        retry,
        limit,
        capped,
        changed_also=(
            f", stitch overlaps of {outcome.counts['overlaps']} computed again"
        ),
    )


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
