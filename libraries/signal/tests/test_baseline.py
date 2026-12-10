"""How far a fitted TOF peak stands above its baseline.

The peak fit has no baseline term, so on a raised baseline it fits the
baseline as peaks: where a peak is wide beside its unit mass it tiles every
one of them. These run the fit itself (``fit_n_peaks``, as ``TofPeakDetector``
calls it) on spectra whose ions are known, none or a few, and hold the
measure to them.
"""

import threading
import warnings

import numpy as np
import pytest
from scipy.stats import median_abs_deviation

from mascope_match.params import TOF_FITTING_THRESHOLD
from mascope_signal.baseline import (
    EMPTY_BASELINE_SHARE,
    baseline_around,
    baseline_response,
    clipped_baseline,
    fitted_heights,
    snr_above_baseline,
)
from mascope_signal.fitting import fit_n_peaks, gen_peak
from mascope_tools.alignment.utils import SIGNAL_TO_NOISE_THRESHOLD


RESOLUTION = 10000.0
HALF_SEGMENT = 0.5
#: Unit masses where a peak is 0.15 Th wide, past where a flat baseline is
#: fitted as peaks
TILED_UNITS = np.arange(1500, 1508)


def _resolution(mz):
    return np.full_like(np.asarray(mz, dtype=float), RESOLUTION)


def _shape():
    x = np.linspace(-6, 6, 241)
    return {"x": x, "y": np.exp(-0.5 * x**2)}


def _axis(units):
    return np.arange(units[0] - HALF_SEGMENT, units[-1] + HALF_SEGMENT, 0.0067)


def _noise(rng, size, correlated):
    """Noise of unit spread. Correlated, its neighbouring points move
    together over a few, as the pulse of one ion does."""
    if not correlated:
        return rng.normal(0.0, 1.0, size)
    kernel = np.exp(-0.5 * (np.arange(-8, 9) / 2.0) ** 2)
    kernel /= np.sqrt(np.sum(kernel**2))
    return np.convolve(rng.normal(0.0, 1.0, size + 16), kernel, "valid")


def _fit(mz_axis, signal, units, resolution=RESOLUTION):
    """The peaks the fit lists, as ``TofPeakDetector`` segments and fits."""
    peaks = []
    for unit in units:
        segment = np.abs(mz_axis - unit) <= HALF_SEGMENT
        fit, fitted, _ = fit_n_peaks(
            mz_axis[segment],
            signal[segment],
            _shape(),
            lambda mz: resolution,
            TOF_FITTING_THRESHOLD,
            0.25,
        )
        if fit:
            peaks.extend((peak[0], peak[1]) for peak in fitted)
    peaks = np.array(sorted(peaks)).reshape(-1, 2)
    return peaks[:, 0], peaks[:, 1]


def _above(mz_axis, signal, peak_mzs, peak_heights, resolution=RESOLUTION):
    return snr_above_baseline(
        mz_axis,
        signal,
        peak_mzs,
        peak_heights,
        lambda mz: np.full_like(np.asarray(mz, dtype=float), resolution),
        _shape(),
        np.maximum(HALF_SEGMENT, 10 * np.asarray(peak_mzs) / resolution),
        HALF_SEGMENT,
    )


@pytest.mark.parametrize(
    "correlated", [pytest.param(False, id="white"), pytest.param(True, id="correlated")]
)
@pytest.mark.parametrize("level", [5.5, 19.0, 50.0])
def test_a_fit_to_a_baseline_with_no_ion_in_it_is_weak(level, correlated):
    """A spectrum of baseline alone, and every peak the fit lists in it is
    one of baseline. They read as strong on their listed height: all of them
    stand well above the level. However high the baseline stands over its
    noise, none but a stray bump of the noise stands above it."""
    rng = np.random.default_rng(1305)
    mz_axis = _axis(TILED_UNITS)
    signal = level + _noise(rng, mz_axis.size, correlated)

    peak_mzs, peak_heights = _fit(mz_axis, signal, TILED_UNITS)
    above = _above(mz_axis, signal, peak_mzs, peak_heights)

    assert peak_mzs.size > 3 * TILED_UNITS.size
    assert np.median(peak_heights) > 1.1 * level
    assert np.mean(above < SIGNAL_TO_NOISE_THRESHOLD) >= 0.95


