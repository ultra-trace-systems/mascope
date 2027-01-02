"""
Every cycle of an IoniTOF file on one time-bin grid (``mascope_ionicon.align``),
through the reader's functions and on spectra made here.

IoniTOF's calibration steps within a file. The peaks may have moved as it says, or
not at all: what is followed is the peaks.
"""

import logging
import os
from pathlib import Path

import h5py
import numpy as np
import pytest
from ionicon_test_support import (
    ACQUISITION,
    DEFAULT_PEAKS,
    LAYOUTS,
    REDUCED,
    Peak,
    peak_centre,
    write_ionitof_file,
)

from mascope_ionicon import ionitof
from mascope_ionicon.align import STILL, Movement, Resampling, measure_movements
from mascope_ionicon.calibration import MassCalibration
from mascope_ionicon.ionitof import (
    INTENSITIES,
    compute_sum_signal,
    get_peak_timeseries,
    get_signal,
    get_tic_per_scan,
)


FIXTURE = Path(__file__).parent / "test_files" / "zenodo13869976_test3_7_5cycles.h5"

#: The step moves the peaks by 1.8 bins at m/z 21 and 23 at m/z 137, which are 6
#: and 15 bins wide.
BEFORE = (10_000.0, -20_000.0)
AFTER = (10_003.0, -20_012.0)
STEP = [BEFORE] * 3 + [AFTER] * 4


@pytest.fixture(autouse=True)
def _nothing_measured_yet():
    ionitof._measured_movements.cache_clear()


def _write(tmp_path, calibration, layout=REDUCED, name="data.h5", **kwargs):
    cycles = len(calibration)
    path = write_ionitof_file(
        tmp_path / name, layout, cycles=cycles, calibration=calibration, **kwargs
    )
    return str(path)


def _claim(path, layout, calibration):
    """Store other calibrations than the peaks were placed by."""
    with h5py.File(path, "a") as h5:
        if layout == ACQUISITION:
            h5["CALdata/Spectrum"][:] = calibration
        else:
            h5["AddTraces/Misc/Data"][:, 1:3] = calibration


def _raw_sum(path, mz):
    """The raw bins summed, on the axis of the aligned ones."""
    with h5py.File(path, "r") as h5:
        return h5[INTENSITIES][:].sum(axis=0, dtype=np.float64)[-mz.size :]


def _shape(mz, spectrum, peak):
    """A peak's centroid and its full width at half its height, in m/z."""
    half = 3 * peak.mz / peak.resolution
    near = np.abs(mz - peak.mz) < half
    mz, counts = mz[near], spectrum[near]
    top = counts.argmax()
    left = np.interp(counts[top] / 2, counts[: top + 1], mz[: top + 1])
    right = np.interp(-counts[top] / 2, -counts[top:], mz[top:])
    return (mz * counts).sum() / counts.sum(), right - left


