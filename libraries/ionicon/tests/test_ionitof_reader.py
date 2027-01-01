"""
The IoniTOF reader (``mascope_ionicon.ionitof``) on synthetic files of both
layouts and on the committed fixture.

It answers as the TOFWERK reader does: the same functions, in ions per second
per time bin, on the times and the m/z axis the file's own calibration gives.
"""

import inspect
import logging
import tracemalloc
from datetime import UTC, datetime, timedelta
from pathlib import Path

import dask.array as da
import h5py
import numpy as np
import pytest
from ionicon_test_support import (
    ACQUISITION,
    DEFAULT_BINS,
    DEFAULT_PEAKS,
    LAYOUTS,
    REDUCED,
    Peak,
    write_ionitof_file,
)

from mascope_ionicon import ionitof
from mascope_ionicon.ionitof import (
    INTENSITIES,
    TIMES,
    UnknownLayoutError,
    compute_sum_signal,
    get_peak_timeseries,
    get_polarity_options,
    get_scan_timestamps,
    get_signal,
    get_tic_per_scan,
    is_ionitof,
    is_ptr,
    read_acquisition,
)
from mascope_tofwerk import tofwerk
from mascope_tofwerk.tofwerk import ExternalReferenceError, NoScansRecordedError


FIXTURE = (
    Path(__file__).parent / "test_files" / "zenodo13869976_test3_7_5cycles.h5"
).as_posix()

START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
LABVIEW_EPOCH = datetime(1904, 1, 1, tzinfo=UTC)

TOTAL = sum(peak.area for peak in DEFAULT_PEAKS)
ACETONE = Peak(59.0491, 800.0, 4000.0)


def _write(tmp_path, layout=REDUCED, name="data.h5", **kwargs):
    return str(write_ionitof_file(tmp_path / name, layout, **kwargs))


def _acquisition(path):
    with h5py.File(path, "r") as h5:
        return read_acquisition(h5)


def _labview_column(layout):
    return 2 if layout == ACQUISITION else 1


def _set_times(path, layout, seconds):
    """Give the cycles other times, in seconds from the first one's."""
    with h5py.File(path, "a") as h5:
        times = h5[TIMES][:]
        column = _labview_column(layout)
        times[:, column] = times[0, column] + np.asarray(seconds, dtype=float)
        h5[TIMES][:] = times


def _window(mz, peak):
    """The m/z within two FWHM of a peak: all of a Gaussian's counts."""
    half = 2 * peak.mz / peak.resolution
    return (mz > peak.mz - half) & (mz < peak.mz + half)


def _area(spectrum, peak, sample_interval=1.0):
    """A peak's area as Mascope takes a TOF peak's: the sum of its bins times
    the sample interval."""
    return float(spectrum[_window(spectrum.mz.values, peak)].sum()) * sample_interval


class TestWhichReaderAndWhichVendor:
    def _tofdaq_file(self, path, ptr):
        """TofDaq's layout, with Ionicon's PTR groups as the public ptairData
        files have them, and like twelve of those without an attribute."""
        with h5py.File(path, "w") as h5:
            h5["FullSpectra/TofData"] = np.ones((2, 10, 1, 50), dtype=np.float32)
            h5["TimingData/BufTimes"] = np.arange(20.0).reshape(2, 10)
            if ptr:
                h5["AddTraces/PTR-Instrument/TwData"] = np.ones((2, 10, 3))
                h5["AddTraces/PTR-Instrument/TwInfo"] = np.array(
                    [b"Udrift[V]", b"p-Drift[mbar]", b"E/N[Td]"], dtype="S256"
                )

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_a_synthetic_ionitof_file_is_both(self, tmp_path, layout):
        with h5py.File(_write(tmp_path, layout), "r") as h5:
            assert is_ionitof(h5) is True
            assert is_ptr(h5) is True

    def test_the_fixture_is_both(self):
        with h5py.File(FIXTURE, "r") as h5:
            assert is_ionitof(h5) is True
            assert is_ptr(h5) is True

    def test_a_tofdaq_file_with_ptr_groups_is_a_ptr_file_only(self, tmp_path):
        self._tofdaq_file(tmp_path / "data.h5", ptr=True)
        with h5py.File(tmp_path / "data.h5", "r") as h5:
            assert is_ionitof(h5) is False
            assert is_ptr(h5) is True

    def test_a_plain_tofdaq_file_is_neither(self, tmp_path):
        self._tofdaq_file(tmp_path / "data.h5", ptr=False)
        with h5py.File(tmp_path / "data.h5", "r") as h5:
            assert is_ionitof(h5) is False
            assert is_ptr(h5) is False

    @pytest.mark.parametrize("value", ["IoniTof", b"IoniTof 4", np.array([b"IoniTof"])])
    def test_the_instrument_type_alone_is_enough(self, tmp_path, value):
        with h5py.File(tmp_path / "data.h5", "w") as h5:
            h5.attrs["InstrumentType"] = value
            assert is_ionitof(h5) is True

    @pytest.mark.parametrize("value", [None, "TOF", np.array([], dtype="S8")])
    def test_the_spectra_alone_are_enough(self, tmp_path, value):
        with h5py.File(tmp_path / "data.h5", "w") as h5:
            if value is not None:
                h5.attrs["InstrumentType"] = value
            assert is_ionitof(h5) is False
            h5[INTENSITIES] = np.ones((2, 5))
            assert is_ionitof(h5) is True
            h5["FullSpectra/TofData"] = np.ones((2, 1, 1, 5))
            assert is_ionitof(h5) is False

    def test_only_a_group_named_ptr_counts(self, tmp_path):
        with h5py.File(tmp_path / "data.h5", "w") as h5:
            h5["PTR-Instrument/Data"] = np.ones(3)
            assert is_ptr(h5) is False
            h5["AddTraces/Misc/Data"] = np.ones(3)
            h5["AddTraces/PTR-Table"] = np.ones(3)
            h5["AddTraces/PTR-Gone"] = h5py.SoftLink("/Nowhere")
            assert is_ptr(h5) is False
            h5.create_group("AddTraces/PTR-Instrument")
            assert is_ptr(h5) is True


