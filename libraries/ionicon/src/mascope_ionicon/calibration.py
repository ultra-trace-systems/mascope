"""
The mass calibration an IoniTOF file carries: ``(a, b)`` of
``bin = a * sqrt(m) + b``, with the time bins counted from zero.

That is TofDaq's calibration mode 0, ``i = p1 * sqrt(m) + p2``, with ``p1 = a``
and ``p2 = b``, so Mascope's TOF calibration applies as it is
(``mascope_tofwerk.calibration``).

IoniTOF calibrates again while it acquires, so a file holds one pair per cycle
and the pairs differ. Where they are depends on the file
(:data:`CALIBRATION_SOURCES`). ``docs/dev/ptr_tof_support.md``, section 2.5, is
the record this is written from.
"""

from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

import h5py
import numpy as np

from mascope_tofwerk.calibration import tof_to_mass
from mascope_tofwerk.tofwerk import DEFAULT_NONSENSE_MZ


#: TofDaq's name for ``i = p1 * sqrt(m) + p2``.
MZ_CALIBRATION_MODE = 0

#: IoniTOF's strings are fixed-length bytes in this encoding.
STRING_ENCODING = "latin-1"

#: The traces of ``AddTraces/Misc`` that hold the acquisition's own pair.
MISC_A = "Misc.DataCollection.ACQ_SRV_MassCal_a_Act"
MISC_B = "Misc.DataCollection.ACQ_SRV_MassCal_b_Act"