class TestASumOverAStep:
    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_its_peaks_are_those_of_a_file_without_the_step(self, tmp_path, layout):
        """The centroid within 1 ppm and the width within 2 %, where the raw bins
        summed are off in both."""
        path = _write(tmp_path, STEP, layout)
        steady, _ = compute_sum_signal(
            _write(tmp_path, [AFTER] * len(STEP), layout, name="steady.h5")
        )
        total, cycles = compute_sum_signal(path)
        assert cycles == len(STEP)
        mz = total.mz.values
        np.testing.assert_array_equal(mz, steady.mz.values)
        raw = _raw_sum(path, mz)
        for peak in DEFAULT_PEAKS:
            centroid, width = _shape(mz, steady.values, peak)
            aligned_centroid, aligned_width = _shape(mz, total.values, peak)
            assert aligned_centroid == pytest.approx(centroid, rel=1e-6)
            assert aligned_width == pytest.approx(width, rel=0.02)
            raw_centroid, raw_width = _shape(mz, raw, peak)
            assert abs(raw_centroid / centroid - 1) > 5e-6
            assert abs(raw_width / width - 1) > 0.05

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_no_count_is_made_or_lost(self, tmp_path, layout):
        path = _write(tmp_path, STEP, layout)
        total, _ = compute_sum_signal(path)
        raw = _raw_sum(path, total.mz.values)
        assert not np.array_equal(total.values, raw)
        assert float(total.sum()) == pytest.approx(raw.sum(), rel=1e-12)

    def test_it_is_in_ions_per_second(self, tmp_path):
        path = _write(tmp_path, STEP, cycle_ms=500.0)
        total, _ = compute_sum_signal(path)
        raw = _raw_sum(path, total.mz.values)
        assert float(total.sum()) == pytest.approx(raw.sum() / 0.5, rel=1e-12)

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_a_step_of_the_calibration_alone_moves_nothing(self, tmp_path, layout):
        """As in a real file, whose calibrations step by 7 bins and more while the
        peaks stay. Aligned on them its peaks would be pulled apart."""
        path = _write(tmp_path, [BEFORE] * len(STEP), layout)
        _claim(path, layout, STEP)
        total, _ = compute_sum_signal(path)
        np.testing.assert_array_equal(total.values, _raw_sum(path, total.mz.values))

    def test_peaks_that_moved_against_the_calibration_are_followed(self, tmp_path):
        path = _write(tmp_path, [(9_998.0, -19_992.0)] * 3 + [AFTER] * 4)
        _claim(path, REDUCED, STEP)
        total, _ = compute_sum_signal(path)
        for peak in DEFAULT_PEAKS:
            centroid, _ = _shape(total.mz.values, total.values, peak)
            assert centroid == pytest.approx(peak.mz, rel=1e-6)

    def test_a_row_left_out_is_not_measured(self, tmp_path):
        """And the cycles after it are measured on their own rows."""
        # Two cycles are left of the moved period: enough counts in those.
        peaks = [*DEFAULT_PEAKS[:3], Peak(137.1325, 300.0, 4000.0)]
        path = _write(tmp_path, STEP, peaks=peaks)
        with h5py.File(path, "a") as h5:
            h5["SPECdata/Times"][1] = 0.0
        total, cycles = compute_sum_signal(path)
        assert cycles == len(STEP) - 1
        for peak in DEFAULT_PEAKS:
            centroid, _ = _shape(total.mz.values, total.values, peak)
            assert centroid == pytest.approx(peak.mz, rel=1e-6)

    def test_what_lies_below_the_axis_is_not_followed(self, tmp_path):
        """Here peaks below m/z 10 that move while the one above stays."""
        light = [Peak(mz, 5000.0, 4000.0) for mz in (4.6, 6.2, 8.0, 9.5)]
        peaks = [*light, DEFAULT_PEAKS[2]]
        path = _write(tmp_path, [BEFORE] * len(STEP), peaks=peaks)
        _claim(path, REDUCED, STEP)
        with h5py.File(path, "a") as h5:
            h5[INTENSITIES][:3, :11_000] = np.roll(h5[INTENSITIES][:3, :11_000], 3, 1)
        total, _ = compute_sum_signal(path)
        np.testing.assert_array_equal(total.values, _raw_sum(path, total.mz.values))

    def test_a_range_of_cycles_is_put_where_the_whole_file_puts_it(self, tmp_path):
        """Also a range without a cycle of the reference period."""
        path = _write(tmp_path, STEP)
        total, cycles = compute_sum_signal(path, t_max=1.0)
        assert cycles == 2
        centroid, _ = _shape(total.mz.values, total.values, DEFAULT_PEAKS[0])
        assert centroid == pytest.approx(DEFAULT_PEAKS[0].mz, rel=1e-6)
        across, cycles = compute_sum_signal(path, t_min=2.0, t_max=3.0)
        assert cycles == 2
        signal = get_signal(path).signal.compute()
        np.testing.assert_allclose(across, signal[:, 2:4].sum("time"), atol=1e-2)
        np.testing.assert_allclose(total, signal[:, :2].sum("time"), atol=1e-2)


