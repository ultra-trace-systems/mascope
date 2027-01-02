"""
Putting the cycles of an IoniTOF file on one time-bin grid.

IoniTOF calibrates again while it acquires, so the ``(a, b)`` of a file's cycles
steps (:mod:`mascope_ionicon.calibration`). The steps do not say how far the
spectra moved: in the files measured the peaks stay within two time bins for the
whole acquisition, and one file's stored calibrations step by 7 to 14
(``docs/dev/ptr_tof_support.md``, section 2.7). Cycles aligned on those would be
pulled apart, so the movement is measured on the peaks.

A calibration period is a run of cycles with one stored ``(a, b)``. The ions of
each period are compared with the same ions in the reference period, and a line
in the bin is fitted to how far they moved. A line is all that two calibrations
can differ by: under ``bin = a * sqrt(m) + b`` the bins of one are a linear
function of the bins of the other. The counts of each cycle are then shared out
over the reference period's bins by overlap.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from mascope_ionicon.calibration import MassCalibration


#: How many cycles of a period its movement is measured on, spread over it.
MEASURED_CYCLES = 10

#: The axis is cut in this many equal parts, and the tallest peak of each is
#: followed. The tallest peaks of all would mostly be light ions, and the slope
#: of the line rests on ions far apart.
AXIS_PARTS = 32

#: The fewest counts an ion is followed with, in the reference and in the period.
MIN_COUNTS = 300.0

#: The widest a peak may be at half its height and still be one ion's [bins].
MAX_FWHM_BINS = 200

#: How far an ion is looked for beyond where the raw bins and the stored
#: calibrations put it, in peak widths.
SEARCH_FWHM = 2.0

#: And how far it is looked for at the most [Da], short of the next nominal mass.
SEARCH_DA = 0.4

#: How well a peak's centre stands for its ion however many counts it has, in
#: peak widths: a peak is often two unresolved ions, and its centre moves with
#: their ratio.
CENTRE_ERROR_FWHM = 0.02

#: How much the scale of the axis plausibly changes within a file. It keeps the
#: line level where the ions are too close together to give it a slope.
SCALE_CHANGE = 1e-4

#: An ion further off a line than this many errors does not agree with it. An ion
#: is not always followed right: where the larger of two isobars changes between
#: periods, the other one is found.
MAX_ERRORS = 3.0

#: The fewest ions that have to agree on a line, and they have to be more than half
#: of those followed. Two ions are always on one, and a far ion followed wrongly
#: can be on one with two that are close together.
LINE_IONS = 4

#: With fewer ions than that a period can only have moved as a whole. That takes
#: this many at the least, as a single ion has nothing to confirm it, and every one
#: of them has to agree.
LEVEL_IONS = 2

#: A period that moved less than this is left as it is [bins]. Sharing a bin's
#: counts over two widens a peak too: moving it by a part ``d`` of a bin adds
#: ``d * (1 - d)`` to its variance, and below half a bin that is more than the
#: ``d**2`` the movement itself adds to the sum's.
LEAST_MOVEMENT = 0.5

#: A FWHM in standard deviations of a Gaussian.
_FWHM_PER_SIGMA = 2.3548


@dataclass(frozen=True)
class Movement:
    """
    How far a period's spectra lie from the reference period's: what the
    reference has at bin ``x``, the period has at ``x + offset + slope * x``.

    :param agreed: False when ions of the period moved but do not agree on a
        movement. The period is then left as it is.
    """

    offset: float = 0.0
    slope: float = 0.0
    agreed: bool = field(default=True, compare=False)

    def at(self, bins):
        """The displacement of what the reference has at ``bins`` [bins]."""
        return self.offset + self.slope * bins


#: The movement of a period that did not move.
STILL = Movement()

#: What is done with a period whose ions moved and do not agree on how.
UNCONFIRMED = Movement(agreed=False)


class Resampling:
    """
    One period's spectra, put on the reference period's bins.

    Bin ``i`` is taken to hold its counts evenly over ``i - 0.5`` to ``i + 0.5``,
    and each reference bin gets the part of them it overlaps. So no counts are
    made or lost, but for those that end up before the first bin asked for or
    after the last.

    :param movement: The period's movement.
    :param bins: The reference bins to return.
    :param n_bins: How many time bins a spectrum has.
    """

    def __init__(self, movement: Movement, bins: slice, n_bins: int):
        self._still = movement == STILL
        #: The raw bins to read and pass to the call.
        self.source = bins
        if self._still:
            return
        edges = np.arange(bins.start, bins.stop + 1) - 0.5
        # Where the edges are in the raw spectrum, with raw bin i from i to i + 1.
        raw = edges + movement.at(edges) + 0.5
        low, high = raw[:-1], raw[1:]
        first = np.floor(low).astype(np.int64)
        overlapped = int((np.ceil(high) - first).max())
        start = min(max(int(first[0]), 0), n_bins - 1)
        stop = min(max(int(first[-1]) + overlapped, start + 1), n_bins)
        self.source = slice(start, stop)
        #: For each raw bin a reference bin overlaps: its place in the source,
        #: and the part of it that is overlapped.
        self._parts = []
        for bin_ in (first + k for k in range(overlapped)):
            share = np.minimum(high, bin_ + 1) - np.maximum(low, bin_)
            # Off the raw axis there are no counts.
            share[(share < 0) | (bin_ < 0) | (bin_ >= n_bins)] = 0.0
            self._parts.append((np.clip(bin_, start, stop - 1) - start, share))

    def __call__(self, spectrum: np.ndarray) -> np.ndarray:
        """A spectrum's ``source`` bins, as the reference bins asked for."""
        if self._still:
            return spectrum
        return sum(share * spectrum[place] for place, share in self._parts)


