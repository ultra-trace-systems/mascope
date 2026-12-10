"""How far a fitted TOF peak stands above the baseline it was fitted on.

The peak fit (``mascope_signal.fitting.fit_n_peaks``) has no baseline term.
On a spectrum whose baseline sits above zero it fits the baseline as peaks:
each of them takes away a part of the signal, whatever the signal is, and the
fit keeps a peak for the residual it removes. Once a peak is wide enough
beside the one unit of mass it is fitted in, about 0.13 Th for a Gaussian, a
flat baseline alone earns it its place, and the fit tiles every unit mass
with them. Below that width it takes a bump of the noise to start it.

Neither the listed height of such a peak nor its signal-to-noise gives it
away. The height holds the baseline. And the signal-to-noise is read on the
points no fitted peak covers, which tiles leave none of, so most of them have
no ratio at all, and so has a real ion standing among them.

What gives it away is its height above the baseline, and both halves of that
are read here without the peaks' own say: the baseline from the spectrum
(:func:`clipped_baseline`), and how much of a listed height is baseline from
the fit's own model (:func:`baseline_response`).
"""

from collections.abc import Callable

import numpy as np
from scipy.stats import norm

from mascope_signal.fitting import gen_peak
from mascope_tools.alignment.utils import SIGNAL_TO_NOISE_THRESHOLD


#: What a median absolute deviation is multiplied by to read as a standard
#: deviation.
MAD_TO_SPREAD = 1 / float(norm.ppf(0.75))

#: The share of a stretch's points that have to equal its most common value
#: for its baseline to be empty, and not for a few points to be equal by
#: chance or by how finely the signal is digitized. Measured on 39 TOF
#: acquisitions of several instruments, with each file's peaks detected on
#: half of its scans and measured again on the other half. From 0.02 to 0.05
#: the baseline rule flags 100 more peaks, which hold no real signal (-2 +-
#: 10 %), and from 0.05 to 0.10 only 3 more. Above that it flags real signal:
#: 14 peaks from 0.10 to 0.15, all real, then 134 up to 0.50, at least 82 %
#: real at each step. So 0.10 is the most before it starts to. Nearly all of
#: the windows that set the lower end are of one file.
EMPTY_BASELINE_SHARE = 0.1


def _spread(values: np.ndarray, level: float) -> float:
    """The scaled median absolute deviation of some values from a level"""
    return MAD_TO_SPREAD * float(np.median(np.abs(values - level)))


def _half_sample_mode(values: np.ndarray) -> float:
    """The most common value of a sorted sample

    The half-sample mode: the half of the values that lies closest together,
    then the closest half of that, down to the last two (Bickel and
    Fruehwirth 2006, doi:10.1016/j.csda.2005.07.011). It follows the values
    that lie closest together, where the median follows the middle one. Of
    two halves as close, it takes the lower.

    :param values: The values, sorted, at least one
    :type values: np.ndarray
    :return: Their mode
    :rtype: float
    """
    while values.size > 2:
        half = (values.size + 1) // 2
        start = int(np.argmin(values[half - 1 :] - values[: values.size - half + 1]))
        values = values[start : start + half]
    return float(values.mean())


