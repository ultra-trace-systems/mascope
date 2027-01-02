"""
Maintenance script to flag the peaks of TOF files weak by their height above
the baseline, in the peak stores written before that rule existed.

A TOF peak is weak when its signal-to-noise is under
``SIGNAL_TO_NOISE_THRESHOLD``, or when it stands less than that many times
its noise above the baseline it was fitted on (``mascope_signal.baseline``,
#3782). The peak fit has no baseline term, and on a spectrum whose baseline
sits above zero it tiles unit masses with peaks that are only a fit to it.
The flag is set when a file's peaks are detected, so every store written
before the rule keeps its earlier flag until its file is detected again, and
the peak list, calibration and matching read those tiles as peaks.

**What the rule reads.** Where the Orbitrap floor reads the store alone, this
rule reads the spectrum: the file's summed spectrum, its instrument
functions, and the peaks' positions and heights on the axis they were fitted
on. The flag is computed by the detector's own functions
(``mascope_signal.peak.tof_signal_to_noise`` and ``tof_weak_peaks``), so it
is the flag a detection sets, and ``is_weak`` is written back only to a store
where it differs. No peak is fitted again, and the peaks keep their ids.

* **The spectrum** is the file's cached full sum signal: the one detection
  fitted, moved by every calibration apply since. A file with none cached is
  refused. One summed again from its ``data.h5`` is on the axis the
  instrument recorded, which is not where an apply put the peaks.
* **The instrument functions** are the file's, read as detection reads them
  (``read_instrument_functions``).
* **The axis the peaks were fitted on** (#3787). A TOF fit is absolute: an
  apply writes every cached sum signal's axis, and the peaks' m/z, from the
  TOF index and the fit's coefficients alone. So where the peaks' m/z are
  exactly what the record's coefficients give their TOF index, bit for bit,
  an apply landed since they were detected, and they were fitted on an axis
  before it: the one the instrument recorded (``FullSpectra/MassAxis`` in
  ``data.h5``, from where the converter's cut at 10 Th ends), for a file
  detected and then calibrated, as a file is ingested. Otherwise they were
  fitted on the cached axis. Either way the peaks are put on that axis by
  their TOF index, which no apply changes.
* **A check that it is that axis.** On the axis a fit was made on, the
  heights it listed are the linear least squares of the spectrum on the
  peaks' shapes, unit mass by unit mass
  (``mascope_signal.baseline.fitted_heights``), but for a fit that stopped
  short of its optimum. On another axis the unit masses cut the spectrum
  elsewhere, and they are not. The test reads the share of the peaks it can
  judge (those whose baseline varies) that are further from their
  least-squares height than the noise of their baseline. Where both axes
  could be the one, the one with the lower share is taken, if that is no
  more than :data:`AXIS_MISMATCH_SHARE_OF_TWO`. Where only one could be,
  there is nothing to compare it with, and it is held to the stricter
  :data:`AXIS_MISMATCH_SHARE`. A file no axis matches is refused, with the
  shares: its instrument functions may have changed since it was detected,
  or it was detected on an axis no record keeps (calibrated, detected again,
  then calibrated again). **Detect peaks** flags it afresh, with new peak
  ids.

**The signal-to-noise.** The flag takes the signal-to-noise of this build,
read on the axis the peaks were fitted on, as a detection computes it before
it flags. The stored column is left as it is. An older store's was read
another way, and the cutoff is set on today's: until 2026-10-16 the noise
was the spread of the spectrum around the peak, its own wings and its
neighbours included, so that a strong peak beside a stronger one read near
zero. The run counts the files whose stored column differs from today's.

**What else a new flag changes.**

* The matches of a file's samples were made on the old peak list. Before
  the flag is written, every batch holding a sample of a file whose flag
  changed is set to ``rematch`` and every match of those samples is
  removed, as a calibration apply does for its file. A batch in
  ``rematch`` shows that it is out of date, and its status icon or
  **Refresh matches** computes the matches its samples lack: all of them,
  on the new list. A run that stops before the write leaves nothing worse
  than a rematch on the same peaks, and the file is read again.
* The calibration is left as it was fit, on the peaks it had then: this
  writes no fit. **Recalibrate** in a batch's context menu fits its files
  again on the new peak list. Run this before a fleet re-calibration of TOF
  files (``recalibrate_tof``), so that its fits are made on the peaks the
  flag keeps.

**TOF files with their ``data.h5``** (``tof_h5``) only. A TOF file stored as
zarr alone (``tof_zarr``, from before the converter kept the ``.h5``) is
counted apart and left as it is: it has no recorded axis to compare with.

**Bounded and resumable**, as the Orbitrap reflag is
(``reflag_orbitrap_weak_peaks``). Every file read is recorded in its
``.props`` with the rule's parameters, whatever came of it, so a later run
moves past it; ``REFLAG_LIMIT`` caps how many files one run reads. Run it
again until it reports nothing left to do. A change of the rule's parameters
reaches every file again. ``REFLAG_RETRY=1`` reads again the files a run
could not read or refused.

A file is read under its detection lock, which an apply holds across all of
its writes, so the props, the axes and the peaks it reads are of one fit.
The flag is computed outside the lock and written under it, only where the
store and the calibration in the props still hold what was read: a
detection or a calibration of the file that landed in between is counted as
moved, and the file is read again by the next run. The record is written
after the flag. A file with no peak store yet is not offered: it gets the
rule when its peaks are detected.

``DRY_RUN=1`` reads the same files and writes nothing: per file whose flag
would change, how many peaks would turn weak (and kept), on which axis, how
many samples would have their matches removed and how many batches would be
set to rematch, with the totals per instrument and the files refused, by
reason.

**Undoing it.** The pre-script ``pg_dump`` covers the batch statuses and
the matches; the flags are in the filestore. The flag before the rule was
the stored signal-to-noise under the cutoff, and this leaves that column as
it was, so it can be computed back from it if ever needed.

Usage:
    DRY_RUN=1 mascope prod db script run reflag_tof_weak_peaks
    mascope prod db script run reflag_tof_weak_peaks

    REFLAG_LIMIT=2000 mascope prod db script run reflag_tof_weak_peaks
    REFLAG_RETRY=1 mascope prod db script run reflag_tof_weak_peaks

Date: 2026-12-02
Issue: #3787
"""

