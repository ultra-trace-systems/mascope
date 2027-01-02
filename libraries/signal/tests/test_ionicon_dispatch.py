"""
An IoniTOF file, in a sample folder whose props say so, is read by Ionicon's
reader wherever ``mascope_signal.compute`` picks one by the sample type.

The file is a synthetic one: written here by the writer ``mascope_ionicon``'s
own tests use, with a few peaks at known places and of known sizes, so what the
dispatchers hand back is compared with what was written, not with the reader.

Its peak detection is tested with the backend's tests, as all of
``mascope_signal.peak`` is: ``tests/unit/libraries/signal/test_ionicon_peaks.py``.
"""

import asyncio
import shutil
from pathlib import Path

import numpy as np
import pytest
from signal_test_support import ionicon_test_support

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.compute as m_compute
import mascope_tofwerk.tofwerk as m_tofwerk


ionitof = ionicon_test_support()

FILENAME = "Ptr_2026.01.01-12h00m00s_synthetic"
RESOLUTION = 4000.0
CYCLE_S = 0.5
#: The cycles' reagent: what makes the third and the fourth differ from the
#: first two, in the peak written for reagent 1 alone.
REAGENT = (0, 0, 1, 1)
WATER = ionitof.Peak(37.0284, 5.0e4, RESOLUTION)
ACETONE = ionitof.Peak(59.0491, 800.0, RESOLUTION)
SWITCHED = ionitof.Peak(137.1325, 600.0, RESOLUTION, reagent=1)
PEAKS = (WATER, ACETONE, SWITCHED)
#: How far the calibrated axis is from the file's own, in the tests of one.
FACTOR = 1.0005


@pytest.fixture
def sample(temp_filestore):
    """A converted IoniTOF file's folder: ``data.h5`` and its ``.props``."""
    path = Path(m_name.parse_path_from_item_filename(FILENAME))
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    ionitof.write_ionitof_file(
        path / "data.h5",
        cycles=len(REAGENT),
        cycle_ms=CYCLE_S * 1000,
        peaks=PEAKS,
        reagent=REAGENT,
    )
    m_io.write_props(
        FILENAME,
        {
            "source_format": "ionicon_h5",
            "instrument_type": "tof",
            "sample_interval": 0.1,
            "mz_calibration": None,
        },
    )
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def calibrated(sample):
    """The sample once a calibration was applied to it: the cached full sum
    signal is on the calibrated axis, and the props record the calibration."""
    full = m_compute.get_sum_signal(FILENAME).compute()
    name = m_compute._get_sum_signal_hash_name(None, None, None, "ionicon_h5")
    full.assign_coords(mz=full.mz.values * FACTOR).to_zarr(
        m_name.filename_to_zarr_path(FILENAME, name), mode="w"
    )
    m_io.update_props(FILENAME, {"mz_calibration": {"par": {}}})
    return full.mz.values * FACTOR


def _at(signal, mz):
    """What a spectrum sums to within half a unit mass of ``mz``."""
    return float(signal.sel(mz=slice(mz - 0.4, mz + 0.4)).sum())


def _height(peak):
    """The highest bin of a peak in one cycle [ions/s]."""
    a, _b = ionitof.DEFAULT_CALIBRATION
    sigma = ionitof.peak_fwhm_bins(peak.mz, a, RESOLUTION) / ionitof.FWHM_PER_SIGMA
    return peak.area / (sigma * np.sqrt(2 * np.pi)) / CYCLE_S


def test_the_scan_times_are_the_cycles(sample):
    np.testing.assert_allclose(
        m_compute.get_scan_timestamps(FILENAME), [0.0, 0.5, 1.0, 1.5]
    )
    np.testing.assert_allclose(
        m_compute.get_scan_timestamps(FILENAME, t_min=0.4, t_max=1.1), [0.5, 1.0]
    )


def test_the_tic_is_each_cycles_ions_per_second(sample):
    always = (WATER.area + ACETONE.area) / CYCLE_S
    switched = always + SWITCHED.area / CYCLE_S

    times, tic = m_compute.get_tic_per_scan(FILENAME)
    np.testing.assert_allclose(times, [0.0, 0.5, 1.0, 1.5])
    np.testing.assert_allclose(tic, [always, always, switched, switched], rtol=1e-5)

    times, tic = m_compute.get_tic_per_scan(FILENAME, timestamps=[0.52, 0.98])
    np.testing.assert_allclose(times, [0.5, 1.0])
    np.testing.assert_allclose(tic, [always, switched], rtol=1e-5)