@dataclass(frozen=True)
class _Ion:
    """A peak of the reference spectrum that the other periods are searched for.

    :param centre: Its centre [bins].
    :param fwhm: Its width at half its height [bins].
    :param counts: Its counts within one FWHM of its centre.
    """

    centre: float
    fwhm: int
    counts: float


def measure_movements(
    read: Callable[[int], np.ndarray], calibration: MassCalibration, first_bin: int
) -> list[Movement]:
    """
    How far each cycle's spectrum moved from the reference period's.

    Nothing is read of a file whose cycles share one calibration.

    :param read: Gives a cycle's whole spectrum [counts], by its index.
    :param calibration: The file's calibration.
    :param first_bin: The first time bin to look for ions from.
    :return: One movement for each cycle, the same for all of a period.
    """
    periods = calibration.periods
    if len(periods) == 1:
        return [STILL] * periods[0].stop
    reference_period = calibration.reference_period
    reference = _sample(read, reference_period)
    ions = _ions(reference, first_bin)
    a, b = calibration.file_level
    movements = []
    for period in periods:
        movement = STILL
        if period != reference_period:
            own_a, own_b = calibration.per_cycle[period.start]
            stored = Movement(own_b - b * own_a / a, own_a / a - 1)
            movement = _movement(reference, _sample(read, period), ions, stored, (a, b))
        movements += [movement] * (period.stop - period.start)
    return movements


def _sample(read: Callable[[int], np.ndarray], period: slice) -> np.ndarray:
    """The summed spectrum of up to ``MEASURED_CYCLES`` cycles of a period."""
    count = min(MEASURED_CYCLES, period.stop - period.start)
    cycles = np.linspace(period.start, period.stop - 1, count).round().astype(int)
    total = read(int(cycles[0])).astype(np.float64)
    for cycle in cycles[1:]:
        total += read(int(cycle))
    return total


def _ions(spectrum: np.ndarray, first_bin: int) -> list[_Ion]:
    """The ions to follow: the tallest peak of each part of the axis, where it
    has the counts and the width of a peak."""
    ions = []
    for part in np.array_split(np.arange(first_bin, spectrum.size), AXIS_PARTS):
        if part.size == 0:
            continue
        top = int(part[spectrum[part].argmax()])
        fwhm = _fwhm(spectrum, top)
        if fwhm is None:
            continue
        centre, counts = _centre(spectrum, top, fwhm)
        # A peak across the end of a part is the tallest of the next one too, and
        # counted twice it would confirm itself.
        if ions and centre - ions[-1].centre < fwhm:
            continue
        if counts >= MIN_COUNTS:
            ions.append(_Ion(centre, fwhm, counts))
    return ions


def _fwhm(spectrum: np.ndarray, top: int) -> int | None:
    """A peak's width at half its height [bins], None when it has no two sides.
    Measured on the spectrum averaged over three bins."""
    start = max(top - MAX_FWHM_BINS - 1, 0)
    near = spectrum[start : top + MAX_FWHM_BINS + 2]
    smooth = np.convolve(near, np.full(3, 1 / 3), "same")
    top -= start
    below = np.flatnonzero(smooth <= smooth[top] / 2)
    left, right = below[below < top], below[below > top]
    if left.size == 0 or right.size == 0:
        return None
    fwhm = int(right[0] - left[-1])
    return fwhm if fwhm <= MAX_FWHM_BINS else None