import asyncio
import math
import os
from collections import Counter
from dataclasses import dataclass
from typing import Awaitable, Callable

import numpy as np

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.baseline as m_baseline
import mascope_signal.compute as m_compute
import mascope_signal.peak as m_peak
from mascope_backend.db import configure_database_engine
from mascope_backend.db.scripts import _reflag_weak_peaks as m_reflag
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import without_audience
from mascope_tofwerk.calibration import tof_to_mass
from mascope_tofwerk.tofwerk import DEFAULT_NONSENSE_MZ, open_h5_file


#: The props field recording that a file was read under the rule, and what
#: came of it. Written by this script alone; nothing reads it but this
#: script.
RECORD_FIELD = "tof_weak_flag_reflag"

#: The instrument class whose files carry the rule.
TOF = "tof"

#: The sample file type read: a TOF file whose ``data.h5`` is kept.
TOF_H5 = "tof_h5"

#: The legacy type counted apart: a TOF file stored as zarr alone.
TOF_ZARR = "tof_zarr"

#: The share of the peaks an axis may miss and still be the one they were
#: fitted on (:func:`axis_matches`), for a file with one candidate axis. On
#: the eight files #3787 measured, the axis a file was fitted on missed 0.1
#: to 0.4 per cent of them, by more than their baseline's noise, and a wrong
#: axis 2.2 to 22.9 per cent: an unconverged fit misses a few on the right
#: one. The bound sits in that gap, which rests on those eight files.
AXIS_MISMATCH_SHARE = 0.01

#: The same for a file with two candidate axes, of which the better one is
#: taken (:func:`choose_axis`). On production files there is no such gap: the
#: right axis's share is one continuous spread, and 1 per cent cut through
#: its tail and refused 5,249 files. On the 96 of them sampled, from four
#: instruments, the better axis gave the flag a fresh detection gives on
#: every one of 139,212 peaks. So this bound is read from that tail, not from
#: a gap: it takes about 94 per cent of those files. What it still does is
#: refuse a file that was fitted on neither axis.
AXIS_MISMATCH_SHARE_OF_TWO = 0.03

