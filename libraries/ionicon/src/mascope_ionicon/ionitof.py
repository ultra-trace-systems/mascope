"""
Reading the HDF5 files of IoniTOF, the acquisition software of Ionicon's
PTR-TOF instruments.

The functions that take a path have the names, the arguments and the return
shapes of the TOFWERK reader's (``mascope_tofwerk.tofwerk``), and its unit: ions
per second per time bin. IoniTOF stores ion counts per cycle, so they are divided
by the cycles' length (:func:`_cycle_length`) and there is no single-ion signal to
divide by.

A spectrum is one gzip chunk, and a file can hold a gigabyte of them, so they
are read one cycle at a time and never all at once.

IoniTOF calibrates again while it acquires (:mod:`mascope_ionicon.calibration`).
The functions here put every cycle on one axis, the file-level calibration's, and
move the counts of the cycles whose peaks moved (:mod:`mascope_ionicon.align`).

The format is the one ``docs/dev/ptr_tof_support.md`` records in section 2.
"""

import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache
from itertools import groupby
from pathlib import Path

import dask
import dask.array as da
import h5py
import numpy as np
import xarray as xr

from mascope_ionicon.align import STILL, Movement, Resampling, measure_movements
from mascope_ionicon.calibration import (
    CALIBRATION_SOURCES,
    STRING_ENCODING,
    MassCalibration,
    mz_axis,
    read_calibration,
)
from mascope_tofwerk.tofwerk import NoScansRecordedError, open_h5_file


_log = logging.getLogger(__name__)

INTENSITIES = "SPECdata/Intensities"
TIMES = "SPECdata/Times"

#: Seconds from the LabVIEW epoch, 1904-01-01 UTC, to the Unix epoch.
LABVIEW_TO_UNIX_S = 2_082_844_800

#: How far a spacing of the cycles may be from the stated cycle length, as a part
#: of it, and still agree with it.
CYCLE_LENGTH_TOLERANCE = 0.05


class UnknownLayoutError(ValueError):
    """An HDF5 file in no IoniTOF layout this reader knows. The message names
    what the file holds where the reader looked."""


@dataclass(frozen=True)
class _Layout:
    """
    Where one generation of IoniTOF keeps what the reader takes.

    Both known layouts keep the calibration in one of the same places
    (``mascope_ionicon.calibration.CALIBRATION_SOURCES``) and the settings in
    the same root attributes. They differ in ``SPECdata/Times``, which is what
    tells them apart.

    :param name: The layout's name in the design note.
    :param times_columns: How many columns ``SPECdata/Times`` has.
    :param labview_column: Which of them holds LabVIEW seconds.
    """

    name: str
    times_columns: int
    labview_column: int

    def labview_seconds(self, h5_file) -> np.ndarray:
        """The time of each row, in seconds since 1904-01-01 UTC."""
        return h5_file[TIMES][:, self.labview_column].astype(np.float64)

    def calibration(self, h5_file, rows: np.ndarray) -> MassCalibration:
        """The mass calibration of the recorded cycles."""
        calibration = read_calibration(h5_file, rows)
        if calibration is None:
            looked = ", ".join(source for source, _ in CALIBRATION_SOURCES)
            raise UnknownLayoutError(
                f"The IoniTOF file holds no mass calibration in {looked}; "
                f"{_found(h5_file)}."
            )
        return calibration

    def metadata(self, h5_file) -> dict[str, float | None]:
        """The settings the reader needs, None for one the file lacks."""
        return {
            "timebin_width_ps": _number(h5_file.attrs.get("Timebin width (ps)")),
            "stated_cycle_ms": _number(h5_file.attrs.get("Single Spec Duration (ms)")),
            "utc_offset_s": _number(h5_file.attrs.get("UTC_Offset")),
        }


_LAYOUTS = (
    # Relative cycle, absolute cycle, LabVIEW seconds, relative seconds.
    _Layout("acquisition", times_columns=4, labview_column=2),
    # Absolute cycle, LabVIEW seconds, seconds since the root's IC_StartTime.
    _Layout("reduced", times_columns=3, labview_column=1),
)