class TestTheTofwerkReadersFunctions:
    @pytest.mark.parametrize(
        "name",
        [
            "get_polarity_options",
            "get_signal",
            "compute_sum_signal",
            "get_tic_per_scan",
            "get_scan_timestamps",
            "get_peak_timeseries",
        ],
    )
    def test_same_arguments_and_defaults(self, name):
        def arguments(module):
            parameters = inspect.signature(getattr(module, name)).parameters
            return [(p.name, p.default) for p in parameters.values()]

        assert arguments(ionitof) == arguments(tofwerk)

    def test_polarity_is_positive(self):
        assert get_polarity_options(FIXTURE) == "+"

    def test_a_file_that_refers_to_another_is_refused(self, tmp_path):
        path = _write(tmp_path)
        other = _write(tmp_path, name="other.h5")
        with h5py.File(path, "a") as h5:
            h5["Linked"] = h5py.ExternalLink(other, f"/{INTENSITIES}")
        for read in (
            get_signal,
            compute_sum_signal,
            get_tic_per_scan,
            get_scan_timestamps,
            lambda p: get_peak_timeseries(p, [59.0], [59.0]),
        ):
            with pytest.raises(ExternalReferenceError):
                read(path)


class TestAxis:
    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_the_peaks_read_at_the_mz_they_were_written_at(self, tmp_path, layout):
        """Within 1 ppm, through a start delay: it is no part of the axis."""
        path = _write(tmp_path, layout, start_delay_ns=22_000.0)
        spectrum, _ = compute_sum_signal(path)
        for peak in DEFAULT_PEAKS:
            inside = _window(spectrum.mz.values, peak)
            counts, mz = spectrum.values[inside], spectrum.mz.values[inside]
            centroid = (counts * mz).sum() / counts.sum()
            assert centroid == pytest.approx(peak.mz, rel=1e-6)

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_the_bins_are_counted_from_the_spectra(self, tmp_path, layout):
        """Not from the extraction period, which holds the start delay too."""
        acquisition = _acquisition(_write(tmp_path, layout, start_delay_ns=22_000.0))
        assert acquisition.layout == layout
        assert acquisition.n_bins == DEFAULT_BINS
        assert acquisition.timebin_width_ps == 100.0

    def test_the_axis_starts_at_mz_10(self, tmp_path):
        """As the TOFWERK reader cuts it; the bins kept are the later ones."""
        spectrum, _ = compute_sum_signal(_write(tmp_path))
        mz = ((np.arange(DEFAULT_BINS) + 20_000.0) / 10_000.0) ** 2
        np.testing.assert_allclose(spectrum.mz.values, mz[mz >= 10.0], rtol=1e-12)