#: Which axis a flag was computed on, as its record says it: the one the
#: instrument recorded, or the file's cached one.
RECORDED = "recorded"
CACHED = "cached"

#: What a file's read came to, as its record says it.
CHANGED = m_reflag.CHANGED
CURRENT = m_reflag.CURRENT
UNREADABLE = m_reflag.UNREADABLE
REFUSED = m_reflag.REFUSED

BadLimit = m_reflag.BadLimit
Moved = m_reflag.Moved
Refused = m_reflag.Refused
Outcome = m_reflag.Outcome
has_store = m_reflag.has_store


def rule() -> dict:
    """The parameters of the weak flag, as a file's record holds them: a
    file read under other parameters is read again. ``version`` counts
    changes in how the script reads a file that no parameter shows."""
    return {
        "signal_to_noise": m_peak.SIGNAL_TO_NOISE_THRESHOLD,
        "empty_baseline_share": m_baseline.EMPTY_BASELINE_SHARE,
        "segment_dmz": m_peak.DMZ,
        "window_dmz": m_peak.SNR_WINDOW_DMZ,
        "core_widths": m_peak.SNR_CORE_WIDTHS,
        "event_min_runs": m_peak.SNR_EVENT_MIN_RUNS,
        "axis_mismatch_share": AXIS_MISMATCH_SHARE,
        "axis_mismatch_share_of_two": AXIS_MISMATCH_SHARE_OF_TWO,
        "version": 1,
    }


@dataclass(frozen=True)
class Reflag:
    """The flag one store gets under the rule, and what it changes."""

    #: The new flag, one per row of the store.
    is_weak: np.ndarray
    #: Rows that turn weak, and rows weak before that are kept now.
    turned_weak: int
    turned_kept: int
    #: The axis the flag was computed on: :data:`RECORDED` or :data:`CACHED`.
    axis: str
    #: Whether the store's ``signal_to_noise`` differs from this build's.
    stale_signal_to_noise: bool
    #: What it was computed from (:func:`snapshot`), to tell at the write
    #: whether the store still holds it.
    inputs: dict

    @property
    def changed(self) -> bool:
        return bool(self.turned_weak or self.turned_kept)


# --- what is read -------------------------------------------------------------


#: The store's variables the flag is computed from, and the flag it replaces.
_VARIABLES = ("mz", "tof", "sum_peak_heights", "signal_to_noise", "is_weak")


def snapshot(store, props: dict) -> dict:
    """What the flag is computed from, of the store and the props, read once.

    A store opened by ``mascope_file.io.load_array`` is lazy: each
    ``.values`` reads the disk again. So the computation takes its arrays
    from here, and the write compares a fresh snapshot against this one.

    :param store: A TOF file's whole peak store.
    :param props: The file's ``.props``: the calibration record.
    """
    found = {
        name: np.asarray(store[name].values)
        for name in _VARIABLES
        if name in store.variables or name in store.coords
    }
    found["mz_calibration"] = props.get("mz_calibration")
    return found


@dataclass(frozen=True)
class Spectrum:
    """The cached full sum signal of a file."""

    mz: np.ndarray
    signal: np.ndarray


def cached_spectrum(filename: str) -> Spectrum | None:
    """The file's cached full sum signal, or None where none is cached. Of
    the types it is stored in, as detection read it: the flag is computed on
    the same values."""
    cached = m_compute.cached_full_sum_signal(filename)
    if cached is None:
        return None
    return Spectrum(mz=np.asarray(cached.mz.values), signal=np.asarray(cached.values))


def recorded_axis(filename: str, size: int, record: dict | None) -> np.ndarray | None:
    """The m/z axis the instrument recorded, cut as the converter cuts it.

    The converter drops the samples under ``DEFAULT_NONSENSE_MZ`` from the
    start of the raw axis, so the stored axis is the raw one from the index
    where the cut ends: the raw axis's length less the stored one's. That is
    checked against the cut itself, and against the offset the record
    carries where it carries one (``acquisition_axis``).

    :param size: The length of the cached axis.
    :param record: The file's calibration record.
    :return: The axis, of the raw file's own type, or None where the file
        has no ``data.h5`` or its axis does not end where the cut says.
    """
    try:
        path = m_name.filename_to_datafile_path(filename)
    except FileNotFoundError:
        return None
    if not path or not os.path.exists(path):
        return None
    with open_h5_file(path) as h5_file:
        raw = np.asarray(h5_file["FullSpectra"]["MassAxis"][:])
    offset = raw.size - size
    if offset < 0 or size == 0:
        return None
    axis = raw[offset:]
    if not (np.all(axis >= DEFAULT_NONSENSE_MZ)):
        return None
    if offset > 0 and not raw[offset - 1] < DEFAULT_NONSENSE_MZ:
        return None
    carried = ((record or {}).get("acquisition_axis") or {}).get("raw_index_offset")
    if carried is not None and carried != offset:
        return None
    return axis