@dataclass(frozen=True)
class Acquisition:
    """
    What an IoniTOF file says of its acquisition, without its spectra.

    :param layout: The layout's name: ``"acquisition"`` or ``"reduced"``.
    :param n_bins: Time bins per spectrum, by the spectra's own shape.
    :param rows: The row of each recorded cycle in the file's datasets.
    :param dropped: How many rows were never written, and are left out.
    :param labview_s: Each recorded cycle's time, in seconds since 1904-01-01
        UTC. They rise: a cycle recorded after the clock was set back is timed by
        the clock as it ran before.
    :param cycle_s: The cycles' length [s], one for the file.
    :param calibration: The mass calibration, with the source it came from.
    :param timebin_width_ps: The width of a time bin [ps], or None when the file
        does not say.
    :param utc_offset_s: What to add to UTC for the instrument's local time [s],
        or None when the file does not say.
    """

    layout: str
    n_bins: int
    rows: np.ndarray
    dropped: int
    labview_s: np.ndarray
    cycle_s: float
    calibration: MassCalibration
    timebin_width_ps: float | None
    utc_offset_s: float | None

    @property
    def times(self) -> np.ndarray:
        """Each recorded cycle's time in seconds from the first one's."""
        return self.labview_s - self.labview_s[0]

    @property
    def start(self) -> datetime:
        """The first recorded cycle's time, as an aware datetime in the
        instrument's local time (UTC when the file gives no offset)."""
        zone = (
            UTC
            if self.utc_offset_s is None
            else timezone(timedelta(seconds=self.utc_offset_s))
        )
        return datetime.fromtimestamp(self.labview_s[0] - LABVIEW_TO_UNIX_S, tz=zone)

    def mz_axis(self) -> tuple[int, np.ndarray]:
        """The first time bin the reader keeps, and the m/z of it and of every
        later one under the file-level calibration."""
        return mz_axis(self.n_bins, *self.calibration.file_level)


def is_ionitof(h5_file) -> bool:
    """
    Whether an HDF5 file is IoniTOF's, by its content.

    It is when the root says so, or when it holds IoniTOF's spectra and not
    TofDaq's. A PTR file acquired through TOFWERK's TofDaq is not: its spectra
    are TofDaq's, and the TOFWERK reader reads them. :func:`is_ptr` says yes to
    both.

    :param h5_file: An open HDF5 file (``mascope_tofwerk.tofwerk.open_h5_file``).
    """
    if _text(h5_file.attrs.get("InstrumentType")).startswith("IoniTof"):
        return True
    return INTENSITIES in h5_file and "FullSpectra" not in h5_file


def is_ptr(h5_file) -> bool:
    """
    Whether an HDF5 file comes from a PTR instrument, whichever software wrote
    its spectra: whether ``AddTraces`` has a group of Ionicon's, ``PTR-*``.

    Only the group's name is asked for. What is inside differs between the
    layouts, and a file can have lost its attributes.

    :param h5_file: An open HDF5 file (``mascope_tofwerk.tofwerk.open_h5_file``).
    """
    traces = h5_file.get("AddTraces")
    return isinstance(traces, h5py.Group) and any(
        name.startswith("PTR-") and isinstance(traces.get(name), h5py.Group)
        for name in traces
    )


def read_acquisition(h5_file) -> Acquisition:
    """
    Read what an IoniTOF file says of its acquisition.

    :param h5_file: An open IoniTOF file (``mascope_tofwerk.tofwerk.open_h5_file``).
    :raises UnknownLayoutError: When the file is in no layout the reader knows.
    :raises NoScansRecordedError: When the file holds no recorded cycle.
    """
    layout = _layout_of(h5_file)
    spectra = h5_file[INTENSITIES]
    labview_s = layout.labview_seconds(h5_file)
    rows = _recorded_rows(spectra, labview_s)
    if labview_s[rows].min() < LABVIEW_TO_UNIX_S:
        raise UnknownLayoutError(
            f"Column {layout.labview_column + 1} of {TIMES} does not hold LabVIEW "
            f"seconds: it reads {labview_s[rows].min():g}; {_found(h5_file)}."
        )
    dropped = max(spectra.shape[0], labview_s.size) - rows.size
    if dropped:
        _log.info(
            "%s: %d of %d cycles were never written and are left out",
            Path(h5_file.filename).name,
            dropped,
            dropped + rows.size,
        )
    metadata = layout.metadata(h5_file)
    cycle_s = _cycle_length(metadata["stated_cycle_ms"], labview_s[rows], rows)
    rising_s, set_back = _on_one_clock(labview_s[rows], rows, cycle_s)
    if set_back:
        _log.info(
            "%s: the clock was set back %d time(s) during the acquisition; the "
            "cycles after that are timed by the clock as it ran before",
            Path(h5_file.filename).name,
            set_back,
        )
    return Acquisition(
        layout=layout.name,
        n_bins=spectra.shape[1],
        rows=rows,
        dropped=dropped,
        labview_s=rising_s,
        cycle_s=cycle_s,
        calibration=layout.calibration(h5_file, rows),
        timebin_width_ps=metadata["timebin_width_ps"],
        utc_offset_s=metadata["utc_offset_s"],
    )