def test_an_ion_among_the_tiles_stands_out():
    """A real ion in a tiled stretch, which has no signal-to-noise of its
    own for want of a baseline the tiles leave free, stands out by its own
    height; the tiles clear of it are still weak. It reads a little low
    here, not high: the fit hands a tile a width away a tenth or so of it,
    and its wings widen the spread."""
    rng = np.random.default_rng(7)
    mz_axis = _axis(TILED_UNITS)
    signal = 19.0 + _noise(rng, mz_axis.size, False)
    ions = TILED_UNITS + 0.1
    for mz in ions:
        signal += gen_peak(mz_axis, mz, 30.0, RESOLUTION, _shape())

    peak_mzs, peak_heights = _fit(mz_axis, signal, TILED_UNITS)
    above = _above(mz_axis, signal, peak_mzs, peak_heights)

    width = ions[0] / RESOLUTION
    nearest = np.abs(peak_mzs[:, None] - ions).argmin(axis=0)
    assert np.all(np.abs(peak_mzs[nearest] - ions) < width / 4)
    assert np.all((above[nearest] > 0.7 * 30.0) & (above[nearest] <= 30.0))
    tiles = np.setdiff1d(np.arange(peak_mzs.size), nearest)
    assert tiles.size > TILED_UNITS.size
    # The tile that took a part of an ion holds that part above the baseline,
    # and is not one of baseline alone
    clear = tiles[np.min(np.abs(peak_mzs[tiles, None] - ions), axis=1) > 2 * width]
    assert np.all(above[clear] < SIGNAL_TO_NOISE_THRESHOLD)


def test_a_brighter_ion_beside_it_does_not_hide_an_ion():
    """Two resolved ions at every unit mass, one fifty times the other: with
    their wings they fill more than half of each window, and its median is
    theirs. Read from there, the spread was the ions' own, and an ion 60
    times the noise read 2.4 and was weak."""
    rng = np.random.default_rng(7)
    mz_axis = _axis(TILED_UNITS)
    signal = 19.0 + _noise(rng, mz_axis.size, False)
    ions = TILED_UNITS + 0.1
    for mz in ions:
        signal += gen_peak(mz_axis, mz, 60.0, RESOLUTION, _shape())
        signal += gen_peak(mz_axis, mz - 0.35, 3000.0, RESOLUTION, _shape())

    peak_mzs, peak_heights = _fit(mz_axis, signal, TILED_UNITS)
    above = _above(mz_axis, signal, peak_mzs, peak_heights)

    nearest = np.abs(peak_mzs[:, None] - ions).argmin(axis=0)
    assert np.all(np.abs(peak_mzs[nearest] - ions) < ions[0] / RESOLUTION / 4)
    assert np.all(above[nearest] > 0.5 * 60.0)


@pytest.mark.parametrize("resolution", [8600.0, 7500.0])
@pytest.mark.parametrize("level", [5.5, 19.0])
def test_bright_ions_crowded_at_every_unit_mass_are_not_weak(level, resolution):
    """Three ions at every unit mass, two of them 3000 times the noise, leave
    little of the baseline in view. The bright ones stay: from the median,
    every one of them was weak. The small one between them is not asked of:
    it sits in their wings."""
    rng = np.random.default_rng(11)
    mz_axis = _axis(TILED_UNITS)
    signal = level + _noise(rng, mz_axis.size, False)
    bright = np.sort(np.concatenate([TILED_UNITS - 0.30, TILED_UNITS + 0.26]))
    for mz in bright:
        signal += gen_peak(mz_axis, mz, 3000.0, resolution, _shape())
    for mz in TILED_UNITS - 0.02:
        signal += gen_peak(mz_axis, mz, 100.0, resolution, _shape())

    peak_mzs, peak_heights = _fit(mz_axis, signal, TILED_UNITS, resolution)
    above = _above(mz_axis, signal, peak_mzs, peak_heights, resolution)

    nearest = np.abs(peak_mzs[:, None] - bright).argmin(axis=0)
    assert np.all(np.abs(peak_mzs[nearest] - bright) < bright[0] / resolution / 4)
    assert np.all(above[nearest] >= SIGNAL_TO_NOISE_THRESHOLD)


def test_a_lone_peak_takes_up_more_than_the_level_of_the_baseline():
    """Taking the level off a listed height would leave 41 % of it in: the
    fit covers the baseline beside a lone Gaussian with root two times it."""
    mz_axis = np.arange(199.5, 200.5, 0.001)

    (response,) = baseline_response(
        mz_axis,
        np.array([200.0]),
        np.array([RESOLUTION]),
        _shape(),
        HALF_SEGMENT,
    )

    assert response == pytest.approx(np.sqrt(2), rel=1e-3)