def _formula(index: np.ndarray, record: dict) -> np.ndarray:
    """The m/z an apply writes for a TOF index, as it computes them."""
    return np.asarray(tof_to_mass(index, record["mode"], record["par"]))


def _moved_the_axis(record: dict | None) -> bool:
    from mascope_backend.api.controllers.calibration.calibration_controller import (
        previous_fit_moved_the_axis,
    )

    return previous_fit_moved_the_axis(record)


def _applied_since(inputs: dict, record: dict | None) -> bool:
    """Whether an apply landed since the peaks were detected: their m/z are
    what the record gives their TOF index, as an apply writes them, bit for
    bit. A detection's are where the fit put them, which no formula does."""
    mz = inputs["mz"]
    if record is None or not _moved_the_axis(record) or mz.size == 0:
        return False
    return np.array_equal(_formula(inputs["tof"], record).astype(mz.dtype), mz)


# --- which axis -------------------------------------------------------------------


@dataclass(frozen=True)
class AxisFit:
    """How the stored heights sit on one axis (:func:`axis_fit`)."""

    #: Peaks whose baseline varies, which the test can judge.
    judged: int
    #: Of those, peaks further from their least-squares height than the
    #: noise of their baseline.
    mismatched: int

    @property
    def share(self) -> float:
        return self.mismatched / self.judged if self.judged else math.nan

    def describe(self) -> str:
        return f"{self.mismatched} of {self.judged} peaks off"


def axis_fit(
    mz_axis: np.ndarray,
    signal: np.ndarray,
    peak_mzs: np.ndarray,
    peak_heights: np.ndarray,
    resolution_function: Callable,
    peak_shape: dict,
) -> AxisFit:
    """How far the stored heights are from the least-squares heights of the
    peaks' shapes on an axis, in the noise of each peak's baseline.

    :param mz_axis: The axis, sorted.
    :param signal: The summed spectrum on it.
    :param peak_mzs: The peaks' positions on it.
    :param peak_heights: Their stored heights.
    """
    if peak_mzs.size == 0:
        return AxisFit(0, 0)
    least_squares = m_baseline.fitted_heights(
        mz_axis,
        signal,
        peak_mzs,
        resolution_function(peak_mzs),
        peak_shape,
        m_peak.DMZ,
    )
    _, spreads = m_baseline.baseline_around(
        mz_axis,
        signal,
        peak_mzs,
        m_peak.baseline_half_windows(peak_mzs, resolution_function),
    )
    judged = (spreads > 0) & np.isfinite(least_squares) & np.isfinite(peak_heights)
    off = np.abs(peak_heights - least_squares) > spreads
    return AxisFit(int(np.count_nonzero(judged)), int(np.count_nonzero(judged & off)))


def axis_matches(fit: AxisFit, bound: float) -> bool:
    """Whether the peaks can have been fitted on the axis: no more than
    ``bound`` of those judged are off, rounded up to a whole peak."""
    return m_reflag.share_at_most(fit.mismatched, fit.judged, bound)