def clipped_baseline(values: np.ndarray) -> tuple[float, float]:
    """The level and the spread of the baseline in a stretch of a spectrum

    The median and the scaled median absolute deviation of the points that
    are not signal: those no more than :data:`SIGNAL_TO_NOISE_THRESHOLD`
    spreads above the level, taken again from all of the stretch until they
    stay the same. No fitted peak is cut out, so a stretch that is fitted
    baseline from end to end reads as the baseline it is.

    Ions, their wings and a broad hump can fill more than half of a stretch,
    and its median is then theirs. But they only add to the baseline and
    spread out above it, while the baseline's own points lie close together.
    So the first level is the most common value
    (:func:`_half_sample_mode`), and the first spread is read on the points
    up to it. A baseline that no point of the stretch shows cannot be read
    this way, or any other.

    Where those points are all but equal, their spread is zero. If they are
    more than :data:`EMPTY_BASELINE_SHARE` of the stretch, they are an empty
    baseline, as where a spectrum counting single ions is mostly zeros.
    Fewer say nothing of the baseline, and the first level and spread are
    the stretch's median and its deviation.

    :param values: The points of the stretch
    :type values: np.ndarray
    :return: The level and the spread. The spread is zero where the baseline
        is empty; both are NaN for a stretch of no points.
    :rtype: tuple[float, float]
    """
    if values.size == 0:
        return np.nan, np.nan
    values = np.sort(values)
    level = _half_sample_mode(values)
    spread = _spread(values[values <= level], level)
    if spread == 0:
        if np.mean(values == level) > EMPTY_BASELINE_SHARE:
            return level, 0.0
        level = float(np.median(values))
        spread = _spread(values, level)
    # How many points are kept decides what is kept next, and a set can grow
    # again after it shrank. So a size seen before is where it settled, or a
    # round of sets a few points apart that it would go through for ever.
    sizes = set()
    while spread > 0:
        kept = values[
            : np.searchsorted(
                values, level + SIGNAL_TO_NOISE_THRESHOLD * spread, side="right"
            )
        ]
        if kept.size in sizes:
            break
        sizes.add(kept.size)
        level = float(np.median(kept))
        spread = _spread(kept, level)
    return level, spread


def _least_squares(
    mz_axis: np.ndarray,
    values: Callable[[int, int], np.ndarray],
    peak_mzs: np.ndarray,
    resolutions: np.ndarray,
    peak_shape: dict,
    segment_half_width: float,
) -> np.ndarray:
    """The linear least-squares heights of the peaks' shapes, unit mass by
    unit mass, as the fit makes them

    :param values: The points to solve for, by the segment's first and
        last-plus-one index on the axis
    :return: One height per peak, NaN for a peak whose segment holds no point
    """
    solution = np.full(len(peak_mzs), np.nan)
    units = np.rint(peak_mzs)
    for unit in np.unique(units):
        members = np.flatnonzero(units == unit)
        start = np.searchsorted(mz_axis, unit - segment_half_width)
        end = np.searchsorted(mz_axis, unit + segment_half_width, side="right")
        segment = mz_axis[start:end]
        if segment.size == 0:
            continue
        shapes = np.column_stack(
            [
                gen_peak(segment, peak_mzs[i], 1.0, resolutions[i], peak_shape)
                for i in members
            ]
        )
        solution[members] = np.linalg.lstsq(shapes, values(start, end), rcond=None)[0]
    return solution


def baseline_response(
    mz_axis: np.ndarray,
    peak_mzs: np.ndarray,
    resolutions: np.ndarray,
    peak_shape: dict,
    segment_half_width: float,
) -> np.ndarray:
    """The height the fit gives each peak for a flat baseline of one

    At the positions and widths it settled on, the fit's heights are the
    linear least squares of the spectrum on the peaks' shapes. So a baseline
    of some level adds that level times this to each listed height, whatever
    else the spectrum holds. It is not one: a lone Gaussian takes up the
    square root of two times the level, and the shape of a TOF peak, which
    has wings, a little more, since the fit covers the baseline beside the
    peak as well as it can; neighbours share it between them.

    :param mz_axis: The m/z axis the peaks were fitted on, sorted
    :type mz_axis: np.ndarray
    :param peak_mzs: The peaks' fitted m/z
    :type peak_mzs: np.ndarray
    :param resolutions: The resolution each peak was fitted at
    :type resolutions: np.ndarray
    :param peak_shape: The peak shape they were fitted with
    :type peak_shape: dict
    :param segment_half_width: The half-width, in m/z, of the segment around
        each unit mass the peaks were fitted in
    :type segment_half_width: float
    :return: Each peak's height for a baseline of one, NaN for a peak whose
        segment holds no point
    :rtype: np.ndarray
    """
    return _least_squares(
        mz_axis,
        lambda start, end: np.ones(end - start),
        peak_mzs,
        resolutions,
        peak_shape,
        segment_half_width,
    )