def _text(value) -> str:
    """An attribute's text. IoniTOF stores a scalar as a one-element array."""
    if value is None or np.size(value) == 0:
        return ""
    first = np.ravel(value)[0]
    return first.decode(STRING_ENCODING) if isinstance(first, bytes) else str(first)


def _number(value) -> float | None:
    """An attribute's number, None when it is missing or not a finite one."""
    if value is None or np.size(value) == 0:
        return None
    number = float(np.ravel(value)[0])
    return number if np.isfinite(number) else None


def _found(h5_file) -> str:
    """What a file holds where the reader looks, for an error message."""
    parts = []
    for path in ("/", "AddTraces", "CALdata", "PROCESSED"):
        group = h5_file.get(path)
        if isinstance(group, h5py.Group):
            name = "the root" if path == "/" else path
            parts.append(f"{name} holds {', '.join(group) or 'nothing'}")
    for path in (INTENSITIES, TIMES):
        dataset = h5_file.get(path)
        shape = getattr(dataset, "shape", None)
        parts.append(f"{path} is {'missing' if shape is None else shape}")
    return "; ".join(parts)


def _layout_of(h5_file) -> _Layout:
    """The layout a file is in, by the columns of its cycle times."""
    spectra, times = h5_file.get(INTENSITIES), h5_file.get(TIMES)
    if all(isinstance(d, h5py.Dataset) and d.ndim == 2 for d in (spectra, times)):
        for layout in _LAYOUTS:
            if times.shape[1] == layout.times_columns:
                return layout
    raise UnknownLayoutError(
        f"The file is in no IoniTOF layout Mascope reads: {_found(h5_file)}."
    )


def _recorded_rows(spectra, labview_s: np.ndarray) -> np.ndarray:
    """
    The rows that were written, of a file whose acquisition may have been
    aborted or be still running.

    A row without a time was not written: LabVIEW seconds are never zero, unlike
    TofDaq's first scan time. Neither was a row at the end whose spectrum is all
    zero. An empty spectrum between others is a cycle like any other.
    """
    timed = labview_s[: spectra.shape[0]]
    rows = np.flatnonzero(np.isfinite(timed) & (timed != 0))
    while rows.size and not spectra[rows[-1]].any():
        rows = rows[:-1]
    if rows.size == 0:
        raise NoScansRecordedError(
            f"The file's {INTENSITIES} holds no recorded cycle; "
            "the acquisition is empty or was aborted."
        )
    return rows


def _cycle_length(
    stated_ms: float | None, times: np.ndarray, rows: np.ndarray
) -> float:
    """
    The length of a file's cycles [s]: the time each one's counts were collected
    in.

    The file states one length for all its cycles, and their spacing shows
    whether it holds. A cycle is never longer than its spacing, and a pause or a
    timestamp that came late makes a spacing longer. So the stated length stands
    when any spacing agrees with it. It also stands when their mean does, over
    which late timestamps and the ticks of a coarse clock even out. When none
    agrees, the cycles are not of the stated length, and the median of their
    spacings is.

    A pause between the only two cycles of a file reads as their length: nothing
    in the file tells the two apart.

    :param stated_ms: ``Single Spec Duration (ms)``, or None.
    :param times: The time of each recorded cycle [s].
    :param rows: Their rows. Cycles that were left out between two of them are
        part of the time between the two.
    """
    spacing = np.diff(times) / np.diff(rows)
    # A clock that was set back gives no length.
    spacing = spacing[spacing > 0]
    stated = stated_ms / 1000.0 if stated_ms and stated_ms > 0 else None
    if spacing.size == 0:
        if stated is None:
            raise ValueError(
                "The IoniTOF file does not say how long its cycles are: it has no "
                f"'Single Spec Duration (ms)', and {TIMES} does not give it."
            )
        return stated
    if stated is not None:
        seen = np.append(spacing, spacing.mean())
        if (np.abs(seen / stated - 1.0) <= CYCLE_LENGTH_TOLERANCE).any():
            return stated
    return float(np.median(spacing))