class TestTheOtherFunctionsOverAStep:
    def test_the_signal_has_every_cycle_on_the_axis(self, tmp_path):
        path = _write(tmp_path, STEP, cycle_ms=500.0)
        signal = get_signal(path).signal.compute()
        assert signal.dtype == np.float32
        for cycle in signal.T.values:
            for peak in DEFAULT_PEAKS:
                centroid, _ = _shape(signal.mz.values, cycle, peak)
                # The sum is within 1 ppm; a moved cycle alone is 1.2 ppm off at
                # m/z 137, as the line is held a little towards level.
                assert centroid == pytest.approx(peak.mz, rel=2e-6)
        total, _ = compute_sum_signal(path)
        np.testing.assert_allclose(signal.sum("time"), total, rtol=1e-4, atol=1e-2)
        np.testing.assert_allclose(
            signal.sum("mz"), get_tic_per_scan(path)[1], rtol=1e-5
        )

    def test_a_part_of_the_signal_is_that_part_of_the_whole(self, tmp_path):
        """Also at the ends of the axis, where a moved bin can lie off it."""
        path = _write(tmp_path, STEP)
        whole = get_signal(path).signal.compute()
        mz = whole.mz.values
        middle = int(np.abs(mz - 59.0491).argmin())
        for part in (
            slice(middle - 20, middle + 21),
            slice(0, 3),
            slice(mz.size - 3, mz.size),
        ):
            read = get_signal(path, mz_min=mz[part][0], mz_max=mz[part][-1])
            np.testing.assert_array_equal(read.mz, mz[part])
            np.testing.assert_allclose(read.signal, whole[part], rtol=1e-6)
        read = get_signal(path, t_min=2.0, t_max=3.0)
        np.testing.assert_array_equal(read.signal, whole[:, 2:4])

    def test_a_peak_timeseries_stays_level(self, tmp_path):
        """Read at a bin of the axis, it is the signal there, cycle by cycle."""
        path = _write(tmp_path, STEP, cycle_ms=500.0)
        total, _ = compute_sum_signal(path)
        mz = total.mz.values
        at = [int(np.abs(mz - peak.mz).argmin()) for peak in DEFAULT_PEAKS]
        series = get_peak_timeseries(path, mz[at], mz)
        np.testing.assert_allclose(
            series, np.broadcast_to(series[:, -1:], series.shape), rtol=0.03
        )
        signal = get_signal(path).signal.compute()
        np.testing.assert_allclose(series, signal[at], rtol=1e-6)
        # A range leaves out the cycles before it, and moves the rest the same.
        part = get_peak_timeseries(path, mz[at], mz, t_min=0.9, t_max=2.1)
        np.testing.assert_array_equal(part, series[:, 2:5])


class TestWhenTheMovementIsMeasured:
    @pytest.fixture
    def measured(self, monkeypatch):
        """The files measured."""
        calls = []

        def measure(read, calibration, first_bin):
            calls.append(len(calibration.per_cycle))
            return measure_movements(read, calibration, first_bin)

        monkeypatch.setattr(ionitof, "measure_movements", measure)
        return calls

    def _read_everything(self, path):
        total, _ = compute_sum_signal(path)
        get_signal(path).compute()
        get_peak_timeseries(path, [59.0], total.mz.values)

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_not_where_all_cycles_share_one_calibration(
        self, tmp_path, measured, layout
    ):
        path = _write(tmp_path, [BEFORE] * 3, layout)
        self._read_everything(path)
        assert measured == []
        total, _ = compute_sum_signal(path)
        np.testing.assert_array_equal(total.values, _raw_sum(path, total.mz.values))

    def test_once_for_a_file(self, tmp_path, measured, caplog):
        path = _write(tmp_path, STEP)
        with caplog.at_level(logging.INFO, logger="mascope_ionicon.ionitof"):
            self._read_everything(path)
            self._read_everything(path)
        assert measured == [len(STEP)]
        assert caplog.messages == [
            "data.h5: the peaks moved in 3 of 7 cycles, over 2 calibration periods"
        ]

    def test_not_before_a_lazy_signal_is_computed(self, tmp_path, measured):
        signal = get_signal(_write(tmp_path, STEP))
        assert measured == []
        signal.compute()
        assert measured == [len(STEP)]

    @pytest.mark.parametrize("told_by", ["time", "size"])
    def test_again_for_a_file_written_again(self, tmp_path, measured, told_by):
        path = _write(tmp_path, STEP)
        compute_sum_signal(path)
        stat = Path(path).stat()
        if told_by == "time":
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1))
        else:
            with h5py.File(path, "a") as h5:
                h5["More"] = np.ones(1000)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        compute_sum_signal(path)
        assert len(measured) == 2