def fitted_heights(
    mz_axis: np.ndarray,
    signal: np.ndarray,
    peak_mzs: np.ndarray,
    resolutions: np.ndarray,
    peak_shape: dict,
    segment_half_width: float,
) -> np.ndarray:
    """The heights the fit gives peaks at these positions and widths

    The linear least squares of the spectrum on the peaks' shapes, unit mass
    by unit mass. On the axis a fit was made on, they are the heights it
    listed, but for a fit that stopped short of its optimum. On another
    axis the unit masses cut the spectrum elsewhere, and they are not.

    :param mz_axis: The summed spectrum's m/z axis, sorted
    :type mz_axis: np.ndarray
    :param signal: The summed spectrum
    :type signal: np.ndarray
    :param peak_mzs: The peaks' m/z on that axis
    :type peak_mzs: np.ndarray
    :param resolutions: The resolution of each peak
    :type resolutions: np.ndarray
    :param peak_shape: The peak shape
    :type peak_shape: dict
    :param segment_half_width: See :func:`baseline_response`
    :type segment_half_width: float
    :return: One height per peak, NaN for a peak whose segment holds no point
    :rtype: np.ndarray
    """
    return _least_squares(
        mz_axis,
        lambda start, end: signal[start:end],
        peak_mzs,
        resolutions,
        peak_shape,
        segment_half_width,
    )


def baseline_around(
    mz_axis: np.ndarray,
    signal: np.ndarray,
    peak_mzs: np.ndarray,
    window_half_widths: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """The level and the spread of the baseline around each peak
    (:func:`clipped_baseline`)

    :param mz_axis: The summed spectrum's m/z axis, sorted
    :type mz_axis: np.ndarray
    :param signal: The summed spectrum
    :type signal: np.ndarray
    :param peak_mzs: The peaks' m/z on that axis
    :type peak_mzs: np.ndarray
    :param window_half_widths: The half-width, in m/z, of the stretch around
        each peak its baseline is read on
    :type window_half_widths: np.ndarray
    :return: The levels and the spreads, one of each per peak
    :rtype: tuple[np.ndarray, np.ndarray]
    """
    starts = np.searchsorted(mz_axis, peak_mzs - window_half_widths)
    ends = np.searchsorted(mz_axis, peak_mzs + window_half_widths, side="right")
    levels, spreads = (
        np.array(
            [clipped_baseline(signal[start:end]) for start, end in zip(starts, ends)]
        )
        .reshape(-1, 2)
        .T
    )
    return levels, spreads


def snr_above_baseline(
    mz_axis: np.ndarray,
    signal: np.ndarray,
    peak_mzs: np.ndarray,
    peak_heights: np.ndarray,
    resolution_function: Callable,
    peak_shape: dict,
    window_half_widths: np.ndarray,
    segment_half_width: float,
) -> np.ndarray:
    """How many times its noise each fitted peak stands above its baseline

    A peak's listed height less the part of it that is baseline
    (:func:`baseline_response` times the level of the baseline around it),
    over the spread of that baseline (:func:`clipped_baseline`).

    :param mz_axis: The summed spectrum's m/z axis, sorted
    :type mz_axis: np.ndarray
    :param signal: The summed spectrum
    :type signal: np.ndarray
    :param peak_mzs: The peaks' fitted m/z
    :type peak_mzs: np.ndarray
    :param peak_heights: Their fitted heights
    :type peak_heights: np.ndarray
    :param resolution_function: The resolution at an m/z
    :type resolution_function: Callable
    :param peak_shape: The peak shape they were fitted with
    :type peak_shape: dict
    :param window_half_widths: The half-width, in m/z, of the stretch around
        each peak its baseline is read on
    :type window_half_widths: np.ndarray
    :param segment_half_width: See :func:`baseline_response`
    :type segment_half_width: float
    :return: Each peak's ratio, NaN where its baseline does not vary: a
        mostly empty one, which has no level to be in a height either
    :rtype: np.ndarray
    """
    peak_mzs = np.asarray(peak_mzs, dtype=np.float64)
    if peak_mzs.size == 0:
        return np.empty(0)
    resolutions = resolution_function(peak_mzs)
    response = baseline_response(
        mz_axis, peak_mzs, resolutions, peak_shape, segment_half_width
    )
    levels, spreads = baseline_around(mz_axis, signal, peak_mzs, window_half_widths)
    net = peak_heights - levels * response
    return np.divide(net, spreads, out=np.full(net.shape, np.nan), where=spreads > 0)
