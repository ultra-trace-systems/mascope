"""
The mass calibration of an IoniTOF file (``mascope_ionicon.calibration``): which
of its calibrations the reader takes, and the m/z axis it makes.
"""

from pathlib import Path

import h5py
import numpy as np
import pytest
from ionicon_test_support import (
    ACQUISITION,
    DEFAULT_CALIBRATION,
    DEFAULT_PEAKS,
    REDUCED,
    peak_centre,
    write_ionitof_file,
)

from mascope_ionicon.calibration import MISC_A, MassCalibration, mz_axis
from mascope_ionicon.ionitof import compute_sum_signal, read_acquisition
from mascope_tofwerk.calibration import tof_to_mass


FIXTURE = Path(__file__).parent / "test_files" / "zenodo13869976_test3_7_5cycles.h5"

# A step between the second and the third cycle, and a recalibration that puts
# the peaks about 100 ppm elsewhere.
STEP = [(10_000.0, -20_000.0)] * 2 + [(10_004.5, -20_013.25)] * 2
OTHER = (10_001.0, -20_005.5)


def _write(tmp_path, layout, **kwargs):
    return str(write_ionitof_file(tmp_path / "data.h5", layout, **kwargs))


def _calibration(path):
    with h5py.File(path, "r") as h5:
        return read_acquisition(h5).calibration


def _replace(path, name, data):
    with h5py.File(path, "a") as h5:
        if name in h5:
            del h5[name]
        h5[name] = data


def _highest_bin_is_at_each_peak(path):
    spectrum, _ = compute_sum_signal(path)
    for peak in DEFAULT_PEAKS:
        near = spectrum.sel(mz=slice(peak.mz - 0.2, peak.mz + 0.2))
        counts = near.values
        centroid = (counts * near.mz.values).sum() / counts.sum()
        assert centroid == pytest.approx(peak.mz, rel=1e-6)


class TestTheAcquisitionsOwnComesFirst:
    def test_the_acquisition_layout_reads_caldata(self, tmp_path):
        path = _write(tmp_path, ACQUISITION, calibration=STEP)
        # As after Ionicon's Viewer, which adds a calibration of its own.
        _replace(path, "PROCESSED/MassCalibration/ParametersData", [OTHER] * 4)
        calibration = _calibration(path)
        assert calibration.source == "CALdata/Spectrum"
        np.testing.assert_array_equal(calibration.per_cycle, STEP)

    def test_the_reduced_layout_reads_misc_and_not_processed(self, tmp_path):
        path = _write(tmp_path, REDUCED, calibration=STEP, processed_calibration=OTHER)
        calibration = _calibration(path)
        assert calibration.source == "AddTraces/Misc"
        np.testing.assert_array_equal(calibration.per_cycle, STEP)

    def test_the_peaks_are_where_the_acquisition_put_them(self, tmp_path):
        _highest_bin_is_at_each_peak(
            _write(tmp_path, REDUCED, processed_calibration=OTHER)
        )

    def test_an_untouched_file_has_no_processed(self, tmp_path):
        path = _write(tmp_path, REDUCED, processed=False)
        assert _calibration(path).source == "AddTraces/Misc"
        _highest_bin_is_at_each_peak(path)

    def test_a_file_with_only_processed_reads_that_and_says_so(self, tmp_path):
        path = _write(tmp_path, REDUCED, calibration=STEP, misc_calibration=False)
        calibration = _calibration(path)
        assert calibration.source == "PROCESSED/MassCalibration"
        np.testing.assert_array_equal(calibration.per_cycle, STEP)

    def test_misc_traces_without_a_calibration(self, tmp_path):
        """One of the two names is missing: neither is used."""
        path = _write(tmp_path, REDUCED, processed_calibration=OTHER)
        with h5py.File(path, "a") as h5:
            info = h5["AddTraces/Misc/Info"][:]
            info[0][info[0] == MISC_A.encode()] = b"Misc.Something_Else"
            h5["AddTraces/Misc/Info"][:] = info
        assert _calibration(path).source == "PROCESSED/MassCalibration"

    def test_padded_names_are_matched(self, tmp_path):
        path = _write(tmp_path, REDUCED, processed_calibration=OTHER)
        with h5py.File(path, "a") as h5:
            info = h5["AddTraces/Misc/Info"][:]
            info[0] = [b" " + name + b"  " for name in info[0]]
            h5["AddTraces/Misc/Info"][:] = info
        assert _calibration(path).source == "AddTraces/Misc"

    def test_names_are_latin_1(self, tmp_path):
        """A degree sign is one byte there, and no character in UTF-8."""
        path = _write(tmp_path, REDUCED, processed_calibration=OTHER)
        with h5py.File(path, "a") as h5:
            info = h5["AddTraces/Misc/Info"][:]
            info[0][-1] = "Misc.Box [°C]".encode("latin-1")
            h5["AddTraces/Misc/Info"][:] = info
        assert _calibration(path).source == "AddTraces/Misc"

    def test_the_fixture_reads_what_ionitof_calibrated_with(self):
        """Its ``PROCESSED`` pairs are near (22315.5, -39042)."""
        calibration = _calibration(FIXTURE)
        assert calibration.source == "AddTraces/Misc"
        first, second = (22314.137, -39035.414), (22314.152, -39035.594)
        np.testing.assert_allclose(
            calibration.per_cycle, [first] * 2 + [second] * 3, rtol=0, atol=1e-3
        )