def test_a_period_whose_ions_disagree_is_used_as_it_is_and_logged(tmp_path, caplog):
    """The two ions of the file's first and third period moved apart."""
    peaks = [DEFAULT_PEAKS[1], DEFAULT_PEAKS[2]]
    path = _write(tmp_path, [BEFORE] * 9, peaks=peaks)
    _claim(path, REDUCED, [AFTER] * 2 + [BEFORE] * 4 + [AFTER] * 3)
    split = int((peak_centre(37.0284, *BEFORE) + peak_centre(59.0491, *BEFORE)) / 2)
    with h5py.File(path, "a") as h5:
        rows = h5[INTENSITIES][:]
        for cycle in (0, 1, 6, 7, 8):
            rows[cycle, split:] = np.roll(rows[cycle, split:], 8)
        h5[INTENSITIES][:] = rows
    with caplog.at_level(logging.INFO, logger="mascope_ionicon.ionitof"):
        total, _ = compute_sum_signal(path)
    np.testing.assert_array_equal(total.values, _raw_sum(path, total.mz.values))
    assert [(r.levelname, r.message) for r in caplog.records] == [
        (
            "INFO",
            "data.h5: the peaks moved in 0 of 9 cycles, over 3 calibration periods",
        ),
        (
            "WARNING",
            "data.h5: how far the peaks moved in 2 calibration periods is not "
            "clear, so their 5 cycles are used as they are",
        ),
    ]


def test_the_fixtures_step_is_too_small_to_follow():
    """Its calibration steps by 0.1 bin after the second cycle."""
    total, _ = compute_sum_signal(str(FIXTURE))
    np.testing.assert_allclose(
        total.values, _raw_sum(FIXTURE, total.mz.values), rtol=1e-12
    )


class TestResampling:
    N = 400

    @pytest.fixture
    def spectrum(self):
        return np.random.default_rng(3).poisson(5.0, self.N).astype(np.float32)

    def _resample(self, spectrum, movement, bins=None):
        resample = Resampling(movement, bins or slice(0, self.N), self.N)
        return resample(spectrum[resample.source])

    @pytest.mark.parametrize("offset", [3.0, -3.0])
    def test_by_whole_bins_it_shifts(self, spectrum, offset):
        """What the reference has at bin 100, the spectrum has at 103."""
        out = self._resample(spectrum, Movement(offset), slice(50, 300))
        shift = int(offset)
        np.testing.assert_allclose(out, spectrum[50 + shift : 300 + shift])

    def test_a_part_of_a_bin_is_shared_by_overlap(self):
        spectrum = np.zeros(self.N)
        spectrum[100] = 8.0
        out = self._resample(spectrum, Movement(0.25))
        assert out[99] == pytest.approx(2.0)
        assert out[100] == pytest.approx(6.0)
        assert out.sum() == pytest.approx(8.0, rel=1e-12)

    @pytest.mark.parametrize("slope", [0.013, -0.013, 1.4])
    def test_a_stretch_keeps_the_counts_and_moves_them(self, spectrum, slope):
        """Also one where a bin overlaps three."""
        spectrum[:150] = spectrum[250:] = 0.0
        movement = Movement(-200.0 * slope, slope)
        out = self._resample(spectrum, movement)
        assert out.sum() == pytest.approx(spectrum.sum(), rel=1e-9)
        bins = np.arange(self.N)
        was = (bins * spectrum).sum() / spectrum.sum()
        now = (bins * out).sum() / out.sum()
        assert now + movement.at(now) == pytest.approx(was, abs=0.01)

    @pytest.mark.parametrize("offset", [7.5, -7.5])
    def test_counts_moved_off_the_axis_are_gone(self, offset):
        """And the bins that come from off it are empty."""
        out = self._resample(np.ones(self.N), Movement(offset))
        assert out.sum() == pytest.approx(self.N - 7.5)
        empty = out[-7:] if offset > 0 else out[:7]
        np.testing.assert_array_equal(empty, 0.0)

    @pytest.mark.parametrize("offset", [50.0, -50.0])
    def test_bins_wholly_off_the_raw_axis_are_empty(self, offset):
        bins = slice(self.N - 5, self.N) if offset > 0 else slice(0, 5)
        out = self._resample(np.ones(self.N), Movement(offset), bins)
        np.testing.assert_array_equal(out, np.zeros(5))

    def test_what_did_not_move_is_returned_as_it_is(self, spectrum):
        resample = Resampling(STILL, slice(10, 20), self.N)
        assert resample.source == slice(10, 20)
        part = spectrum[10:20]
        assert resample(part) is part