class TestUnits:
    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_the_tic_is_each_row_summed_over_the_cycle_length(self, tmp_path, layout):
        # A peak below m/z 10 is off the axis and still in the TIC.
        peaks = [*DEFAULT_PEAKS, Peak(8.0, 300.0, 4000.0)]
        path = _write(tmp_path, layout, cycles=3, cycle_ms=500.0, peaks=peaks)
        with h5py.File(path, "r") as h5:
            rows = h5[INTENSITIES][:].sum(axis=1, dtype=np.float64)
        times, tic = get_tic_per_scan(path)
        np.testing.assert_allclose(times, [0.0, 0.5, 1.0], atol=1e-6)
        np.testing.assert_allclose(tic, rows / 0.5, rtol=1e-12)
        assert tic[0] == pytest.approx((TOTAL + 300.0) / 0.5, rel=1e-5)

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_a_peak_reads_the_same_whatever_the_cycle_length(self, tmp_path, layout):
        """800 ions/s, collected for 1 s and for 2 s a cycle."""
        read = {}
        for seconds in (1, 2):
            path = _write(
                tmp_path,
                layout,
                name=f"{seconds}.h5",
                cycle_ms=1000.0 * seconds,
                peaks=[Peak(59.0491, 800.0 * seconds, 4000.0)],
            )
            total, cycles = compute_sum_signal(path)
            read[seconds] = (
                total / cycles,
                get_signal(path).signal.compute(),
                get_peak_timeseries(path, [59.0491], total.mz.values).values,
                get_tic_per_scan(path)[1],
            )
        for one, two in zip(read[1], read[2], strict=True):
            np.testing.assert_allclose(one, two, rtol=1e-5)
        for mean, signal, *_ in read.values():
            # 0.1 ns bins: the area is in ions/s times ns.
            assert _area(mean, ACETONE, 0.1) == pytest.approx(80.0, rel=1e-5)
            for cycle in signal.T:
                assert _area(cycle, ACETONE, 0.1) == pytest.approx(80.0, rel=1e-5)


class TestCycleLength:
    """One length for the file: the stated one, unless no cycle is spaced so."""

    def _length(self, tmp_path, seconds, stated=1000.0, layout=REDUCED, untimed=()):
        peaks = [Peak(21.0221, 2.0e4, 4000.0)]
        path = _write(tmp_path, layout, cycles=len(seconds), bins=30_000, peaks=peaks)
        _set_times(path, layout, seconds)
        with h5py.File(path, "a") as h5:
            for row in untimed:
                h5[TIMES][row] = 0.0
            if stated is None:
                del h5.attrs["Single Spec Duration (ms)"]
            else:
                h5.attrs["Single Spec Duration (ms)"] = np.array([stated])
        return _acquisition(path).cycle_s

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_the_spacing_counts_where_it_differs(self, tmp_path, layout):
        length = self._length(tmp_path, [0, 2, 4, 6], layout=layout)
        assert length == pytest.approx(2.0, abs=1e-6)

    def test_two_cycles_have_one_spacing(self, tmp_path):
        assert self._length(tmp_path, [0, 2]) == pytest.approx(2.0, abs=1e-6)

    @pytest.mark.parametrize(
        "spacing, length",
        [(1.049, 1.0), (1.051, 1.051), (0.951, 1.0), (0.949, 0.949)],
    )
    def test_within_5_percent_it_is_the_stated_length(self, tmp_path, spacing, length):
        read = self._length(tmp_path, spacing * np.arange(5))
        assert read == pytest.approx(length, abs=1e-6)

    @pytest.mark.parametrize(
        "seconds",
        [
            [0, 60, 61, 62, 63],
            [0, 1, 60, 61, 62],
            [0, 1, 2, 3, 60],
            [0, 1, 60, 120, 121],
            [0, 1, 2, 5, 8, 11],
        ],
        ids=["at the start", "inside", "at the end", "on both sides", "more than not"],
    )
    def test_a_pause_is_not_a_long_cycle(self, tmp_path, seconds):
        assert self._length(tmp_path, seconds) == 1.0

    @pytest.mark.parametrize("stated", [1000.0, None])
    @pytest.mark.parametrize(
        "seconds",
        [[0, 2, 4, 64, 66, 68], [0, 2, 4.3, 6, 8]],
        ids=["a pause", "a late timestamp"],
    )
    def test_cycles_of_another_length(self, tmp_path, seconds, stated):
        length = self._length(tmp_path, seconds, stated)
        assert length == pytest.approx(2.0, abs=1e-6)

    @pytest.mark.parametrize(
        "cycles, untimed", [(5, (1, 3)), (3, (1,)), (5, (1, 2, 3))]
    )
    def test_a_row_left_out_makes_no_cycle_longer(self, tmp_path, cycles, untimed):
        """The time between two cycles is that of the rows between them too."""
        seconds = np.arange(cycles)
        assert self._length(tmp_path, seconds, untimed=untimed) == 1.0
        length = self._length(tmp_path, 2 * seconds, untimed=untimed)
        assert length == pytest.approx(2.0, abs=1e-6)

    @pytest.mark.parametrize(
        "seconds",
        [[0, 1.04, 2.0, 3.03, 4.0], [0, 1, 2.4, 3, 4], [0, 1.4, 2, 3, 4]],
        ids=["a little", "a lot", "the second of the file"],
    )
    def test_a_late_timestamp_leaves_the_stated_length(self, tmp_path, seconds):
        """It makes one spacing long and the next as much too short."""
        assert self._length(tmp_path, seconds) == 1.0

    def test_late_timestamps_on_short_cycles(self, tmp_path):
        """Up to 30 ms late, which is a third of a 100 ms cycle."""
        late = np.random.default_rng(1).uniform(0, 0.03, 50)
        assert self._length(tmp_path, 0.1 * np.arange(50) + late, 100.0) == 0.1

    def test_a_coarse_clock_on_short_cycles(self, tmp_path):
        """A clock that ticks every 15.6 ms, as a PC's can, spaces 100 ms cycles
        by 94 or 109 ms: none is near 100 ms, and their mean is."""
        tick = 1 / 64
        seconds = np.floor(0.1 * np.arange(50) / tick) * tick
        assert np.abs(np.diff(seconds) / 0.1 - 1).min() > 0.06
        assert self._length(tmp_path, seconds, 100.0) == 0.1

    @pytest.mark.parametrize(
        "seconds, length",
        [
            ([0, 2, 4, 1, 3, 5], 2.0),
            ([0, 2, 4, 3, 5, 7], 2.0),
            ([0, 2, 2, 2], 2.0),
            ([4, 3, 1], 1.0),
        ],
        ids=["far", "by the stated length", "to the same time", "at every cycle"],
    )
    def test_a_clock_set_back_gives_no_length(self, tmp_path, seconds, length):
        assert self._length(tmp_path, seconds) == pytest.approx(length, abs=1e-6)

    @pytest.mark.parametrize("stated", [None, 0.0, np.nan])
    def test_without_a_stated_length_the_spacing_is_it(self, tmp_path, stated):
        length = self._length(tmp_path, [0, 2, 4], stated)
        assert length == pytest.approx(2.0, abs=1e-6)

    def test_one_cycle_goes_by_the_stated_length(self, tmp_path):
        assert self._length(tmp_path, [0], 2500.0) == 2.5

    @pytest.mark.parametrize("stated", [None, 0.0])
    def test_a_file_that_gives_neither_is_refused(self, tmp_path, stated):
        with pytest.raises(ValueError, match="how long its cycles are"):
            self._length(tmp_path, [0], stated)