class TestCalibrationPoints:
    """``CALdata/Spectrum`` is there and empty: the points of ``Mapping`` give
    one pair for the whole file."""

    def test_the_pair_is_solved_from_two_points(self, tmp_path):
        path = _write(
            tmp_path, ACQUISITION, cal_spectrum=False, calibrants=(21.0221, 203.943)
        )
        calibration = _calibration(path)
        assert calibration.source == "CALdata/Mapping"
        assert calibration.per_cycle.shape == (4, 2)
        np.testing.assert_allclose(
            calibration.per_cycle, [DEFAULT_CALIBRATION] * 4, rtol=1e-10
        )
        _highest_bin_is_at_each_peak(path)

    def test_more_points_are_fitted_by_least_squares(self, tmp_path):
        path = _write(tmp_path, ACQUISITION, cal_spectrum=False)
        mz = np.array([21.0221, 59.0491, 137.1325, 203.943])
        bins = 10_000.0 * np.sqrt(mz) - 20_000.0 + np.array([0.4, -0.7, 0.2, 0.3])
        _replace(path, "CALdata/Mapping", np.column_stack([mz, bins]))
        a, b = np.polyfit(np.sqrt(mz), bins, 1)
        np.testing.assert_allclose(_calibration(path).file_level, (a, b), rtol=1e-9)

    def test_an_unused_point_is_left_out(self, tmp_path):
        path = _write(tmp_path, ACQUISITION, cal_spectrum=False)
        points = [
            (mz, peak_centre(mz, *DEFAULT_CALIBRATION)) for mz in (21.0221, 137.1325)
        ]
        unused = [(0.0, 0.0), (np.nan, 5.0), (59.0, np.nan)]
        _replace(path, "CALdata/Mapping", [*points, *unused])
        np.testing.assert_allclose(
            _calibration(path).file_level, DEFAULT_CALIBRATION, rtol=1e-10
        )

    def test_one_mz_is_not_enough(self, tmp_path):
        """The next source is asked."""
        path = _write(tmp_path, ACQUISITION, cal_spectrum=False)
        _replace(path, "CALdata/Mapping", [(59.0, 56_811.0), (59.0, 56_812.0)])
        _replace(path, "PROCESSED/MassCalibration/ParametersData", [OTHER] * 4)
        assert _calibration(path).source == "PROCESSED/MassCalibration"

    @pytest.mark.parametrize(
        "empty",
        [np.zeros((4, 2)), np.full((4, 2), np.nan), np.empty(0), np.ones((4, 1))],
        ids=["zeros", "nan", "no shape", "one column"],
    )
    def test_a_spectrum_without_a_pair_is_empty(self, tmp_path, empty):
        path = _write(tmp_path, ACQUISITION)
        _replace(path, "CALdata/Spectrum", empty)
        assert _calibration(path).source == "CALdata/Mapping"