class TestMeasuring:
    """On two periods of three cycles, the second the reference."""

    A, B = 10_000.0, -20_000.0
    BINS = 110_000
    MASSES = (19.02, 33.03, 47.05, 59.05, 79.05, 107.09, 137.13)

    def _spectrum(self, centres, counts=5000.0, resolution=4000.0, sigmas=9.0):
        spectrum = np.zeros(self.BINS)
        for centre, n in zip(
            centres, np.broadcast_to(counts, len(centres)), strict=True
        ):
            sigma = (centre - self.B) / (2 * resolution) / 2.3548
            bins = np.arange(
                int(centre - sigmas * sigma), int(centre + sigmas * sigma) + 1
            )
            shape = np.exp(-0.5 * ((bins - centre) / sigma) ** 2)
            inside = (bins >= 0) & (bins < self.BINS)
            spectrum[bins[inside]] += (n * shape / shape.sum())[inside]
        return spectrum

    def _centres(self, masses=None):
        masses = self.MASSES if masses is None else masses
        return np.array([peak_centre(mz, self.A, self.B) for mz in masses])

    def _measure(self, moved, reference, stored=(0.0, 0.0), first_bin=12_000):
        """The movement of a period of which each cycle is ``moved``."""
        pairs = [(self.A + stored[0], self.B + stored[1] + 1e-3)] * 3
        pairs += [(self.A, self.B)] * 3
        spectra = [moved] * 3 + [reference] * 3
        movements = measure_movements(
            spectra.__getitem__, MassCalibration(np.array(pairs), "test"), first_bin
        )
        assert movements[3:] == [STILL] * 3
        assert movements[0] == movements[1] == movements[2]
        return movements[0]

    def test_a_line_through_the_ions(self):
        centres = self._centres()
        movement = self._measure(
            self._spectrum(centres + 2.0 + 5e-5 * centres), self._spectrum(centres)
        )
        np.testing.assert_allclose(
            movement.at(centres), 2.0 + 5e-5 * centres, atol=0.02
        )

    def test_a_stretch_about_an_ion_that_stays(self):
        centres = self._centres()
        moved = 5e-5 * (centres - centres[3])
        movement = self._measure(
            self._spectrum(centres + moved), self._spectrum(centres)
        )
        np.testing.assert_allclose(movement.at(centres), moved, atol=0.02)

    def test_three_widths_are_found_without_the_calibration(self):
        """Where nothing of the peak is left in the ion's old place."""
        centres = self._centres([19.02, 21.02, 24.03])
        moved = self._spectrum(centres + 17.0, sigmas=3.0)
        movement = self._measure(moved, self._spectrum(centres, sigmas=3.0))
        np.testing.assert_allclose(movement.at(centres), 17.0, atol=0.1)

    def test_an_ion_of_more_counts_counts_for_more(self):
        centres = self._centres([58.05, 65.05])
        counts = [50_000.0, 110.0]
        movement = self._measure(
            self._spectrum(centres + [3.0, 3.6], counts),
            self._spectrum(centres, counts),
        )
        assert movement.at(centres[0]) == pytest.approx(3.15, abs=0.05)

    def test_it_does_in_a_line_as_well(self):
        """One strong ion among three weak ones, which are 0.8 bins off it."""
        centres = self._centres([59.05, 66.05, 79.05, 93.07])
        counts = [110.0, 110.0, 50_000.0, 110.0]
        movement = self._measure(
            self._spectrum(centres + [3.8, 3.8, 3.0, 3.8], counts),
            self._spectrum(centres, counts),
        )
        # The mean of the four is 3.6.
        assert movement.at(centres[2]) == pytest.approx(3.35, abs=0.1)

    def test_less_than_half_a_bin_is_left(self):
        centres = self._centres()
        reference = self._spectrum(centres)
        assert self._measure(self._spectrum(centres + 0.45), reference) == STILL
        assert self._measure(self._spectrum(centres + 0.55), reference) != STILL

    def test_a_movement_of_many_widths_is_found_where_the_calibration_says(self):
        """Further than the search goes by itself."""
        centres = self._centres()
        moved, reference = self._spectrum(centres + 200.0), self._spectrum(centres)
        movement = self._measure(moved, reference, stored=(0.0, 200.0))
        np.testing.assert_allclose(movement.at(centres), 200.0, atol=0.05)
        assert self._measure(moved, reference) == STILL

    @pytest.mark.parametrize(
        "stored, offset",
        # About 200 bins at these ions, and 300 to 330.
        [((100.0, -240.0), 150.0), ((50.0, 80.0), 300.0)],
        ids=["a and b against each other", "a and b together"],
    )
    def test_how_far_to_look_is_what_the_two_calibrations_differ_by(
        self, stored, offset
    ):
        """The peaks need not have moved as the calibrations say. With the wrong
        sign for what ``a`` changed by, the first is looked for too far and is
        found, and the second not far enough."""
        centres = self._centres([19.02, 21.02, 24.03])
        moved, reference = self._spectrum(centres + offset), self._spectrum(centres)
        movement = self._measure(moved, reference, stored=stored)
        np.testing.assert_allclose(movement.at(centres), offset, atol=0.05)

    def test_it_is_not_looked_for_at_the_next_nominal_mass(self):
        """A calibration far off does not lead to a taller neighbour 1 Da up."""
        light = self._centres([59.05, 79.05])
        both = self._centres([59.05, 79.05, 60.05, 80.05])
        moved = self._spectrum(both + 2.0, [5000.0, 5000.0, 50_000.0, 50_000.0])
        movement = self._measure(moved, self._spectrum(light), stored=(0.0, 700.0))
        np.testing.assert_allclose(movement.at(light), 2.0, atol=0.1)

    def test_an_ion_that_goes_its_own_way_does_not_carry_the_line(self):
        centres = self._centres()
        moved = centres + 3.0
        moved[3] += 6.0
        movement = self._measure(self._spectrum(moved), self._spectrum(centres))
        np.testing.assert_allclose(movement.at(centres), 3.0, atol=0.3)

    def test_ions_that_do_not_move_together_say_nothing(self):
        centres = self._centres()
        apart = np.array([5.0, -6.0, 2.0, -3.0, 8.0, -8.0, 0.0])
        moved = self._spectrum(centres + apart)
        movement = self._measure(moved, self._spectrum(centres))
        assert movement == STILL
        assert not movement.agreed

    #: The larger of two ions of one nominal mass changes between the periods: 10
    #: to 1 in the reference and 1 to 10 in the period.
    ISOBARS = (69.0335, 69.0699)

    def _swapped(self, others, offset=0.0, mass=0.0):
        """The movement of a period in which the isobars changed places in size.

        :param mass: How much heavier than at m/z 69 they are.
        """
        masses = [*others, *(mz + mass for mz in self.ISOBARS)]
        centres = self._centres(masses)
        larger, smaller = 5000.0, 500.0
        rest = [5000.0] * len(others)
        return self._measure(
            self._spectrum(centres + offset, [*rest, smaller, larger]),
            self._spectrum(centres, [*rest, larger, smaller]),
        )

    @pytest.mark.parametrize("offset", [0.0, 3.0])
    @pytest.mark.parametrize(
        "others",
        [(), (21.02,), (21.02, 37.03), (59.05, 79.05)],
        ids=["alone", "with one", "with two lighter", "between two"],
    )
    def test_few_ions_and_one_followed_wrongly_move_nothing(self, others, offset):
        """It is 23 bins off. With so few others nothing says which one is, and it
        is told that the ions do not agree."""
        movement = self._swapped(others, offset)
        assert movement == STILL
        assert not movement.agreed

    def test_three_ions_cannot_say_which_of_four_is_wrong(self):
        movement = self._swapped((21.02, 30.0, 37.03), 3.0)
        assert movement == STILL
        assert not movement.agreed

    @pytest.mark.parametrize("mass", [0.0, 68.0])
    def test_four_ions_outvote_one_followed_wrongly(self, mass):
        """It takes no part in the line, also where it is far from the others."""
        others = (21.02, 30.0, 37.03, 45.03)
        movement = self._swapped(others, 3.0, mass)
        np.testing.assert_allclose(movement.at(self._centres(others)), 3.0, atol=0.05)
        assert movement.slope == pytest.approx(0.0, abs=2e-6)
        assert self._swapped(others, 0.0, mass).agreed

    def test_half_of_the_ions_do_not_outvote_the_other_half(self):
        centres = self._centres((*self.MASSES, 93.07))
        moved = centres + [3.0, 3.0, 3.0, 3.0, -7.0, 9.0, -12.0, 14.0]
        movement = self._measure(self._spectrum(moved), self._spectrum(centres))
        assert movement == STILL
        assert not movement.agreed

    @pytest.mark.parametrize("masses", [(37.03, 59.05), (21.02, 59.05, 107.09)])
    def test_few_ions_that_agree_give_a_level(self, masses):
        centres = self._centres(masses)
        apart = np.linspace(-0.2, 0.2, len(masses))
        movement = self._measure(
            self._spectrum(centres + 3.0 + apart), self._spectrum(centres)
        )
        assert movement.slope == 0.0
        assert movement.offset == pytest.approx(3.0, abs=0.15)

    def test_few_ions_have_to_agree_all(self):
        """Here two of three do, and the third is four errors off."""
        centres = self._centres([59.05, 79.05, 107.09])
        movement = self._measure(
            self._spectrum(centres + [3.0, 3.0, 4.5]), self._spectrum(centres)
        )
        assert movement == STILL
        assert not movement.agreed

    @pytest.mark.parametrize("offset", [3.0, -3.0])
    def test_a_lone_ion_moves_nothing(self, offset):
        centre = self._centres([19.02])
        reference = self._spectrum(centre)
        moved = self._measure(self._spectrum(centre + offset), reference)
        assert moved == STILL
        assert not moved.agreed
        # Less than half a bin is nothing to tell, however well it is known.
        assert self._measure(self._spectrum(centre + 0.45), reference).agreed

    def test_a_lone_ion_off_by_its_counting_noise_did_not_move(self):
        """110 counts a cycle put its centre within half a bin."""
        centre = self._centres([59.05])
        spectra = (self._spectrum(at, 110.0) for at in (centre + 0.9, centre))
        assert self._measure(*spectra).agreed

    def test_an_ion_across_two_parts_of_the_axis_is_one_ion(self):
        """Taken for two it would confirm itself."""
        parts = np.array_split(np.arange(12_000, self.BINS), 32)
        centre = np.array([parts[15][-1] + 0.5])
        reference = self._spectrum(centre)
        # Each side of the edge has its tallest bin on this peak.
        assert reference[parts[15]].argmax() == parts[15].size - 1
        assert reference[parts[16]].argmax() == 0
        assert self._measure(self._spectrum(centre + 3.0), reference) == STILL

    def test_ions_too_close_together_give_no_slope(self):
        """The line through the four would be 9 bins off at the axis's end."""
        centres = self._centres([54.05, 59.05, 64.05, 69.05])
        apart = np.linspace(-1.0, 1.0, 4)
        steep = 2.0 / (centres[-1] - centres[0])
        spectra = (
            self._spectrum(at, 110.0, resolution=1500.0)
            for at in (centres + 3.0 + apart, centres)
        )
        movement = self._measure(*spectra)
        assert movement.at(centres).mean() == pytest.approx(3.0, abs=0.1)
        assert 0 < movement.slope < 0.5 * steep

    @pytest.mark.parametrize("few", ["moved", "reference"])
    def test_an_ion_of_few_counts_is_not_followed(self, few):
        centres = self._centres()
        # 90 counts in the three cycles; the limit is 300.
        counts = {"moved": 5000.0, "reference": 5000.0, few: 30.0}
        moved = self._spectrum(centres + 3.0, counts["moved"])
        reference = self._spectrum(centres, counts["reference"])
        assert self._measure(moved, reference) == STILL

    @pytest.mark.parametrize("empty", ["moved", "reference", "both"])
    def test_an_empty_spectrum_moved_nowhere(self, empty):
        full, none = self._spectrum(self._centres()), np.zeros(self.BINS)
        moved = none if empty in ("moved", "both") else full
        reference = none if empty in ("reference", "both") else full
        assert self._measure(moved, reference) == STILL

    def test_a_plateau_is_no_ion(self):
        """Wider than a peak, and its edges do not move."""
        centres = self._centres()
        reference = self._spectrum(centres)
        moved = self._spectrum(centres + 3.0)
        for spectrum in (moved, reference):
            spectrum[85_000:90_000] += 2000.0
        np.testing.assert_allclose(
            self._measure(moved, reference).at(centres), 3.0, atol=0.05
        )

    def test_a_hump_wider_than_any_peak_is_no_ion(self):
        """Two of 300 bins at half their height, and they moved."""
        centre = np.array([80_000.0, 90_000.0])
        moved, reference = (
            self._spectrum(at, resolution=175.0) for at in (centre + 40.0, centre)
        )
        assert self._measure(moved, reference) == STILL

    def test_ions_before_the_first_bin_are_not_followed(self):
        """Below the m/z the reader keeps there are no ions to trust."""
        below = [2000.0, 5000.0, 8000.0, 11_000.0]
        centres = np.array([*below, *self._centres([59.05])])
        moved = self._spectrum(centres + [3.0, 3.0, 3.0, 3.0, 0.0])
        reference = self._spectrum(centres)
        assert self._measure(moved, reference) == STILL
        assert self._measure(moved, reference, first_bin=0) != STILL

    @pytest.mark.parametrize(
        "bins",
        [4.0, 12.0, 25.0],
        ids=["cut", "with both sides", "without its surroundings"],
    )
    def test_a_peak_at_the_end_of_the_axis_is_passed_over(self, bins):
        centres = np.array([*self._centres(), self.BINS - bins])
        moved = self._spectrum(centres + 3.0)
        movement = self._measure(moved, self._spectrum(centres))
        np.testing.assert_allclose(movement.at(centres[:-1]), 3.0, atol=0.05)

    def test_a_peak_at_the_start_of_the_axis_is_passed_over(self):
        centres = np.array([8.0, *self._centres()])
        moved = self._spectrum(centres + 3.0)
        movement = self._measure(moved, self._spectrum(centres), first_bin=0)
        np.testing.assert_allclose(movement.at(centres[1:]), 3.0, atol=0.05)

    def test_counting_noise_moves_no_period(self):
        rng = np.random.default_rng(5)
        rate = self._spectrum(self._centres(), 1000.0)
        for _ in range(20):
            assert self._measure(rng.poisson(rate), rng.poisson(rate)) == STILL

    def test_a_long_period_is_measured_on_ten_cycles_spread_over_it(self):
        centres = self._centres()
        read = []
        spectra = [self._spectrum(centres + 2.0), self._spectrum(centres)]

        def spectrum(cycle):
            read.append(cycle)
            return spectra[int(cycle >= 100)]

        pairs = [(self.A, self.B + 2.0)] * 100 + [(self.A, self.B)] * 4
        calibration = MassCalibration(np.array(pairs), "test")
        movements = measure_movements(spectrum, calibration, 12_000)
        assert len(movements) == 104
        assert movements[0].at(centres[0]) == pytest.approx(2.0, abs=0.02)
        assert sorted(read) == [*range(0, 100, 11), 100, 101, 102, 103]

    def test_each_period_has_a_movement_of_its_own(self):
        centres = self._centres()
        offsets = [4.0, 0.0, -3.0]
        spectra = [self._spectrum(centres + offset) for offset in offsets]
        pairs = [(self.A, self.B + offset) for offset in offsets]
        calibration = MassCalibration(np.repeat(pairs, [2, 3, 2], axis=0), "test")
        cycles = np.repeat([0, 1, 2], [2, 3, 2])
        movements = measure_movements(
            lambda cycle: spectra[cycles[cycle]], calibration, 12_000
        )
        measured = [movement.at(50_000) for movement in movements]
        np.testing.assert_allclose(measured, [4, 4, 0, 0, 0, -3, -3], atol=0.02)

    def test_nothing_is_read_under_one_calibration(self):
        calibration = MassCalibration(np.array([(self.A, self.B)] * 3), "test")
        assert measure_movements(None, calibration, 0) == [STILL] * 3