def choose_axis(fits: dict[str, AxisFit]) -> str | Refused:
    """The axis the peaks were fitted on, of those they could have been.

    One candidate is the axis the file's provenance gives, and the test is a
    check on it, at :data:`AXIS_MISMATCH_SHARE`. Of two, the better one is
    taken, if it is within :data:`AXIS_MISMATCH_SHARE_OF_TWO`; one that
    judges no peak cannot tell them apart. A tie goes to the recorded axis,
    the first a file's peaks are detected on.

    :param fits: Each candidate's :class:`AxisFit`, by :data:`RECORDED` or
        :data:`CACHED`, in that order.
    :return: The axis, or why none is taken.
    """
    bound = AXIS_MISMATCH_SHARE if len(fits) == 1 else AXIS_MISMATCH_SHARE_OF_TWO
    matching = {name: fit for name, fit in fits.items() if axis_matches(fit, bound)}
    shares = ", ".join(f"{name}: {fit.describe()}" for name, fit in fits.items())
    if not matching:
        if len(fits) == 1 and CACHED in fits:
            return Refused(
                "not fitted on its cached axis",
                f"its heights are not the fit's on its cached axis ({shares})",
            )
        return Refused(
            "fitted on neither axis",
            f"its heights are not the fit's on either axis ({shares})",
        )
    if len(fits) == 1:
        return next(iter(matching))
    judged = {name: fit for name, fit in matching.items() if fit.judged}
    if not judged:
        return Refused(
            "axis cannot be told",
            f"no peak's baseline varies, which the axis test reads ({shares})",
        )
    return min(judged, key=lambda name: (judged[name].share, name != RECORDED))


# --- the flag ---------------------------------------------------------------------


def recompute(
    inputs: dict,
    spectrum: Spectrum,
    raw_axis: np.ndarray | None,
    instrument_functions: tuple[dict, Callable],
) -> Reflag | Refused:
    """The weak flag of one store under the rule.

    :param inputs: The store and the record (:func:`snapshot`).
    :param spectrum: The file's cached full sum signal.
    :param raw_axis: The axis the instrument recorded, or None where it is
        not known (:func:`recorded_axis`).
    :param instrument_functions: The file's peak shape and resolution
        function.
    :return: The flag, or why it is not computed.
    """
    peak_shape, resolution_function = instrument_functions
    record = inputs["mz_calibration"]
    cached = spectrum.mz
    index = np.arange(cached.size)

    # The cached signal and the store move together only where the cached
    # axis is what the record gives, or what the instrument recorded for a
    # file no fit has moved: anything else was put there some other way
    if _moved_the_axis(record):
        if not np.array_equal(_formula(index, record).astype(cached.dtype), cached):
            return Refused(
                "cached axis not its record's",
                "its cached sum signal is not on the axis its calibration record gives",
            )
    elif raw_axis is not None and not np.array_equal(
        raw_axis.astype(cached.dtype), cached
    ):
        return Refused(
            "cached axis not the recorded one",
            "no fit moved its axis, yet its cached sum signal is not on the "
            "axis the instrument recorded",
        )

    heights = inputs["sum_peak_heights"]
    tof = inputs["tof"]
    if _applied_since(inputs, record):
        axes = {CACHED: cached}
        if raw_axis is not None:
            axes = {RECORDED: raw_axis.astype(cached.dtype), CACHED: cached}
        positions = {
            name: np.interp(tof, index, axis.astype(np.float64))
            for name, axis in axes.items()
        }
    else:
        axes = {CACHED: cached}
        positions = {CACHED: inputs["mz"]}

    fits = {
        name: axis_fit(
            axes[name],
            spectrum.signal,
            positions[name],
            heights,
            resolution_function,
            peak_shape,
        )
        for name in axes
    }
    chosen = choose_axis(fits)
    if isinstance(chosen, Refused):
        if RECORDED not in axes and _applied_since(inputs, record):
            return Refused(
                "recorded axis unknown",
                "it was calibrated since its peaks were detected, and the "
                f"axis its instrument recorded cannot be read ({chosen.detail})",
            )
        return chosen

    axis, peak_mzs = axes[chosen], positions[chosen]
    signal_to_noise = m_peak.tof_signal_to_noise(
        axis, spectrum.signal, peak_mzs, heights, resolution_function
    )
    is_weak = m_peak.tof_weak_peaks(
        axis,
        spectrum.signal,
        peak_mzs,
        heights,
        signal_to_noise,
        resolution_function,
        peak_shape,
    )
    stored = inputs.get("signal_to_noise")
    stale = stored is None or not np.allclose(
        np.asarray(stored, np.float64), signal_to_noise, equal_nan=True
    )
    before = inputs.get("is_weak")
    before = (
        np.zeros(is_weak.shape, dtype=bool) if before is None else before.astype(bool)
    )
    return Reflag(
        is_weak=is_weak,
        turned_weak=int(np.count_nonzero(is_weak & ~before)),
        turned_kept=int(np.count_nonzero(~is_weak & before)),
        axis=chosen,
        stale_signal_to_noise=bool(stale),
        inputs=inputs,
    )