@dataclass(frozen=True)
class MassCalibration:
    """A file's mass calibration, as the acquisition or a later tool left it.

    :param per_cycle: ``(a, b)`` of each recorded cycle, cycles x 2.
    :param source: Where in the file they are, a name of
        :data:`CALIBRATION_SOURCES`.
    """

    per_cycle: np.ndarray
    source: str

    @property
    def periods(self) -> list[slice]:
        """The calibration periods: runs of cycles with one ``(a, b)``."""
        steps = np.flatnonzero((np.diff(self.per_cycle, axis=0) != 0).any(axis=1)) + 1
        edges = [0, *steps.tolist(), len(self.per_cycle)]
        return [slice(start, stop) for start, stop in pairwise(edges)]

    @property
    def reference_period(self) -> slice:
        """
        The period whose bins and calibration stand for the whole file.

        It is the longest one, and of several as long the middle one. The period
        the file starts with is passed over when there is another: its pair was
        in force before the acquisition, so it was fitted to other spectra.
        """
        periods = self.periods
        recalibrated = periods[1:] or periods
        longest = max(period.stop - period.start for period in recalibrated)
        as_long = [p for p in recalibrated if p.stop - p.start == longest]
        return as_long[len(as_long) // 2]

    @property
    def file_level(self) -> tuple[float, float]:
        """One ``(a, b)`` for the whole file: the reference period's. A pair that
        is in the file, where the median of each parameter need not be: ``a`` and
        ``b`` vary together."""
        a, b = self.per_cycle[self.reference_period.start]
        return float(a), float(b)

    @property
    def mz_calibration(self) -> dict:
        """The file-level pair as a calibration record: ``{"mode", "par"}``,
        as ``mascope_tofwerk.tofwerk.read_mz_calibration`` gives a TofDaq
        file's."""
        return {"mode": MZ_CALIBRATION_MODE, "par": list(self.file_level)}


def mz_axis(n_bins: int, a: float, b: float) -> tuple[int, np.ndarray]:
    """
    The m/z of a spectrum's time bins, without those below
    ``DEFAULT_NONSENSE_MZ``, which the TOFWERK reader leaves out too.

    :param n_bins: How many time bins a spectrum has.
    :param a: The calibration's ``a``.
    :param b: The calibration's ``b``.
    :return: The first bin kept, and the m/z of it and of every later bin.
    :raises ValueError: When the calibration puts no bin at an m/z to keep.
    """
    first = max(0, int(np.ceil(a * np.sqrt(DEFAULT_NONSENSE_MZ) + b)))
    if first >= n_bins:
        raise ValueError(
            f"The mass calibration (a = {a:g}, b = {b:g}) puts all {n_bins} time "
            f"bins below m/z {DEFAULT_NONSENSE_MZ:g}."
        )
    bins = np.arange(first, n_bins, dtype=np.float64)
    return first, tof_to_mass(bins, mode=MZ_CALIBRATION_MODE, par=[a, b])


def _table(h5_file, path: str) -> np.ndarray | None:
    """A two-dimensional dataset of two columns or more, or None."""
    dataset = h5_file.get(path)
    if not isinstance(dataset, h5py.Dataset) or len(dataset.shape or ()) != 2:
        return None
    if dataset.shape[1] < 2:
        return None
    return dataset[:].astype(np.float64)


def _pairs_of_cycles(pairs: np.ndarray, rows: np.ndarray) -> np.ndarray | None:
    """
    The pair each recorded cycle goes by, or None when the table holds none.

    A cycle whose own pair was never written (no row, zeros or NaN) goes by the
    last one before it, which is what was in force, and a cycle before the
    first pair by the first.
    """
    written = np.flatnonzero(np.isfinite(pairs).all(axis=1) & (pairs[:, 0] > 0))
    if written.size == 0:
        return None
    last = np.searchsorted(written, rows, side="right") - 1
    return pairs[written[np.maximum(last, 0)]]


def _from_cal_spectrum(h5_file, rows: np.ndarray) -> np.ndarray | None:
    """The acquisition layout's pair per cycle."""
    pairs = _table(h5_file, "CALdata/Spectrum")
    return None if pairs is None else _pairs_of_cycles(pairs[:, :2], rows)


def _from_cal_mapping(h5_file, rows: np.ndarray) -> np.ndarray | None:
    """
    One pair for the whole file, fitted to the calibration points.

    The points are m/z and bin. ``bin = a * sqrt(m) + b`` is linear in
    ``sqrt(m)``, so the fit is ordinary least squares, and exact for two.
    """
    points = _table(h5_file, "CALdata/Mapping")
    if points is None:
        return None
    mz, bins = points[:, 0], points[:, 1]
    used = np.isfinite(mz) & np.isfinite(bins) & (mz > 0)
    if np.unique(mz[used]).size < 2:
        return None
    design = np.column_stack([np.sqrt(mz[used]), np.ones(int(used.sum()))])
    pair, *_ = np.linalg.lstsq(design, bins[used], rcond=None)
    return _pairs_of_cycles(pair[np.newaxis, :], rows)


def _from_misc_traces(h5_file, rows: np.ndarray) -> np.ndarray | None:
    """The reduced layout's pair per cycle, as IoniTOF acquired with it."""
    info = h5_file.get("AddTraces/Misc/Info")
    data = h5_file.get("AddTraces/Misc/Data")
    if info is None or data is None:
        return None
    # Some names are padded with spaces (the note, section 2.4).
    names = [name.decode(STRING_ENCODING).strip() for name in info[0]]
    if MISC_A not in names or MISC_B not in names:
        return None
    columns = [data[:, names.index(name)] for name in (MISC_A, MISC_B)]
    return _pairs_of_cycles(np.column_stack(columns).astype(np.float64), rows)


def _from_processed(h5_file, rows: np.ndarray) -> np.ndarray | None:
    """A later recalibration: what a tool that went over the file wrote."""
    pairs = _table(h5_file, "PROCESSED/MassCalibration/ParametersData")
    return None if pairs is None else _pairs_of_cycles(pairs[:, :2], rows)


#: Where a file's calibration can be, in the order the reader looks. The
#: acquisition's own comes first in every layout. ``PROCESSED`` comes last: it
#: exists only once a tool has been over the file, so an untouched file has
#: none, and a reader that leaned on it would fail there.
CALIBRATION_SOURCES: tuple[
    tuple[str, Callable[[h5py.File, np.ndarray], np.ndarray | None]], ...
] = (
    ("CALdata/Spectrum", _from_cal_spectrum),
    ("CALdata/Mapping", _from_cal_mapping),
    ("AddTraces/Misc", _from_misc_traces),
    ("PROCESSED/MassCalibration", _from_processed),
)


def read_calibration(h5_file, rows: np.ndarray) -> MassCalibration | None:
    """
    A file's mass calibration, from the first place that holds one.

    :param h5_file: An open IoniTOF file.
    :param rows: The row of each recorded cycle in the file's datasets.
    :return: The calibration with the source it came from, or None when no
        source holds one.
    """
    for source, read in CALIBRATION_SOURCES:
        per_cycle = read(h5_file, rows)
        if per_cycle is not None:
            return MassCalibration(per_cycle=per_cycle, source=source)
    return None