def test_the_baselines_part_of_a_height_is_its_response_times_the_level():
    """What a baseline adds to the listed heights, crowded peaks included,
    is what the same fit gives with it less what it gives without it."""
    mz_axis = np.arange(199.5, 200.5, 0.001)
    width = 200.0 / RESOLUTION
    peak_mzs = 200.0 + width * np.array([-4.0, 0.0, 1.5])
    heights, level = np.array([50.0, 200.0, 80.0]), 12.0
    shapes = np.column_stack(
        [gen_peak(mz_axis, mz, 1.0, RESOLUTION, _shape()) for mz in peak_mzs]
    )
    listed = np.linalg.lstsq(shapes, shapes @ heights + level, rcond=None)[0]

    response = baseline_response(
        mz_axis, peak_mzs, _resolution(peak_mzs), _shape(), HALF_SEGMENT
    )

    assert listed - level * response == pytest.approx(heights)


def test_the_fits_heights_are_its_least_squares_on_its_own_axis_alone():
    """On the axis the fit was made on, the heights it lists are the linear
    least squares of the spectrum on its peaks' shapes, as near as it came to
    its optimum. Read on an axis 0.4 Th off, the unit masses cut the spectrum
    elsewhere, and many of them are not: what tells a reflag which axis a
    store's peaks were fitted on."""
    rng = np.random.default_rng(3787)
    mz_axis = _axis(TILED_UNITS)
    signal = 19.0 + _noise(rng, mz_axis.size, False)
    for unit, height in zip(TILED_UNITS[::2], (900.0, 300.0, 120.0, 60.0)):
        signal += gen_peak(mz_axis, unit + 0.1, height, RESOLUTION, _shape())
    peak_mzs, peak_heights = _fit(mz_axis, signal, TILED_UNITS)
    # As the detector keeps them; one the fit put at zero adds nothing to the
    # others' heights
    kept = peak_heights > 0
    peak_mzs, peak_heights = peak_mzs[kept], peak_heights[kept]
    _, spreads = baseline_around(
        mz_axis, signal, peak_mzs, np.full(peak_mzs.size, HALF_SEGMENT)
    )

    def off(shift):
        heights = fitted_heights(
            mz_axis + shift,
            signal,
            peak_mzs + shift,
            _resolution(peak_mzs),
            _shape(),
            HALF_SEGMENT,
        )
        return np.mean(np.abs(heights - peak_heights) > spreads)

    assert off(0.0) <= 0.01
    assert off(0.4) > 0.05


def test_the_baseline_around_each_peak_is_read_on_its_own_window():
    rng = np.random.default_rng(5)
    mz_axis = np.arange(199.0, 202.0, 0.001)
    signal = np.where(mz_axis < 200.5, 10.0, 40.0) + rng.normal(0, 1, mz_axis.size)
    peak_mzs, half_widths = np.array([199.6, 201.4]), np.array([0.3, 0.45])

    levels, spreads = baseline_around(mz_axis, signal, peak_mzs, half_widths)

    for mz, half, level, spread in zip(peak_mzs, half_widths, levels, spreads):
        window = signal[(mz_axis >= mz - half) & (mz_axis <= mz + half)]
        assert (level, spread) == clipped_baseline(window)
    assert levels == pytest.approx([10.0, 40.0], abs=0.2)
    none = baseline_around(mz_axis, signal, np.empty(0), np.empty(0))
    assert [part.size for part in none] == [0, 0]


def test_the_baseline_is_read_past_the_peaks_on_it():
    """A window of peaks on a raised baseline reads the baseline: what stands
    above it is clipped out, whether or not it was fitted."""
    rng = np.random.default_rng(3)
    mz_axis = np.arange(199.5, 200.5, 0.001)
    signal = 30.0 + rng.normal(0.0, 2.0, mz_axis.size)
    for offset, height in ((-0.2, 4000.0), (0.0, 60.0), (0.05, 900.0)):
        signal += gen_peak(mz_axis, 200.0 + offset, height, RESOLUTION, _shape())

    level, spread = clipped_baseline(signal)

    assert level == pytest.approx(30.0, abs=0.5)
    assert spread == pytest.approx(2.0, rel=0.15)