def _on_one_clock(
    times: np.ndarray, rows: np.ndarray, cycle_s: float
) -> tuple[np.ndarray, int]:
    """
    The cycles' times with every step back of the clock taken out, and how many
    there were.

    The cycles were recorded in the order of their rows, so a time that is not
    later than the one before it says that the clock was set back between the
    two. The later cycle is put where the cycles' length puts it, and the ones
    after it keep their distance from it.

    :param times: The time of each recorded cycle [s].
    :param rows: Their rows.
    :param cycle_s: The cycles' length [s].
    """
    spacing = np.diff(times)
    back = spacing <= 0
    shift = np.where(back, np.diff(rows) * cycle_s - spacing, 0.0)
    return times + np.append(0.0, np.cumsum(shift)), int(back.sum())


def _nearest(times: np.ndarray, wanted) -> np.ndarray:
    """The index of the cycle nearest each wanted time."""
    return np.searchsorted((times[1:] + times[:-1]) / 2, wanted)


def _cycles_between(
    times: np.ndarray, t_min: float | None, t_max: float | None
) -> slice:
    """The cycles from the one nearest ``t_min`` to the one nearest ``t_max``."""
    if t_min is not None and t_max is not None and t_min > t_max:
        raise ValueError(f"Invalid time range: {t_min} > {t_max}")
    first = 0 if t_min is None else int(_nearest(times, t_min))
    last = times.size - 1 if t_max is None else int(_nearest(times, t_max))
    return slice(first, last + 1)


def _movements(datafile_path: str, acquisition: Acquisition) -> tuple[Movement, ...]:
    """How far each recorded cycle's spectrum moved from the reference period's."""
    if len(acquisition.calibration.periods) == 1:
        return (STILL,) * acquisition.rows.size
    path = Path(datafile_path)
    stat = path.stat()
    return _measured_movements(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=16)
def _measured_movements(path: str, mtime_ns: int, size: int) -> tuple[Movement, ...]:
    """
    The movements of the cycles of a file, measured once.

    They are always measured on the whole file, so that a cycle is put in the
    same place whichever range of it is asked for.

    :param mtime_ns: The file's modification time: with its size, what tells a
        file that was written again from the one that was measured.
    """
    # Opened as _read_bins does, for its reason.
    with h5py.File(path, "r") as h5_file:
        acquisition = read_acquisition(h5_file)
        spectra = h5_file[INTENSITIES]
        movements = measure_movements(
            lambda cycle: spectra[acquisition.rows[cycle]],
            acquisition.calibration,
            acquisition.mz_axis()[0],
        )
    periods = acquisition.calibration.periods
    _log.info(
        "%s: the peaks moved in %d of %d cycles, over %d calibration periods",
        Path(path).name,
        sum(movement != STILL for movement in movements),
        len(movements),
        len(periods),
    )
    unconfirmed = [p for p in periods if not movements[p.start].agreed]
    if unconfirmed:
        _log.warning(
            "%s: how far the peaks moved in %d calibration periods is not clear, "
            "so their %d cycles are used as they are",
            Path(path).name,
            len(unconfirmed),
            sum(period.stop - period.start for period in unconfirmed),
        )
    return tuple(movements)


def _resampled_together(
    datafile_path: str, acquisition: Acquisition, cycles: np.ndarray, bins: slice
) -> Iterator[tuple[Resampling, list[int]]]:
    """
    The given cycles in runs that moved alike, each with what puts its spectra
    on the file's axis.

    :param cycles: The recorded cycles, as indices.
    :param bins: The time bins to return of each.
    """
    movements = _movements(datafile_path, acquisition)
    for movement, run in groupby(cycles.tolist(), key=movements.__getitem__):
        yield Resampling(movement, bins, acquisition.n_bins), list(run)