class TestAClockSetBack:
    """The cycles were recorded in the order of their rows, whatever the clock
    says, and every function reads them in it."""

    @pytest.mark.parametrize(
        "seconds, untimed, expected, steps",
        [
            ([0, 2, 4, 1, 3], (), [0, 2, 4, 6, 8], 1),
            ([0, 1, 2, -3, -2, -1], (), [0, 1, 2, 3, 4, 5], 1),
            ([0, 1, -5, -4, -9, -7], (), [0, 1, 2, 3, 4, 6], 2),
            ([0, 1, 1, 2], (), [0, 1, 2, 3], 1),
            ([0, 1, 2, -3, -2], (2,), [0, 1, 3, 4], 1),
        ],
        ids=["2 s cycles", "before the start", "twice", "by one cycle", "a row out"],
    )
    def test_every_function_reads_the_same_cycles(
        self, tmp_path, caplog, seconds, untimed, expected, steps
    ):
        path = _write(tmp_path, cycles=len(seconds))
        _set_times(path, REDUCED, seconds)
        with h5py.File(path, "a") as h5:
            for row in range(len(seconds)):
                # Each cycle with a total of its own.
                h5[INTENSITIES][row] *= row + 1
            for row in untimed:
                h5[TIMES][row] = 0.0
        with caplog.at_level(logging.INFO, logger="mascope_ionicon.ionitof"):
            acquisition = _acquisition(path)
        assert [message for message in caplog.messages if "clock" in message] == [
            f"data.h5: the clock was set back {steps} time(s) during the "
            "acquisition; the cycles after that are timed by the clock as it ran "
            "before"
        ]

        times = get_scan_timestamps(path)
        np.testing.assert_allclose(times, expected, atol=1e-5)
        tic = TOTAL * (acquisition.rows + 1) / acquisition.cycle_s
        for asked in (None, times):
            read_at, read = get_tic_per_scan(path, asked)
            np.testing.assert_array_equal(read_at, times)
            np.testing.assert_allclose(read, tic, rtol=1e-5)
        total, cycles = compute_sum_signal(path)
        assert cycles == times.size
        assert float(total.sum()) == pytest.approx(tic.sum(), rel=1e-5)
        signal = get_signal(path)
        np.testing.assert_array_equal(signal.time, times)
        np.testing.assert_allclose(signal.signal.sum("mz"), tic, rtol=1e-5)
        series = get_peak_timeseries(path, [59.0491], total.mz.values)
        np.testing.assert_array_equal(series.time, times)
        # A range is the same cycles to each of them.
        first, last = times[1], times[-2]
        inside = times[1:-1]
        assert compute_sum_signal(path, first, last)[1] == inside.size
        np.testing.assert_array_equal(get_signal(path, first, last).time, inside)
        np.testing.assert_array_equal(get_scan_timestamps(path, first, last), inside)
        part = get_peak_timeseries(path, [59.0491], total.mz.values, first, last)
        np.testing.assert_array_equal(part.time, inside)