def test_the_sum_signal_is_the_sum_of_the_cycles(sample):
    signal = m_compute.get_sum_signal(FILENAME)

    assert _at(signal, WATER.mz) == pytest.approx(4 * WATER.area / CYCLE_S, rel=1e-5)
    assert _at(signal, SWITCHED.mz) == pytest.approx(
        2 * SWITCHED.area / CYCLE_S, rel=1e-5
    )
    near = signal.sel(mz=slice(WATER.mz - 0.4, WATER.mz + 0.4))
    assert float(near.mz[int(np.argmax(near.values))]) == pytest.approx(
        WATER.mz, rel=1e-5
    )


def test_a_time_range_sums_its_cycles_and_averages_over_them(sample):
    window = {"t_min": 0.5, "t_max": 1.0}

    signal = m_compute.get_sum_signal(FILENAME, **window)
    assert _at(signal, ACETONE.mz) == pytest.approx(
        2 * ACETONE.area / CYCLE_S, rel=1e-5
    )
    assert _at(signal, SWITCHED.mz) == pytest.approx(SWITCHED.area / CYCLE_S, rel=1e-5)

    average = m_compute.get_sum_signal(FILENAME, **window, average=True)
    assert _at(average, ACETONE.mz) == pytest.approx(ACETONE.area / CYCLE_S, rel=1e-5)


def test_a_time_range_is_summed_on_the_calibrated_axis(calibrated):
    signal = m_compute.get_sum_signal(FILENAME, t_min=0.5, t_max=1.0)

    np.testing.assert_allclose(signal.mz.values, calibrated, rtol=1e-12)


def test_the_signal_is_every_cycle_on_the_calibrated_axis(calibrated):
    signal = m_compute.load_signal(FILENAME)

    assert signal.signal.sizes == {"mz": calibrated.size, "time": len(REAGENT)}
    np.testing.assert_allclose(signal.mz.values, calibrated, rtol=1e-12)

    mz = SWITCHED.mz * FACTOR
    part = m_compute.load_signal(
        FILENAME, t_min=0.5, t_max=1.0, mz_min=mz - 0.4, mz_max=mz + 0.4
    )
    assert part.mz.values[0] >= mz - 0.41 and part.mz.values[-1] <= mz + 0.41
    np.testing.assert_allclose(part.time.values, [0.5, 1.0])
    np.testing.assert_allclose(
        part.signal.sum("mz").values, [0.0, SWITCHED.area / CYCLE_S], rtol=1e-5
    )


def _timeseries(mzs, **window):
    return asyncio.run(m_compute.get_peak_timeseries(FILENAME, mzs, **window)).compute()


def test_a_peaks_time_series_is_its_height_in_each_cycle(sample):
    series = _timeseries([WATER.mz, SWITCHED.mz])

    np.testing.assert_allclose(series.time.values, [0.0, 0.5, 1.0, 1.5])
    water, switched = _height(WATER), _height(SWITCHED)
    np.testing.assert_allclose(series.sel(mz=WATER.mz), [water] * 4, rtol=0.01)
    np.testing.assert_allclose(
        series.sel(mz=SWITCHED.mz), [0.0, 0.0, switched, switched], rtol=0.01
    )

    part = _timeseries([WATER.mz], t_min=0.4, t_max=1.1)
    np.testing.assert_allclose(part.time.values, [0.5, 1.0])


def test_a_peaks_time_series_is_read_on_the_calibrated_axis(calibrated):
    series = _timeseries([WATER.mz * FACTOR, WATER.mz])

    np.testing.assert_allclose(series[0], [_height(WATER)] * 4, rtol=0.01)
    # Where the peak was before the calibration, two of its widths away
    assert float(series[1].max()) < 0.01 * _height(WATER)


def test_a_ptr_file_is_positive(sample):
    assert m_compute.get_polarity_options(FILENAME) == "+"


def test_no_metadata_is_read_from_an_h5_file(sample):
    with pytest.raises(NotImplementedError, match="h5 files"):
        m_compute.get_metadata(FILENAME)


def test_the_factory_makes_its_computer(sample):
    assert isinstance(m_compute.compute_factory(FILENAME), m_compute.IoniconH5Computer)


def test_tofwerks_reader_is_never_asked(sample, monkeypatch):
    """Each of its functions has a namesake in Ionicon's, so a dispatcher that
    asked the wrong one would find the file, and fail only inside h5py."""
    readers = (
        "compute_sum_signal",
        "get_peak_timeseries",
        "get_polarity_options",
        "get_scan_timestamps",
        "get_signal",
        "get_tic_per_scan",
    )

    def asked(*args, **kwargs):
        raise AssertionError("TOFWERK's reader was asked for an IoniTOF file")

    for name in readers:
        monkeypatch.setattr(m_tofwerk, name, asked)

    m_compute.get_scan_timestamps(FILENAME)
    m_compute.get_sum_signal(FILENAME)
    m_compute.load_signal(FILENAME)
    m_compute.get_tic_per_scan(FILENAME)
    m_compute.get_polarity_options(FILENAME)
    _timeseries([WATER.mz])