def _centre(spectrum: np.ndarray, near: float, half: int) -> tuple[float, float]:
    """
    The centroid of a peak's counts within ``half`` bins of it, and how many
    they are. None are found of a peak that runs off the axis.

    The window moves until it is centred on the centroid, so the answer does not
    depend on which bin it started from.
    """
    centre, counts = float(near), 0.0
    for _ in range(50):
        start, stop = int(centre - half) - 1, int(centre + half) + 3
        if start < 0 or stop > spectrum.size:
            return centre, 0.0
        offset = np.arange(start, stop) - centre
        # The bins at the ends count by the part of them inside the window.
        inside = np.clip(half + 0.5 - np.abs(offset), 0.0, 1.0) * spectrum[start:stop]
        counts = float(inside.sum())
        if counts <= 0:
            return centre, 0.0
        step = float((inside * offset).sum()) / counts
        centre += step
        if abs(step) < 1e-6:
            break
    return centre, counts


def _movement(
    reference: np.ndarray,
    spectrum: np.ndarray,
    ions: list[_Ion],
    stored: Movement,
    pair: tuple[float, float],
) -> Movement:
    """
    How far a period's spectrum moved from the reference's.

    :param stored: The movement that the stored calibrations of the two claim.
        It says how far to look, not where the ions are.
    :param pair: The reference's ``(a, b)``.
    """
    a, b = pair
    found = []
    for ion in ions:
        bins_per_da = a**2 / (2 * (ion.centre - b))
        reach = min(
            abs(stored.at(ion.centre)) + SEARCH_FWHM * ion.fwhm,
            SEARCH_DA * bins_per_da,
        )
        lag = _lag(reference, spectrum, ion, int(np.ceil(reach)))
        if lag is None:
            continue
        centre, counts = _centre(spectrum, ion.centre + lag, ion.fwhm)
        if counts < MIN_COUNTS:
            continue
        by_counts = np.sqrt(1 / ion.counts + 1 / counts) / _FWHM_PER_SIGMA
        error = ion.fwhm * np.hypot(CENTRE_ERROR_FWHM, by_counts)
        found.append((ion.centre, centre - ion.centre, error))
    if not found:
        return STILL
    bins, moved, error = np.array(found).T
    movement = _line(bins, moved, error)
    if movement is None:
        # Ions that are where they were, to within their errors, are no sign of a
        # movement that was missed.
        astray = np.abs(moved) > np.maximum(MAX_ERRORS * error, LEAST_MOVEMENT)
        return UNCONFIRMED if astray.any() else STILL
    # Judged where there are ions, and not where the line only runs on.
    if np.abs(movement.at(bins)).max() < LEAST_MOVEMENT:
        return STILL
    return movement


def _lag(
    reference: np.ndarray, spectrum: np.ndarray, ion: _Ion, reach: int
) -> int | None:
    """The whole number of bins, up to ``reach``, by which the reference's
    surroundings of an ion have to move to look most like the spectrum's. None
    when they run off the axis."""
    start, stop = round(ion.centre) - 2 * ion.fwhm, round(ion.centre) + 2 * ion.fwhm + 1
    if start - reach < 0 or stop + reach > spectrum.size:
        return None
    alike = np.correlate(
        spectrum[start - reach : stop + reach], reference[start:stop], "valid"
    )
    return int(alike.argmax()) - reach


def _line(bins: np.ndarray, moved: np.ndarray, error: np.ndarray) -> Movement | None:
    """
    The line through the displacements of the ions that agree on one, None when
    too few do.

    Every line through two of the ions is tried, and the one with the others
    nearest to it is taken, an ion that is ``MAX_ERRORS`` off or more counting the
    same however far off it is. A fit to all the ions would be drawn to one that
    is not followed right, the more so the further it is from the rest.

    The line is then fitted to the ions that agree with it, its slope held near
    zero by ``SCALE_CHANGE``.
    """
    weight = 1 / error**2
    if bins.size < LINE_IONS:
        level = np.average(moved, weights=weight)
        agree = np.abs(moved - level) < MAX_ERRORS * error
        together = bins.size >= LEVEL_IONS and agree.all()
        return Movement(float(level)) if together else None
    one, other = np.triu_indices(bins.size, 1)
    slopes = (moved[other] - moved[one]) / (bins[other] - bins[one])
    lines = moved[one, None] + slopes[:, None] * (bins - bins[one, None])
    off = np.minimum(np.abs(moved - lines) / error, MAX_ERRORS)
    agree = off[(off**2).sum(axis=1).argmin()] < MAX_ERRORS
    if agree.sum() < LINE_IONS or agree.sum() <= bins.size / 2:
        return None
    bins, moved, weight = bins[agree], moved[agree], weight[agree]
    middle = np.average(bins, weights=weight)
    level = np.average(moved, weights=weight)
    x = bins - middle
    slope = (weight * x * (moved - level)).sum() / (
        (weight * x**2).sum() + 1 / SCALE_CHANGE**2
    )
    return Movement(float(level - slope * middle), float(slope))