class TestTimes:
    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_times_are_the_labview_seconds(self, tmp_path, layout):
        path = _write(
            tmp_path, layout, start=START, first_cycle=250, utc_offset_s=-3600.0
        )
        acquisition = _acquisition(path)
        labview = (START - LABVIEW_EPOCH).total_seconds() + np.arange(4)
        np.testing.assert_allclose(acquisition.labview_s, labview, rtol=0, atol=1e-6)
        # As the TOFWERK reader returns them: seconds from the first cycle.
        timestamps = get_scan_timestamps(path)
        np.testing.assert_allclose(timestamps, [0, 1, 2, 3], atol=1e-6)
        assert acquisition.start == START
        assert acquisition.start.utcoffset() == timedelta(hours=-1)
        assert acquisition.utc_offset_s == -3600.0

    @pytest.mark.parametrize("offset", [None, [np.nan], []])
    def test_a_file_without_an_offset_starts_in_utc(self, tmp_path, offset):
        path = _write(tmp_path, start=START)
        with h5py.File(path, "a") as h5:
            del h5.attrs["UTC_Offset"]
            if offset is not None:
                h5.attrs["UTC_Offset"] = np.array(offset, dtype=np.float64)
        acquisition = _acquisition(path)
        assert acquisition.utc_offset_s is None
        assert acquisition.start == START
        assert acquisition.start.utcoffset() == timedelta(0)

    def test_a_time_range_keeps_the_cycles_inside_it(self, tmp_path):
        path = _write(tmp_path, cycles=5)
        times = get_scan_timestamps(path)
        np.testing.assert_array_equal(get_scan_timestamps(path, t_min=1.5), times[2:])
        np.testing.assert_array_equal(get_scan_timestamps(path, t_max=2.5), times[:3])
        np.testing.assert_array_equal(
            get_scan_timestamps(path, times[1], times[3]), times[1:4]
        )