def _read_bins(
    path: str,
    row: int,
    bins: slice,
    n_bins: int,
    cycle_s: float,
    movement: Movement,
) -> np.ndarray:
    """One cycle's spectrum on the file's axis [ions/s per bin], for a lazy
    signal.

    Opened without the walk for references to other files that
    ``open_h5_file`` makes: :func:`get_signal` made it of this file, and it
    takes longer than reading a spectrum does.
    """
    resample = Resampling(movement, bins, n_bins)
    with h5py.File(path, "r") as h5_file:
        counts = h5_file[INTENSITIES][row, resample.source]
    return (resample(counts) / cycle_s).astype(np.float32)


def get_polarity_options(datafile_path: str) -> str:
    """
    The polarity of an IoniTOF file: a PTR instrument measures positive ions.

    :param datafile_path: Path to the IoniTOF file.
    :return: ``"+"``.
    """
    return "+"


def get_signal(
    datafile_path: str,
    t_min: float | None = None,
    t_max: float | None = None,
    mz_min: float | None = None,
    mz_max: float | None = None,
) -> xr.Dataset:
    """
    The signal of a file [ions/s per time bin], over a time and m/z range.

    The ranges go from the cycle and the bin nearest their start to those
    nearest their end. The spectra are not read here: the dataset is backed by
    a dask array of one chunk per cycle, which reads the file when it is
    computed, so the file has to be there then. How far the cycles moved is
    measured then too, once for all of them.

    :param datafile_path: Path to the IoniTOF file.
    :param t_min: Start time [s], the first cycle's when None.
    :param t_max: End time [s], the last cycle's when None.
    :param mz_min: First m/z, the axis's first when None.
    :param mz_max: Last m/z, the axis's last when None.
    :raises ValueError: When a range is reversed, or the m/z range misses the
        file's.
    :return: ``signal`` over ``mz`` and ``time``.
    """
    with open_h5_file(datafile_path) as h5_file:
        acquisition = read_acquisition(h5_file)
    first_bin, mz = acquisition.mz_axis()
    if mz_min is not None and mz_max is not None and mz_min > mz_max:
        raise ValueError(f"Invalid m/z range: {mz_min} > {mz_max}")
    mz_min = mz[0] if mz_min is None else mz_min
    mz_max = mz[-1] if mz_max is None else mz_max
    if mz_min > mz[-1] or mz_max < mz[0]:
        raise ValueError(
            f"Provided m/z range ({mz_min}, {mz_max}) is out of the sample file "
            f"m/z range ({mz[0]:.1f}, {mz[-1]:.1f})"
        )
    start, stop = int(_nearest(mz, mz_min)), int(_nearest(mz, mz_max)) + 1
    cycles = _cycles_between(acquisition.times, t_min, t_max)
    bins = slice(first_bin + start, first_bin + stop)
    movements = dask.delayed(_movements)(str(datafile_path), acquisition)
    spectra = [
        da.from_delayed(
            dask.delayed(_read_bins)(
                str(datafile_path),
                int(acquisition.rows[cycle]),
                bins,
                acquisition.n_bins,
                acquisition.cycle_s,
                movements[cycle],
            ),
            shape=(stop - start,),
            dtype=np.float32,
        )
        for cycle in range(cycles.start, cycles.stop)
    ]
    return xr.Dataset(
        {"signal": (("mz", "time"), da.stack(spectra, axis=1))},
        coords={"mz": mz[start:stop], "time": acquisition.times[cycles]},
    )


def compute_sum_signal(
    datafile_path: str,
    t_min: float | None = None,
    t_max: float | None = None,
) -> tuple[xr.DataArray, float]:
    """
    The sum of a file's spectra [ions/s per time bin] over a time range.

    :param datafile_path: Path to the IoniTOF file.
    :param t_min: Start time [s], the first cycle's when None.
    :param t_max: End time [s], the last cycle's when None.
    :raises ValueError: When the time range is reversed.
    :return: The sum over ``mz``, and how many cycles it is the sum of.
    """
    with open_h5_file(datafile_path) as h5_file:
        acquisition = read_acquisition(h5_file)
        first_bin, mz = acquisition.mz_axis()
        cycles = _cycles_between(acquisition.times, t_min, t_max)
        spectra = h5_file[INTENSITIES]
        total = np.zeros(mz.size)
        for resample, run in _resampled_together(
            datafile_path,
            acquisition,
            np.arange(cycles.start, cycles.stop),
            slice(first_bin, acquisition.n_bins),
        ):
            counts = np.zeros(resample.source.stop - resample.source.start)
            for row in acquisition.rows[run]:
                counts += spectra[row, resample.source]
            total += resample(counts)
    total /= acquisition.cycle_s
    sum_signal = xr.DataArray(total, dims=["mz"], coords={"mz": mz}, name="sum_signal")
    return sum_signal, cycles.stop - cycles.start