class TestPerCycle:
    def test_a_cycle_without_a_pair_goes_by_the_last_one(self, tmp_path):
        """A cycle before the first pair goes by the first."""
        path = _write(tmp_path, ACQUISITION, cycles=6)
        first, second = STEP[0], STEP[-1]
        _replace(
            path,
            "CALdata/Spectrum",
            [(0.0, 0.0), first, (np.nan, np.nan), second],
        )
        np.testing.assert_array_equal(
            _calibration(path).per_cycle, [first] * 3 + [second] * 3
        )

    def test_the_pairs_are_those_of_the_recorded_cycles(self, tmp_path):
        pairs = [(10_000.0 + i, -20_000.0 - i) for i in range(4)]
        path = _write(tmp_path, ACQUISITION, calibration=pairs)
        with h5py.File(path, "a") as h5:
            h5["SPECdata/Times"][1] = 0.0
        np.testing.assert_array_equal(
            _calibration(path).per_cycle, [pairs[0], pairs[2], pairs[3]]
        )

    def test_a_period_is_a_run_of_cycles_with_one_pair(self):
        """A pair that comes back starts a period of its own, and a step in one
        parameter is a step."""
        a, b, c = (1.0, 2.0), (1.0, 3.0), (4.0, 3.0)
        calibration = MassCalibration(np.array([a, a, b, c, c, c, a]), "test")
        assert calibration.periods == [
            slice(0, 2),
            slice(2, 3),
            slice(3, 6),
            slice(6, 7),
        ]
        assert MassCalibration(np.array([a]), "test").periods == [slice(0, 1)]

    @pytest.mark.parametrize(
        "lengths, reference",
        [
            ([4], 0),
            ([9, 2], 1),
            ([9, 2, 5, 3], 2),
            ([2, 6, 6, 6, 2], 2),
            ([2, 6, 6], 2),
        ],
        ids=["the only one", "not the first", "the longest", "the middle", "of two"],
    )
    def test_the_file_level_pair_is_the_reference_periods(self, lengths, reference):
        """A pair of the file, where the median of each parameter is none."""
        pairs = [(10_000.0 + i, -20_000.0 - 3 * i**2) for i in range(len(lengths))]
        per_cycle = np.repeat(np.array(pairs), lengths, axis=0)
        calibration = MassCalibration(per_cycle, "test")
        assert calibration.reference_period == calibration.periods[reference]
        assert calibration.file_level == pairs[reference]
        assert calibration.mz_calibration == {"mode": 0, "par": [*pairs[reference]]}

    def test_it_is_tofdaqs_mode_0(self):
        calibration = MassCalibration(np.array([DEFAULT_CALIBRATION]), "test")
        record = calibration.mz_calibration
        centre = peak_centre(59.0491, *DEFAULT_CALIBRATION)
        assert tof_to_mass(centre, record["mode"], record["par"]) == pytest.approx(
            59.0491, rel=1e-12
        )


class TestAxis:
    def test_it_starts_at_the_first_bin_at_mz_10(self):
        first, mz = mz_axis(50_000, 10_000.0, -20_000.0)
        assert first == int(np.ceil(10_000 * np.sqrt(10) - 20_000))
        assert mz.size == 50_000 - first
        assert 10.0 <= mz[0] < 10.001
        assert mz[-1] == pytest.approx(((49_999 + 20_000) / 10_000) ** 2)

    def test_a_late_axis_keeps_every_bin(self):
        """File A's: its first bin is at m/z 14.4 already."""
        first, mz = mz_axis(154_914, 6786.033, -25_766.73)
        assert first == 0
        assert mz.size == 154_914
        assert mz[0] == pytest.approx(14.417, abs=1e-3)

    def test_bins_before_the_origin_have_no_mz(self):
        """With a positive b, the bins before it square to a mirrored axis."""
        first, mz = mz_axis(150_000, 10_000.0, 80_000.0)
        assert first == int(np.ceil(10_000 * np.sqrt(10) + 80_000))
        assert (np.diff(mz) > 0).all()

    def test_a_calibration_that_leaves_no_bin_is_refused(self):
        with pytest.raises(ValueError, match="below m/z 10"):
            mz_axis(1000, 10_000.0, -20_000.0)