class TestUnwrittenCycles:
    """A file holds 6 rows, and the acquisition ended after 4."""

    def _unwrite(self, path, layout, how):
        with h5py.File(path, "a") as h5:
            times = h5[TIMES][:]
            if how == "zero spectra":
                h5[INTENSITIES][4:] = 0.0
            elif how == "zero times":
                times[4:] = 0.0
            elif how == "nan times":
                times[4:, _labview_column(layout)] = np.nan
            elif how == "times too short":
                times = times[:4]
            elif how == "spectra too short":
                spectra = h5[INTENSITIES][:4]
                del h5[INTENSITIES]
                h5[INTENSITIES] = spectra
            del h5[TIMES]
            h5[TIMES] = times

    @pytest.mark.parametrize("layout", LAYOUTS)
    @pytest.mark.parametrize(
        "how",
        [
            "zero spectra",
            "zero times",
            "nan times",
            "times too short",
            "spectra too short",
        ],
    )
    def test_they_are_dropped_and_counted(self, tmp_path, caplog, layout, how):
        path = _write(tmp_path, layout, cycles=6)
        self._unwrite(path, layout, how)
        with caplog.at_level(logging.INFO, logger="mascope_ionicon.ionitof"):
            acquisition = _acquisition(path)
        assert acquisition.rows.tolist() == [0, 1, 2, 3]
        assert acquisition.dropped == 2
        assert caplog.messages == [
            "data.h5: 2 of 6 cycles were never written and are left out"
        ]
        # Every function reads the same four.
        total, cycles = compute_sum_signal(path)
        assert cycles == 4
        assert get_scan_timestamps(path).size == 4
        np.testing.assert_allclose(get_tic_per_scan(path)[1], [TOTAL] * 4, rtol=1e-5)
        assert get_signal(path).sizes["time"] == 4
        assert get_peak_timeseries(path, [59.0], total.mz.values).sizes["time"] == 4

    def test_a_whole_file_drops_none_and_says_nothing(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO, logger="mascope_ionicon.ionitof"):
            assert _acquisition(_write(tmp_path)).dropped == 0
        assert caplog.messages == []

    def test_a_row_without_a_time_is_dropped_between_others(self, tmp_path):
        """And the rows after it keep their own spectra and times."""
        peaks = [
            Peak(59.0491, 100.0, 4000.0, reagent=0),
            Peak(59.0491, 900.0, 4000.0, reagent=1),
        ]
        path = _write(tmp_path, peaks=peaks, reagent=[0, 0, 0, 1])
        with h5py.File(path, "a") as h5:
            h5[TIMES][1] = 0.0
        acquisition = _acquisition(path)
        assert acquisition.rows.tolist() == [0, 2, 3]
        assert acquisition.dropped == 1
        times, tic = get_tic_per_scan(path)
        np.testing.assert_allclose(times, [0, 2, 3], atol=1e-6)
        np.testing.assert_allclose(tic, [100, 100, 900], rtol=1e-5)
        signal = get_signal(path).signal.compute()
        np.testing.assert_allclose(signal.sum("mz"), [100, 100, 900], rtol=1e-5)

    def test_an_empty_spectrum_between_others_is_a_cycle(self, tmp_path):
        path = _write(tmp_path)
        with h5py.File(path, "a") as h5:
            h5[INTENSITIES][1] = 0.0
        _, tic = get_tic_per_scan(path)
        np.testing.assert_allclose(tic, [TOTAL, 0, TOTAL, TOTAL], rtol=1e-5)

    @pytest.mark.parametrize("dataset", [INTENSITIES, TIMES])
    def test_a_file_with_no_recorded_cycle_says_so(self, tmp_path, dataset):
        path = _write(tmp_path)
        with h5py.File(path, "a") as h5:
            h5[dataset][:] = 0.0
        with pytest.raises(NoScansRecordedError, match="no recorded cycle"):
            get_scan_timestamps(path)