def read(
    filename: str, instrument_functions: tuple[dict, Callable]
) -> Reflag | Refused | None:
    """The new flag of one file's store, or why it is not computed, or None
    where it has no store.

    The store, the props and the cached signal are read under the file's
    detection lock, which an apply holds across its writes: read in between,
    the props would hold one fit and the axes another. The flag is computed
    outside it.

    :raises Exception: If the store, the props or the raw file cannot be
        read.
    """
    with m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)):
        store = m_reflag.load_store(filename)
        if store is None:
            return None
        inputs = snapshot(store, m_io.read_props(filename))
        spectrum = cached_spectrum(filename)
    if spectrum is None:
        return Refused(
            "no cached sum signal",
            "it has no cached sum signal, and one summed again is on the "
            "axis the instrument recorded",
        )
    raw_axis = recorded_axis(filename, spectrum.mz.size, inputs["mz_calibration"])
    return recompute(inputs, spectrum, raw_axis, instrument_functions)


def _record_of(result: str, found: Reflag | Refused | None = None) -> dict:
    extra = {"axis": found.axis} if isinstance(found, Reflag) else None
    return m_reflag.record_of(rule(), result, found, extra)


def write(filename: str, reflag: Reflag) -> None:
    """Write a store's new flag, where it still holds what the flag was
    computed from, and record the file.

    Under the file's detection lock, which a detection and a calibration of
    the file take as well (``mascope_file.io.peak_detection_lock_path``):
    the store, and the calibration in the props, are compared against what
    the flag was computed from under it. The record is last, so a write
    that stops before it is done again by the next run.

    :raises Moved: If the store or its calibration changed since it was read.
    :raises TimeoutError: If a detection or a calibration of the file held
        it for longer than ``mascope_file.io.ZARR_PROCESS_LOCK_TIMEOUT``.
    """
    with m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)):
        store = m_reflag.load_store(filename)
        if store is None or not m_reflag.same(
            snapshot(store, m_io.read_props(filename)), reflag.inputs
        ):
            raise Moved(filename)
        m_io.write_peak_variable(filename, "is_weak", reflag.is_weak)
        m_io.update_props(filename, {RECORD_FIELD: _record_of(CHANGED, reflag)})


def _record(filename: str, result: str, refused: Refused | None = None) -> None:
    """Record that a file was read under the rule and left as it was, could
    not be read, or was refused; under its detection lock, as :func:`write`
    records."""
    with m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)):
        m_io.update_props(filename, {RECORD_FIELD: _record_of(result, refused)})


# --- the run ----------------------------------------------------------------------


def left_out(filename: str) -> str | None:
    """What a TOF file is counted as when it is not read, asked without
    opening it: ``tof_zarr``, or ``other`` for one whose type cannot be
    told. None for a file that is read."""
    try:
        kind = m_name.get_sample_file_type(filename)
    except Exception:  # noqa: BLE001
        return "other"
    if kind == TOF_H5:
        return None
    return TOF_ZARR if kind == TOF_ZARR else "other"


def is_current(props: dict, retry: bool = False) -> bool:
    """Whether a file was read under the rule of this build already.

    :param props: Its ``.props``.
    :param retry: Whether a file that could not be read, or was refused, is
        read again.
    """
    return m_reflag.is_current(props, RECORD_FIELD, rule(), retry)


async def survey(
    candidates: list[dict],
    read_props: Callable[[str], dict | None],
    left_out: Callable[[str], str | None],
    has_store: Callable[[str], bool],
    limit: int | None = None,
    retry: bool = False,
) -> tuple[list[dict], Counter]:
    """The files to read, and counts for the candidates left out
    (``_reflag_weak_peaks.survey``)."""
    return await m_reflag.survey(
        candidates, read_props, left_out, has_store, is_current, limit, retry
    )