def get_tic_per_scan(
    datafile_path: str, timestamps: Iterable[float] | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """
    The total ion current of each cycle [ions/s]: its whole spectrum summed.

    :param datafile_path: Path to the IoniTOF file.
    :param timestamps: Times to answer for [s], each by the cycle nearest it;
        every cycle when None.
    :return: The cycles' times [s] and their TIC.
    """
    with open_h5_file(datafile_path) as h5_file:
        acquisition = read_acquisition(h5_file)
        times = acquisition.times
        if timestamps is None:
            wanted = np.arange(times.size)
        else:
            wanted = _nearest(times, np.asarray(timestamps, dtype=np.float64))
        read, place = np.unique(wanted, return_inverse=True)
        spectra = h5_file[INTENSITIES]
        counts = np.array(
            [spectra[row].sum(dtype=np.float64) for row in acquisition.rows[read]]
        )
    return times[wanted], counts[place] / acquisition.cycle_s


def get_scan_timestamps(
    datafile_path: str, t_min: float | None = None, t_max: float | None = None
) -> np.ndarray:
    """
    The time of each recorded cycle, in seconds from the first one's.

    :param datafile_path: Path to the IoniTOF file.
    :param t_min: Leave out cycles before this time [s].
    :param t_max: Leave out cycles after this time [s].
    """
    with open_h5_file(datafile_path) as h5_file:
        times = read_acquisition(h5_file).times
    if t_min is not None:
        times = times[times >= t_min]
    if t_max is not None:
        times = times[times <= t_max]
    return times


def get_peak_timeseries(
    datafile_path: str,
    mzs: Iterable[float],
    true_mz_axis: Iterable[float],
    t_min: float | None = None,
    t_max: float | None = None,
) -> xr.DataArray:
    """
    The signal at each given m/z in every cycle of a time range [ions/s per
    time bin], interpolated between the two bins around it.

    :param datafile_path: Path to the IoniTOF file.
    :param mzs: The m/z values to read at.
    :param true_mz_axis: The m/z axis to read on, one value for each bin of
        :func:`compute_sum_signal`'s: that axis, or the one a calibration made
        of it.
    :param t_min: Leave out cycles before this time [s].
    :param t_max: Leave out cycles after this time [s].
    :raises ValueError: When ``true_mz_axis`` is not of the file's length.
    :return: The signal over ``mz`` and ``time``, zero for an m/z off the axis.
    """
    mzs = np.asarray(mzs, dtype=np.float64)
    true_mz_axis = np.asarray(true_mz_axis, dtype=np.float64)
    with open_h5_file(datafile_path) as h5_file:
        acquisition = read_acquisition(h5_file)
        first_bin, mz = acquisition.mz_axis()
        if true_mz_axis.size != mz.size:
            raise ValueError(
                f"The calibrated m/z axis has {true_mz_axis.size} values, and the "
                f"file's spectra {mz.size} bins on theirs."
            )
        times = acquisition.times
        cycles = np.flatnonzero(
            (times >= (times[0] if t_min is None else t_min))
            & (times <= (times[-1] if t_max is None else t_max))
        )
        timeseries = np.zeros((mzs.size, cycles.size))
        spectra = h5_file[INTENSITIES]
        i = 0
        for resample, run in _resampled_together(
            datafile_path, acquisition, cycles, slice(first_bin, acquisition.n_bins)
        ):
            for row in acquisition.rows[run]:
                spectrum = resample(spectra[row, resample.source])
                timeseries[:, i] = np.interp(
                    mzs, true_mz_axis, spectrum, left=0.0, right=0.0
                )
                i += 1
    timeseries /= acquisition.cycle_s
    return xr.DataArray(
        da.from_array(timeseries, chunks=("auto", "auto")),
        dims=("mz", "time"),
        coords={"mz": mzs, "time": times[cycles]},
        name="signal",
    )