class TestSignal:
    @pytest.fixture
    def path(self, tmp_path):
        """Five cycles of 0.5 s, the last two with a peak three times as high."""
        peaks = [
            Peak(59.0491, 100.0, 4000.0, reagent=0),
            Peak(59.0491, 300.0, 4000.0, reagent=1),
            Peak(137.1325, 50.0, 4000.0),
        ]
        return _write(
            tmp_path, cycles=5, cycle_ms=500.0, peaks=peaks, reagent=[0, 0, 0, 1, 1]
        )

    def test_the_whole_signal(self, path):
        signal = get_signal(path)
        assert signal.signal.dims == ("mz", "time")
        assert signal.signal.dtype == np.float32
        np.testing.assert_allclose(signal.time, [0, 0.5, 1, 1.5, 2], atol=1e-6)
        total, _ = compute_sum_signal(path)
        np.testing.assert_array_equal(signal.mz, total.mz)
        # One dask chunk a cycle, each read when it is computed.
        assert isinstance(signal.signal.data, da.Array)
        assert signal.signal.data.chunks == ((total.size,), (1,) * 5)
        np.testing.assert_allclose(signal.signal.sum("time"), total, rtol=1e-6)
        np.testing.assert_allclose(
            signal.signal.sum("mz"), [300, 300, 300, 700, 700], rtol=1e-5
        )

    def test_counts_stored_in_another_type_read_as_float32(self, path):
        with h5py.File(path, "a") as h5:
            counts = np.rint(h5[INTENSITIES][:]).astype(np.int32)
            del h5[INTENSITIES]
            h5[INTENSITIES] = counts
        signal = get_signal(path).signal
        assert signal.dtype == signal.compute().dtype == np.float32
        np.testing.assert_allclose(
            signal.sum("mz"), counts.sum(axis=1) / 0.5, rtol=1e-6
        )

    def test_a_time_range_goes_from_nearest_to_nearest_cycle(self, path):
        whole = get_signal(path).signal.compute()
        part = get_signal(path, t_min=0.7, t_max=1.6)
        np.testing.assert_array_equal(part.time, whole.time[1:4])
        np.testing.assert_array_equal(part.signal, whole[:, 1:4])

    def test_an_mz_range_goes_from_nearest_to_nearest_bin(self, path):
        whole = get_signal(path).signal.compute()
        mz = whole.mz.values
        low, high = mz[1000] + 0.3 * (mz[1001] - mz[1000]), mz[1400]
        part = get_signal(path, mz_min=low, mz_max=high)
        np.testing.assert_array_equal(part.mz, mz[1000:1401])
        np.testing.assert_array_equal(part.signal, whole[1000:1401])
        np.testing.assert_array_equal(get_signal(path, mz_max=high).mz, mz[:1401])
        np.testing.assert_array_equal(get_signal(path, mz_min=low).mz, mz[1000:])

    @pytest.mark.parametrize(
        "ranges, message",
        [
            ({"mz_min": 60.0, "mz_max": 50.0}, "Invalid m/z range"),
            ({"mz_min": 1000.0}, "out of the sample file"),
            ({"mz_max": 5.0}, "out of the sample file"),
            ({"t_min": 2.0, "t_max": 1.0}, "Invalid time range"),
        ],
    )
    def test_a_range_it_cannot_read_is_refused(self, path, ranges, message):
        with pytest.raises(ValueError, match=message):
            get_signal(path, **ranges)

    def test_the_sum_over_a_time_range(self, path):
        total, cycles = compute_sum_signal(path, t_min=0.9, t_max=1.6)
        assert cycles == 2
        assert total.name == "sum_signal"
        assert total.dims == ("mz",)
        assert float(total.sum()) == pytest.approx(300 + 700, rel=1e-5)
        with pytest.raises(ValueError, match="Invalid time range"):
            compute_sum_signal(path, t_min=2.0, t_max=1.0)

    def test_the_tic_at_given_times_is_the_nearest_cycles(self, path):
        """In the order asked for, and as often."""
        every = get_scan_timestamps(path)
        times, tic = get_tic_per_scan(path, [1.52, 0.48, 0.48, 9.0, -1.0])
        np.testing.assert_array_equal(times, every[[3, 1, 1, 4, 0]])
        np.testing.assert_allclose(tic, [700, 300, 300, 700, 300], rtol=1e-5)

    def test_a_peak_timeseries_is_the_signal_at_its_mz(self, path):
        total, _ = compute_sum_signal(path)
        signal = get_signal(path).signal.compute()
        at = np.abs(total.mz.values - 59.0491).argmin()
        mzs = [float(total.mz[at]), 137.1325]
        series = get_peak_timeseries(path, mzs, total.mz.values)
        assert series.name == "signal"
        assert series.dims == ("mz", "time")
        assert isinstance(series.data, da.Array)
        np.testing.assert_array_equal(series.mz, mzs)
        np.testing.assert_array_equal(series.time, signal.time)
        np.testing.assert_allclose(series[0], signal[at], rtol=1e-6)
        # Between two bins, the line between them.
        expected = [np.interp(137.1325, signal.mz, cycle) for cycle in signal.T.values]
        np.testing.assert_allclose(series[1], expected, rtol=1e-6)

    def test_an_mz_off_the_axis_has_no_signal(self, path):
        """Not the end bin's, where the spectrum does not fall to zero."""
        with h5py.File(path, "a") as h5:
            h5[INTENSITIES][:] = 1.0
        mz = compute_sum_signal(path)[0].mz.values
        series = get_peak_timeseries(path, [9.0, mz[0], mz[-1], 900.0], mz)
        np.testing.assert_array_equal(series, [[0] * 5, [2] * 5, [2] * 5, [0] * 5])

    def test_a_peak_timeseries_over_a_time_range(self, path):
        total, _ = compute_sum_signal(path)
        whole = get_peak_timeseries(path, [59.0491], total.mz.values)
        for t_min, t_max, cycles in (
            (0.7, 1.6, slice(2, 4)),
            (None, 0.6, slice(0, 2)),
            (1.4, None, slice(3, 5)),
        ):
            part = get_peak_timeseries(path, [59.0491], total.mz.values, t_min, t_max)
            np.testing.assert_array_equal(part.time, whole.time[cycles])
            np.testing.assert_array_equal(part, whole[:, cycles])

    def test_a_peak_timeseries_follows_a_calibrated_axis(self, path):
        """An m/z on the axis a calibration made reads the same bins."""
        total, _ = compute_sum_signal(path)
        before = get_peak_timeseries(path, [59.0491], total.mz.values)
        moved = 1 + 200e-6
        after = get_peak_timeseries(path, [59.0491 * moved], total.mz.values * moved)
        np.testing.assert_allclose(after.values, before.values, rtol=1e-6)
        with pytest.raises(ValueError, match="calibrated m/z axis has"):
            get_peak_timeseries(path, [59.0491], total.mz.values[1:])