def reader(
    functions_of: Callable[[str], Awaitable[tuple[dict, Callable]]],
    read: Callable[[str, tuple[dict, Callable]], Reflag | Refused | None],
) -> Callable[[dict], Awaitable[Reflag | Refused | None]]:
    """How the run reads a candidate: its instrument functions from the
    database, then its store in a worker thread."""

    async def read_store(candidate: dict):
        filename = candidate["filename"]
        functions = await functions_of(filename)
        return await asyncio.to_thread(read, filename, functions)

    return read_store


async def _instrument_functions(filename: str) -> tuple[dict, Callable]:
    from mascope_backend.api.new.instrument_configs.lib import (
        read_instrument_functions,
    )

    return await read_instrument_functions(filename=filename)


def _describe(found: Reflag) -> str:
    return f", on its {found.axis} axis"


def _tally(found: Reflag, counts: Counter) -> None:
    counts[f"on_{found.axis}"] += 1


async def reflag(
    pending: list[dict],
    read_store: Callable[[dict], Awaitable[Reflag | Refused | None]],
    write_store: Callable[[str, Reflag], None] | None,
    record: Callable[..., None] | None,
    samples_of: Callable[[str], Awaitable[tuple[list[str], list[str]]]],
    queue_rematch: Callable[[list[str]], Awaitable[None]] | None,
    remove_matches: Callable[[list[str]], Awaitable[None]] | None,
) -> Outcome:
    """Read each pending file's store, and write what changed
    (``_reflag_weak_peaks.reflag``). A changed file is counted by the axis
    its flag was computed on, ``on_recorded`` or ``on_cached``; every file
    read whose stored signal-to-noise differs from this build's, as
    ``stale_signal_to_noise``.

    :param read_store: :func:`reader`, or a stand-in.
    :param write_store: :func:`write`, a stand-in, or None.
    :param record: :func:`_record`, a stand-in, or None.
    """
    stale = Counter()

    async def read_counting(candidate: dict):
        found = await read_store(candidate)
        if isinstance(found, Reflag) and found.stale_signal_to_noise:
            stale["stale_signal_to_noise"] += 1
        return found

    outcome = await m_reflag.reflag(
        pending,
        read_counting,
        write_store,
        record,
        samples_of,
        queue_rematch,
        remove_matches,
        describe=_describe,
        tally=_tally,
    )
    outcome.counts.update(stale)
    return outcome


async def run() -> None:
    """Find the TOF stores not yet read under the rule, and flag their peaks
    by it."""
    dry_run = os.environ.get("DRY_RUN") == "1"
    retry = os.environ.get("REFLAG_RETRY") == "1"
    limit = m_reflag.limit()
    await configure_database_engine()

    candidates = await m_reflag.candidates(TOF)
    if not candidates:
        runtime.logger.info("No TOF files.")
        return
    runtime.logger.info(f"TOF files: {len(candidates)}")

    pending, surveyed = await survey(
        candidates, m_reflag.read_props, left_out, has_store, limit, retry
    )
    capped = surveyed["surveyed"] < len(candidates) or surveyed["beyond_cap"] > 0
    m_reflag.log_survey(
        surveyed,
        len(candidates),
        len(pending),
        f"stored as zarr alone (tof_zarr, left as they are) {surveyed[TOF_ZARR]}, "
        f"of no type read {surveyed['other']}",
        dry_run,
    )
    if not pending:
        runtime.logger.info("Nothing left to do.")
        return

    read_store = reader(_instrument_functions, read)
    if dry_run:
        outcome = await reflag(
            pending, read_store, None, None, m_reflag.samples_of, None, None
        )
    else:
        outcome = await reflag(
            pending,
            read_store,
            write,
            _record,
            m_reflag.samples_of,
            m_reflag.queue_rematch,
            m_reflag.remove_matches,
        )
    counts = outcome.counts
    m_reflag.log_outcome(
        "REFLAG TOF WEAK PEAKS COMPLETE",
        len(pending),
        outcome,
        dry_run,
        retry,
        limit,
        capped,
        changed_also=(
            f"; {counts['on_recorded']} on the axis the instrument recorded, "
            f"{counts['on_cached']} on the cached one"
        ),
    )
    if counts["stale_signal_to_noise"]:
        runtime.logger.info(
            f"Files whose stored signal-to-noise differs from this build's: "
            f"{counts['stale_signal_to_noise']}. The flag reads this build's; "
            f"the stored column is left as it is."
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
