"""
Tell a TOF calibrant line stored as several peaks from two ions side by side.

The detector fits each TOF peak with the width the file's instrument function
gives. A strong line that does not match that shape, wider than the function
has it or with a foot on one side, leaves a remainder on its flank, and the fit
puts a second peak there. The peak list then holds one line as two peaks or
more, a third of a peak width apart. On one APi-TOF in bromide mode that was
Br3- in 151 of 152 files over ten weeks (MAS-2007): each line had one maximum,
and one peak of the line's own width described it.

The calibration's overlap filter drops both peaks of such a pair, as it drops
two ions that overlap, and with Br3- the file loses its heaviest calibrant.
Here the parts of one line are told from two ions, so that the calibration can
read the line at the area-weighted centre of its parts
(``TofCalibrationHandler``). Nothing else reads the peaks that way, and the
peak list stays as it is.

Overlapping peaks are the parts of one line of an ion when all of these hold:

1. **The ion is made of one element**, as Br2- and Br3- are
   (:func:`one_element`). What tells these two from any other ion is where
   their lines are, not the pattern alone: the two lines of Br3- the fit is
   offered have the ratio of any ion with one bromine, 0.973. But bromine is
   so light for its mass number that nothing else with such lines comes near.
   Enumerated over C, H, N, O, F, Na, Si, P, S, Cl, K, Br and I, no other
   composition within 100 ppm of Br2- or Br3- has their lines within 25 % of
   the ratio. An ion with other atoms has such neighbours: in bromide mode
   every ``[M+Br]-`` shows bromine's pair of lines, and N2 for CO moves it
   11 mDa. 25 compositions have the lines of ``[HNO3+Br]-``, and 2,367 those
   of ``[C6H10O5+Br]-``. In the calibrant sets this was checked on, Br2-
   and Br3- are the only ions of one element with more than one line; another
   one has to be enumerated the same way before this rule is trusted with it.
2. **The ion's other lines are there.** Each of its lines that should stand
   above the S/N gate, by the isotope abundances and the S/N of all the parts
   together, has a reading at the same ppm offset, within the tolerance. At
   least one other line is needed: an ion offered with one line, as I- is,
   cannot be told.
3. **The areas are the pattern's.** Put together, the parts carry the area the
   isotope abundances give them beside each other line. Where one of two lines
   carries more, ``r`` times what the pattern gives it beside the other, the
   excess can be a second ion. It then has the share ``1 - 1 / r`` of that
   line, and it is one of the parts, so it moves the line's centre by at most
   that share of the distance between the outermost parts. That bound is
   within the tolerance.

The parts one by one tell nothing: how the fit divides a line between its
peaks is arbitrary, and differs between two lines of one ion. Only their sum
is the line's. The same gap and the same ratio on every line would even speak
for two ions, each with the pattern.

The tolerance is how close a real calibrant sits to a good fit, the
``TOF_SEARCH_TIGHT_SHARE`` of the residual tolerance: 5 ppm at the default 15.
Peaks that do not pass are dropped as before (MAS-953).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from mascope_tools.composition.utils import parse_composition


@dataclass(frozen=True)
class JoinedLine:
    """One calibrant line the peak list holds as several peaks."""

    #: The TOF index of each part. It names the part: a recalibration of the
    #: file moves a peak's m/z, never its TOF index.
    tof: np.ndarray
    #: The area of each part in the sum spectrum, which its place in the
    #: centre is weighted by.
    area: np.ndarray

    @property
    def centre_tof(self) -> float:
        """The TOF index the line is read at: the centre of its parts."""
        return float(np.average(self.tof, weights=self.area))


@dataclass(frozen=True)
class _Reading:
    """One peak, or overlapping peaks read as one."""

    members: np.ndarray
    mz: float
    area: float
    #: The S/N of the line: the sum of its peaks'. Each is a fitted height
    #: over the noise around it, and the peaks of a chain share one width and
    #: one noise, so their S/Ns add up as their areas do.
    snr: float
    #: How far its outermost peaks are apart, in ppm; 0 for one peak.
    extent_ppm: float


def one_element(ion_formula) -> bool:
    """Whether an ion is made of one element only, as Br3- is.

    :param ion_formula: The ion's formula, with or without its charge
        (``Br3-``); an ion without one is None or NaN, and is not told
    """
    return isinstance(ion_formula, str) and len(parse_composition(ion_formula)) == 1


def joined_lines(
    mz: np.ndarray,
    tof: np.ndarray,
    area: np.ndarray,
    snr: np.ndarray,
    overlaps_with_next: np.ndarray,
    ions: Iterable[tuple[np.ndarray, np.ndarray]],
    window_ppm: float,
    tolerance_ppm: float,
    snr_threshold: float,
) -> list[JoinedLine]:
    """The overlapping peaks that are the parts of one calibrant line.

    :param mz: The candidate peaks' m/z on the file's axis, ascending, (N,).
    :param tof: Their TOF indices, (N,).
    :param area: Their areas in the sum spectrum, (N,). Overlapping peaks one
        of which has none, NaN, are no reading.
    :param snr: Their S/N, (N,).
    :param overlaps_with_next: Whether each peak overlaps the next, (N - 1,).
        Peaks that overlap in a chain are read as one.
    :param ions: The calibrant ions made of one element (:func:`one_element`),
        each as the exact m/z and the relative abundance of its lines.
    :param window_ppm: How far from where the file's axis puts a line its
        peaks may be.
    :param tolerance_ppm: How far two lines of an ion may differ in offset,
        and how far a second ion may move a centre.
    :param snr_threshold: The S/N gate the peaks passed.
    :return: The lines held as several peaks, in the order of their m/z.
    """
    readings = _readings(mz, area, snr, overlaps_with_next)
    centres = np.array([reading.mz for reading in readings])
    ions = [
        (np.asarray(lines, np.float64), np.asarray(abundance, np.float64))
        for lines, abundance in ions
    ]
    return [
        JoinedLine(tof=tof[reading.members], area=area[reading.members])
        for reading in readings
        if reading.members.size > 1
        and any(
            _is_line_of(
                reading,
                line,
                lines,
                abundance,
                readings,
                centres,
                tolerance_ppm,
                snr_threshold,
            )
            for lines, abundance in ions
            for line in np.flatnonzero(
                np.abs(reading.mz / lines - 1.0) * 1e6 <= window_ppm
            )
        )
    ]


def _readings(
    mz: np.ndarray, area: np.ndarray, snr: np.ndarray, overlaps_with_next: np.ndarray
) -> list[_Reading]:
    """Each peak that overlaps none, and each chain of overlapping peaks at
    the area-weighted centre of them all."""
    chains = np.split(np.arange(mz.size), np.flatnonzero(~overlaps_with_next) + 1)
    return [
        _Reading(
            members=chain,
            mz=float(np.average(mz[chain], weights=area[chain])),
            area=float(area[chain].sum()),
            snr=float(snr[chain].sum()),
            extent_ppm=float(mz[chain[-1]] / mz[chain[0]] - 1.0) * 1e6,
        )
        for chain in chains
        if chain.size and area[chain].sum() > 0
    ]


def _is_line_of(
    reading: _Reading,
    line: int,
    lines: np.ndarray,
    abundance: np.ndarray,
    readings: list[_Reading],
    centres: np.ndarray,
    tolerance_ppm: float,
    snr_threshold: float,
) -> bool:
    """Whether a reading is this line of an ion, by the ion's other lines
    (the module's rules 2 and 3)."""
    agreeing = 0
    for other in np.flatnonzero(np.arange(lines.size) != line):
        expected = lines[other] * reading.mz / lines[line]
        nearest = int(np.argmin(np.abs(centres - expected)))
        if abs(centres[nearest] / expected - 1.0) * 1e6 > tolerance_ppm:
            if reading.snr * abundance[other] / abundance[line] >= snr_threshold:
                return False
            continue
        beside = readings[nearest]
        ratio = (reading.area / abundance[line]) / (beside.area / abundance[other])
        share = 1.0 - min(ratio, 1.0 / ratio)
        if share * max(reading.extent_ppm, beside.extent_ppm) > tolerance_ppm:
            return False
        agreeing += 1
    return agreeing > 0


def put_together(peaks: dict, lines: Sequence[JoinedLine]) -> dict:
    """Peaks with the parts of each joined line replaced by the line.

    The line sits at the area-weighted centre of its parts, in TOF index and
    in m/z. Its intensity is the sum of theirs, and its S/N that of the
    strongest. A line one of whose parts is not among the peaks is left out
    whole, as the overlap filter would have.

    :param peaks: Arrays of one length: ``tof`` and ``mz``, and ``intensity``
        and ``snr`` where the caller has them.
    :param lines: The joined lines (:func:`joined_lines`).
    :return: The same arrays, ascending in m/z where a line was joined.
    """
    if not lines:
        return peaks
    columns = {key: np.asarray(value, np.float64) for key, value in peaks.items()}
    row_of = {tof: row for row, tof in enumerate(columns["tof"].tolist())}
    added = {key: [] for key in columns}
    for line in lines:
        rows = [row_of.get(tof) for tof in line.tof.tolist()]
        if None in rows:
            continue
        for key, values in columns.items():
            if key == "intensity":
                value = np.nansum(values[rows])
            elif key == "snr":
                value = np.max(values[rows])
            else:
                value = np.average(values[rows], weights=line.area)
            added[key].append(float(value))
    whole = ~np.isin(columns["tof"], np.concatenate([line.tof for line in lines]))
    joined = {
        key: np.concatenate([values[whole], added[key]])
        for key, values in columns.items()
    }
    order = np.argsort(joined["mz"], kind="stable")
    return {key: values[order] for key, values in joined.items()}