class TestUnknownLayouts:
    """The error names what the file holds where the reader looked."""

    def test_other_columns_in_the_times(self, tmp_path):
        path = _write(tmp_path)
        with h5py.File(path, "a") as h5:
            del h5[TIMES]
            h5[TIMES] = np.ones((4, 5))
        with pytest.raises(UnknownLayoutError) as error:
            compute_sum_signal(path)
        assert "the root holds AddTraces, PROCESSED, SPECdata" in str(error.value)
        assert "AddTraces holds Misc, PTR-Instrument" in str(error.value)
        assert f"{INTENSITIES} is (4, {DEFAULT_BINS})" in str(error.value)
        assert f"{TIMES} is (4, 5)" in str(error.value)

    @pytest.mark.parametrize("dataset", [INTENSITIES, TIMES])
    def test_a_missing_dataset(self, tmp_path, dataset):
        path = _write(tmp_path)
        with h5py.File(path, "a") as h5:
            del h5[dataset]
        with pytest.raises(UnknownLayoutError, match=f"{dataset} is missing"):
            compute_sum_signal(path)

    def test_spectra_of_another_shape(self, tmp_path):
        path = _write(tmp_path)
        with h5py.File(path, "a") as h5:
            del h5[INTENSITIES]
            h5[INTENSITIES] = np.ones((4, 2, 50))
        with pytest.raises(UnknownLayoutError, match=r"Intensities is \(4, 2, 50\)"):
            compute_sum_signal(path)

    def test_no_calibration(self, tmp_path):
        path = _write(tmp_path, misc_calibration=False, processed=False)
        with pytest.raises(UnknownLayoutError, match="no mass calibration in") as error:
            compute_sum_signal(path)
        for place in ("CALdata/Spectrum", "CALdata/Mapping", "AddTraces/Misc"):
            assert place in str(error.value)
        assert "AddTraces holds PTR-Instrument" in str(error.value)

    @pytest.mark.parametrize("layout", LAYOUTS)
    def test_a_time_column_of_something_else(self, tmp_path, layout):
        """Seconds since the start, where the layout has LabVIEW seconds."""
        path = _write(tmp_path, layout)
        with h5py.File(path, "a") as h5:
            h5[TIMES][:] = np.arange(1.0, 5.0)[:, np.newaxis]
        with pytest.raises(UnknownLayoutError, match="LabVIEW seconds: it reads 1"):
            compute_sum_signal(path)


class TestTheFixture:
    """Five cycles of a real file, in the reduced layout."""

    def test_its_acquisition(self):
        acquisition = _acquisition(FIXTURE)
        assert acquisition.layout == REDUCED
        assert acquisition.n_bins == 580_001
        assert acquisition.timebin_width_ps == 100.0
        assert acquisition.dropped == 0
        assert acquisition.cycle_s == 1.0
        assert acquisition.utc_offset_s == 7200.0
        with h5py.File(FIXTURE, "r") as h5:
            labview = h5[TIMES][:, 1]
        np.testing.assert_array_equal(acquisition.labview_s, labview)
        assert acquisition.start == LABVIEW_EPOCH + timedelta(seconds=labview[0])

    def test_it_reads_in_ions_per_second(self):
        with h5py.File(FIXTURE, "r") as h5:
            rows = h5[INTENSITIES][:].sum(axis=1, dtype=np.float64)
        times, tic = get_tic_per_scan(FIXTURE)
        np.testing.assert_allclose(times, np.arange(5), atol=1e-6)
        np.testing.assert_allclose(tic, rows, rtol=1e-12)
        total, cycles = compute_sum_signal(FIXTURE)
        assert cycles == 5
        # All but the 0.1 % below m/z 10.
        assert 0.999 * rows.sum() < float(total.sum()) < rows.sum()


class TestMemory:
    """Spectra are read one at a time."""

    def _peak(self, read):
        tracemalloc.start()
        try:
            read()
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    def _read_everything(self, path):
        total, _ = compute_sum_signal(path)
        get_tic_per_scan(path)
        get_scan_timestamps(path)
        get_peak_timeseries(path, [21.0221, 59.0491], total.mz.values)
        return get_signal(path)

    def test_the_fixture_takes_less_than_200_mb(self):
        peak = self._peak(lambda: self._read_everything(FIXTURE).compute())
        assert peak < 200e6

    def test_a_long_file_takes_no_more_than_a_short_one(self, tmp_path):
        """100 cycles are 44 MB of spectra; one is 0.44 MB."""
        path = _write(tmp_path, cycles=100, peaks=[ACETONE])
        peak = self._peak(lambda: self._read_everything(path))
        assert peak < 10e6