def test_points_four_and_a_half_spreads_above_the_level_are_clipped():
    """A point stands above the baseline at the weak cutoff's three spreads,
    and this shelf of signal stands between that and twice it."""
    rng = np.random.default_rng(5)
    values = np.concatenate([rng.normal(0.0, 1.0, 2000), np.full(350, 4.5)])

    level, spread = clipped_baseline(values)

    assert level == pytest.approx(0.0, abs=0.1)
    assert spread == pytest.approx(1.0, rel=0.05)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_skewed_baseline_takes_back_the_points_its_first_spread_left_out(seed):
    """A baseline of few ions per point is skewed: its points below the most
    common value lie closer together than those above, so the first spread
    is too narrow and leaves out points of the baseline. Each pass reads the
    whole window again and takes them back. Clipping only the set kept last,
    or stopping after one pass, reads this spread 18 to 39 % low."""
    values = np.random.default_rng(seed).gamma(3.0, 1.0, 5000)

    level, spread = clipped_baseline(values)

    assert level == pytest.approx(np.median(values), rel=0.05)
    assert spread == pytest.approx(
        median_abs_deviation(values, scale="normal"), rel=0.08
    )


def test_sets_that_go_round_are_not_followed_for_ever():
    """In this window the set kept goes from 199 points to 198 and back.
    About one synthetic window in 200 has such a round, so a detection that
    followed one to its end would never end."""
    values = np.random.default_rng(219).normal(size=200)
    found = []
    thread = threading.Thread(
        target=lambda: found.append(clipped_baseline(values)), daemon=True
    )

    thread.start()
    thread.join(timeout=30)

    assert found, "clipped_baseline did not come back"
    level, spread = found[0]
    assert level == pytest.approx(0.0, abs=0.2)
    assert spread == pytest.approx(1.0, rel=0.1)


def test_an_empty_baseline_under_ions_that_fill_its_window_is_empty():
    """Ions over 70 % of a window leave its zeros well under half of it, but
    still its most common value."""
    rng = np.random.default_rng(2)
    x = np.linspace(-1, 1, 300)
    values = np.where(rng.random(x.size) < 0.75, 0.0, rng.exponential(0.4, x.size))
    values += np.where(np.abs(x) < 0.7, 40 * np.exp(-0.5 * (x / 0.32) ** 2), 0.0)
    assert np.mean(values == 0) < 0.5

    assert clipped_baseline(values) == (0.0, 0.0)


@pytest.mark.parametrize(
    "share, empty",
    [
        pytest.param(0.08, False, id="fewer"),
        pytest.param(0.12, True, id="more"),
    ],
)
def test_equal_values_are_an_empty_baseline_from_a_tenth_of_the_window(share, empty):
    """Where the signal is densest just above zero, the search for the most
    common value ends at the zeros, however few. They are an empty baseline
    from a measured share of the window on; fewer leave it its spread."""
    rng = np.random.default_rng(4)
    values = rng.exponential(1.0, 1000)
    values[: round(share * values.size)] = 0.0
    assert EMPTY_BASELINE_SHARE == 0.1

    level, spread = clipped_baseline(values)

    if empty:
        assert (level, spread) == (0.0, 0.0)
    else:
        assert level > 0.0
        assert spread > 0.1


def test_a_mostly_empty_baseline_has_no_height_above_it():
    """A spectrum counting single ions is zero at most points, so there is
    no level in a height to take off it and no spread to hold it to: the
    signal-to-noise, which counts ions there, judges its peaks alone."""
    mz_axis = np.arange(199.5, 200.5, 0.001)
    signal = gen_peak(mz_axis, 200.0, 2.0, RESOLUTION, _shape())
    signal[signal < 0.1] = 0.0

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        above = _above(mz_axis, signal, np.array([200.0]), np.array([2.0]))

    assert clipped_baseline(signal) == (0.0, 0.0)
    assert np.isnan(above).all()


def test_nothing_to_measure_is_no_ratio():
    """A file with no peak has none, and neither has a peak off the axis;
    nothing warns of an empty window."""
    mz_axis = np.arange(199.5, 200.5, 0.001)
    signal = np.random.default_rng(1).normal(10.0, 1.0, mz_axis.size)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        none = _above(mz_axis, signal, np.empty(0), np.empty(0))
        off_axis = _above(mz_axis, signal, np.array([300.0]), np.array([50.0]))

    assert none.size == 0
    assert np.isnan(off_axis).all()
