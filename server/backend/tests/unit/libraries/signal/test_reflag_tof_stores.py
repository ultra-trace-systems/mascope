"""
Tests: ``reflag_tof_weak_peaks`` on TOF stores as a server holds them.

A TofDaq file is written to the temporary filestore: a mode-0 axis from
5 Th, which the converter cuts at 10 Th, and around 200 Th a raised
baseline with a few ions on it, at a resolution where the fit tiles the
baseline with peaks. Its peaks are detected by the detector itself, and
calibrated by the TOF handler's own apply, so the store, the cached sum
signal and the props are what a detection and an apply leave.

What they hold the script to: the flag it writes is the flag the detection
set, on whichever axis the peaks were fitted, and it refuses a file whose
axis it cannot tell.
"""

import asyncio
import os
import shutil

import h5py
import numpy as np
import pytest

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.baseline as m_baseline
import mascope_signal.peak as m_peak
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TofCalibrationHandler,
)
from mascope_backend.db.scripts import reflag_tof_weak_peaks as script
from mascope_signal.fitting import gen_peak
from mascope_tofwerk.calibration import tof_to_mass


FILENAME = "TofTest_1001.01.01_12h00m00s_TestFile"

#: The converter's coefficients: mode 0, 5 Th at the first sample
PAR = [2000.0, -4472.0]
N_RAW = 26000

#: A peak 0.17 Th wide at 200 Th: past where the fit tiles a flat baseline
RESOLUTION = 1200.0

#: The stretch that holds a signal; the rest of the spectrum is empty
REGION = (195.5, 214.5)
LEVEL, NOISE = 50.0, 2.0
IONS = (
    (197.0, 3000.0),
    (200.1, 800.0),
    (203.05, 150.0),
    (206.2, 60.0),
    (209.0, 2000.0),
    (212.1, 40.0),
)

#: Samples the converter cuts from the start of the raw axis, under 10 Th
CUT = 1853

#: A fit counts samples from the cut, where the converter's coefficients
#: count them from the start: these give the cached axis it is cut to
FITTED = [PAR[0], PAR[1] - CUT]


def _off(ppm: float) -> list[float]:
    """A fit that puts every m/z ``ppm`` higher than the converter's."""
    return [FITTED[0] / np.sqrt(1 + ppm * 1e-6), FITTED[1]]


#: A fit far enough off the converter's that the unit masses cut the
#: spectrum elsewhere: 2000 ppm, 0.4 Th at 200 Th
SHIFTED = _off(2000)


def _shape():
    x = np.linspace(-6, 6, 241)
    return {"x": x, "y": np.exp(-0.5 * x**2)}


@pytest.fixture
def functions():
    """The file's instrument functions. A constant polynomial, which the
    detector's worker processes can be handed."""
    return _shape(), np.poly1d([RESOLUTION])


def _raw_axis():
    return np.asarray(tof_to_mass(np.arange(float(N_RAW)), 0, PAR)).astype(np.float32)


def _spectrum(axis):
    """The baseline and the ions in the region alone: ``gen_peak`` carries
    the shape's last value past its ends, which over the whole axis would be
    a faint baseline of its own."""
    rng = np.random.default_rng(3787)
    signal = np.zeros(axis.size)
    inside = (axis >= REGION[0]) & (axis <= REGION[1])
    signal[inside] = LEVEL + rng.normal(0.0, NOISE, np.count_nonzero(inside))
    for mz, height in IONS:
        signal[inside] += gen_peak(axis[inside], mz, height, RESOLUTION, _shape())
    return signal


def _write_tofdaq(path: str) -> None:
    """Four bufs of a quarter of the spectrum each, in a file whose
    conversion to ions/s is one."""
    axis = _raw_axis()
    buf = (_spectrum(axis.astype(np.float64)) / 4).astype(np.float32)
    with h5py.File(os.path.join(path, "data.h5"), "w") as h5_file:
        h5_file.attrs["NbrWaveforms"] = np.array([50000], dtype=np.int32)
        h5_file.attrs["IonMode"] = b"negative"
        spectra = h5_file.create_group("FullSpectra")
        spectra.create_dataset(
            "TofData", data=np.broadcast_to(buf, (2, 2, 1, N_RAW)).copy()
        )
        spectra.create_dataset("MassAxis", data=axis)
        spectra.attrs["Single Ion Signal"] = np.array([1.0])
        spectra.attrs["SampleInterval"] = np.array([1e-9])
        spectra.attrs["MassCalibMode"] = np.array([0])
        spectra.attrs["MassCalibration nbrParameters"] = np.array([2])
        for i, value in enumerate(PAR):
            spectra.attrs[f"MassCalibration p{i + 1}"] = np.array([value])
        timing = h5_file.create_group("TimingData")
        timing.create_dataset("BufTimes", data=np.arange(4.0).reshape(2, 2))
        timing.attrs["TofPeriod"] = np.array([20000.0])


@pytest.fixture
def tof_file(temp_filestore):
    """A TOF file as the converter leaves it: its ``data.h5`` and the
    converter's record, no peaks yet."""
    path = m_name.parse_path_from_item_filename(FILENAME)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    _write_tofdaq(path)
    m_io.write_props(
        FILENAME,
        {
            "instrument_type": "tof",
            "mz_calibration": {"mode": 0, "par": PAR, "status": "unfitted"},
        },
    )
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _detect(functions) -> np.ndarray:
    """Detect the file's peaks; the flag the detection set."""
    m_peak.compute_peaks(FILENAME, functions)
    return _flag()


def _flag() -> np.ndarray:
    return np.asarray(m_io.load_array(FILENAME, var="peak_timeseries").is_weak.values)


def _calibrate(par=SHIFTED) -> None:
    """Apply a fit with the TOF handler's own apply, under its locks."""
    handler = TofCalibrationHandler.__new__(TofCalibrationHandler)
    handler.filename = FILENAME
    handler._guarded_apply({"mode": 0, "par": list(par), "status": "ok"})


def _age() -> None:
    """Flag the store as a detection before the rule did: by the stored
    signal-to-noise alone."""
    store = m_io.load_array(FILENAME, var="peak_timeseries")
    m_io.write_peak_variable(
        FILENAME,
        "is_weak",
        store.signal_to_noise.values < m_peak.SIGNAL_TO_NOISE_THRESHOLD,
    )


def _reflag(functions):
    found = script.read(FILENAME, functions)
    if isinstance(found, script.Reflag) and found.changed:
        script.write(FILENAME, found)
    return found


def _flag_on_the_cached_axis(functions) -> np.ndarray:
    """The flag the rule gives on the cached axis, with the peaks where the
    store has them: what a script that took the axis as given would set."""
    shape, resolution = functions
    store = m_io.load_array(FILENAME, var="peak_timeseries")
    spectrum = script.cached_spectrum(FILENAME)
    mz, heights = store.mz.values, store.sum_peak_heights.values
    signal_to_noise = m_peak.tof_signal_to_noise(
        spectrum.mz, spectrum.signal, mz, heights, resolution
    )
    return m_peak.tof_weak_peaks(
        spectrum.mz, spectrum.signal, mz, heights, signal_to_noise, resolution, shape
    )


# --- the flag is the detection's ------------------------------------------------


def test_the_file_tiles_its_baseline_and_the_rule_flags_the_tiles(tof_file, functions):
    """The premise: a detection lists more peaks than there are ions, and
    the rule flags most of them, which the signal-to-noise alone did not."""
    detected = _detect(functions)
    store = m_io.load_array(FILENAME, var="peak_timeseries")
    old = store.signal_to_noise.values < m_peak.SIGNAL_TO_NOISE_THRESHOLD

    assert detected.size > 3 * len(IONS)
    assert np.count_nonzero(detected & ~old) > len(IONS)
    for mz, _ in IONS:
        nearest = np.argmin(np.abs(store.mz.values - mz))
        assert not detected[nearest]


def test_a_file_calibrated_since_its_detection_gets_the_detections_flag(
    tof_file, functions
):
    """Read on the axis the instrument recorded, where the peaks were
    fitted; read on the calibrated one, the flag would be another."""
    detected = _detect(functions)
    _calibrate()
    _age()

    found = _reflag(functions)

    assert found.axis == script.RECORDED
    assert found.turned_weak > 0
    np.testing.assert_array_equal(_flag(), detected)
    assert not np.array_equal(_flag_on_the_cached_axis(functions), detected)


@pytest.mark.parametrize("ppm", [5, 2000])
def test_a_file_detected_on_its_calibrated_axis_is_read_on_it(tof_file, functions, ppm):
    """Detected again after the apply, its peaks were fitted on the cached
    axis, and no apply came since. After an apply as small as 5 ppm both
    axes hold the stored heights, and the recorded one would win the tie:
    the cached axis is taken because no apply came since, not by the fit."""
    _detect(functions)
    _calibrate(_off(ppm))
    detected = _detect(functions)
    _age()

    found = _reflag(functions)

    assert found.axis == script.CACHED
    np.testing.assert_array_equal(_flag(), detected)


def test_a_file_never_calibrated_is_read_on_its_cached_axis(tof_file, functions):
    detected = _detect(functions)
    _age()

    found = _reflag(functions)

    assert found.axis == script.CACHED
    np.testing.assert_array_equal(_flag(), detected)


def test_applied_since_tells_an_apply_from_a_detection(tof_file, functions):
    """An apply writes the m/z its record gives each peak's TOF index; a
    detection writes where its fit put them."""

    def applied():
        props = m_io.read_props(FILENAME)
        store = m_io.load_array(FILENAME, var="peak_timeseries")
        inputs = script.snapshot(store, props)
        return script._applied_since(inputs, props["mz_calibration"])

    _detect(functions)
    assert not applied()
    _calibrate()
    assert applied()
    _detect(functions)
    assert not applied()


def test_a_store_flagged_by_the_rule_is_left_as_it_is(tof_file, functions):
    _detect(functions)
    _calibrate()

    found = script.read(FILENAME, functions)

    assert not found.changed
    assert not found.stale_signal_to_noise


def test_a_store_whose_signal_to_noise_is_older_is_flagged_on_todays(
    tof_file, functions
):
    """The flag reads today's signal-to-noise; the stored column is left.
    Today's has no ratio for a peak among tiles, which leave no baseline to
    read it on; this older one read every peak as under the cutoff."""
    detected = _detect(functions)
    older = np.ones(detected.size)
    m_io.write_peak_variable(FILENAME, "signal_to_noise", older)
    _age()

    found = _reflag(functions)

    assert found.stale_signal_to_noise
    np.testing.assert_array_equal(_flag(), detected)
    stored = m_io.load_array(FILENAME, var="peak_timeseries").signal_to_noise.values
    np.testing.assert_array_equal(stored, older)


# --- which axis ----------------------------------------------------------------------


def test_a_height_off_by_more_than_its_noise_is_off(tof_file, functions):
    """Off by one spread of its baseline: the bound the 1 % share was set
    with (0.1 to 0.4 % of the peaks off on the right axis, 2.2 to 22.9 % on
    the wrong one, #3787)."""
    shape, resolution = functions
    _detect(functions)
    store = m_io.load_array(FILENAME, var="peak_timeseries")
    spectrum = script.cached_spectrum(FILENAME)
    mz = np.asarray(store.mz.values)
    least = m_baseline.fitted_heights(
        spectrum.mz, spectrum.signal, mz, resolution(mz), shape, m_peak.DMZ
    )
    _, spreads = m_baseline.baseline_around(
        spectrum.mz, spectrum.signal, mz, m_peak.baseline_half_windows(mz, resolution)
    )
    judged = np.flatnonzero(spreads > 0)
    assert judged.size >= 10
    moved = judged[:5]

    def fit(factor):
        heights = least.copy()
        heights[moved] += factor * spreads[moved]
        return script.axis_fit(
            spectrum.mz, spectrum.signal, mz, heights, resolution, shape
        )

    assert fit(1.5).mismatched == 5
    assert fit(0.5).mismatched == 0


# --- what it refuses ----------------------------------------------------------------


def test_a_file_detected_with_other_instrument_functions_is_fitted_on_neither(
    tof_file, functions
):
    """Its heights are no fit's at the width it is read at, on either axis:
    an instrument whose functions changed since its file was detected."""
    shape, _ = functions
    _detect(functions)
    _calibrate()

    found = script.read(FILENAME, (shape, np.poly1d([RESOLUTION / 2])))

    assert isinstance(found, script.Refused)
    assert found.reason == "fitted on neither axis"


def test_a_file_never_calibrated_with_other_functions_is_not_fitted_on_its_cached_axis(
    tof_file, functions
):
    """No apply came since its detection, so the recorded axis is not a
    candidate, and the miss is not put down to it."""
    shape, _ = functions
    _detect(functions)

    found = script.read(FILENAME, (shape, np.poly1d([RESOLUTION / 2])))

    assert isinstance(found, script.Refused)
    assert found.reason == "not fitted on its cached axis"


def test_a_file_calibrated_since_with_its_recorded_axis_unknown_is_refused(
    tof_file, functions, monkeypatch
):
    _detect(functions)
    _calibrate()
    monkeypatch.setattr(script, "recorded_axis", lambda *args: None)

    found = script.read(FILENAME, functions)

    assert isinstance(found, script.Refused)
    assert found.reason == "recorded axis unknown"


def test_a_record_carrying_another_cut_leaves_the_recorded_axis_unknown(
    tof_file, functions
):
    """The record read with the store is the one the recorded axis is
    checked against."""
    _detect(functions)
    _calibrate()
    record = m_io.read_props(FILENAME)["mz_calibration"]
    m_io.update_props(
        FILENAME,
        {
            "mz_calibration": {
                **record,
                "acquisition_axis": {"raw_index_offset": CUT + 1},
            }
        },
    )

    found = script.read(FILENAME, functions)

    assert isinstance(found, script.Refused)
    assert found.reason == "recorded axis unknown"


def test_a_file_with_no_cached_sum_signal_is_refused(tof_file, functions):
    """One summed again is on the axis the instrument recorded, where no
    apply put the peaks."""
    _detect(functions)
    _calibrate()
    for name in os.listdir(tof_file):
        if name.startswith("sum_signal") and name.endswith(".zarr"):
            shutil.rmtree(os.path.join(tof_file, name))

    found = script.read(FILENAME, functions)

    assert isinstance(found, script.Refused)
    assert found.reason == "no cached sum signal"


def test_a_cached_signal_not_on_its_records_axis_is_refused(tof_file, functions):
    """A record changed with no apply: the cached signal and the store did
    not move with it."""
    _detect(functions)
    _calibrate()
    record = m_io.read_props(FILENAME)["mz_calibration"]
    m_io.update_props(FILENAME, {"mz_calibration": {**record, "par": _off(1000)}})

    found = script.read(FILENAME, functions)

    assert isinstance(found, script.Refused)
    assert found.reason == "cached axis not its record's"


def test_a_cache_off_the_recorded_axis_with_no_fit_is_refused(tof_file, functions):
    """No fit moved the axis, yet the cached signal is elsewhere."""
    _detect(functions)
    size = script.cached_spectrum(FILENAME).mz.size
    moved = np.asarray(tof_to_mass(np.arange(float(size)), 0, SHIFTED))
    m_io.update_zarr_array_coord(FILENAME, "sum_signal", "mz", moved)

    found = script.read(FILENAME, functions)

    assert isinstance(found, script.Refused)
    assert found.reason == "cached axis not the recorded one"


def test_the_recorded_axis_is_where_the_converters_cut_ends(tof_file):
    axis = _raw_axis()
    cut = np.count_nonzero(axis < 10.0)
    assert cut == CUT

    found = script.recorded_axis(FILENAME, N_RAW - cut, None)

    np.testing.assert_array_equal(found, axis[cut:])
    assert found[0] >= 10.0
    assert script.recorded_axis(FILENAME, N_RAW - cut + 1, None) is None
    assert script.recorded_axis(FILENAME, N_RAW - cut - 1, None) is None
    carried = {"acquisition_axis": {"raw_index_offset": cut + 1}}
    assert script.recorded_axis(FILENAME, N_RAW - cut, carried) is None


# --- the write and the record ---------------------------------------------------------


def test_a_store_that_changed_since_it_was_read_is_not_written(tof_file, functions):
    _detect(functions)
    _calibrate()
    _age()
    found = script.read(FILENAME, functions)
    aged = _flag()

    _calibrate(_off(500))

    with pytest.raises(script.Moved):
        script.write(FILENAME, found)
    np.testing.assert_array_equal(_flag(), aged)
    assert script.RECORD_FIELD not in m_io.read_props(FILENAME)


def test_a_changed_file_is_recorded_by_its_write(tof_file, functions):
    _detect(functions)
    _calibrate()
    _age()

    found = _reflag(functions)

    record = m_io.read_props(FILENAME)[script.RECORD_FIELD]
    assert record["result"] == script.CHANGED
    assert record["axis"] == script.RECORDED
    assert record["turned_weak"] == found.turned_weak
    assert script.is_current(m_io.read_props(FILENAME))


def test_a_refused_file_is_recorded_and_read_again_only_on_retry(tof_file, functions):
    _detect(functions)
    refused = script.Refused("no cached sum signal", "none cached")

    script._record(FILENAME, script.REFUSED, refused)

    props = m_io.read_props(FILENAME)
    assert props[script.RECORD_FIELD]["reason"] == "no cached sum signal"
    assert script.is_current(props)
    assert not script.is_current(props, retry=True)


def test_a_dry_run_writes_nothing(tof_file, functions):
    _detect(functions)
    _calibrate()
    _age()
    aged = _flag()
    props = m_io.read_props(FILENAME)

    async def functions_of(filename):
        return functions

    async def samples_of(sample_file_id):
        return ["s1"], ["b1"]

    outcome = asyncio.run(
        script.reflag(
            [{"filename": FILENAME, "sample_file_id": "sf-0", "instrument": "TOF A"}],
            script.reader(functions_of, script.read),
            None,
            None,
            samples_of,
            None,
            None,
        )
    )

    assert outcome.counts["changed"] == 1
    assert outcome.counts["on_recorded"] == 1
    assert outcome.batches == {"b1"}
    np.testing.assert_array_equal(_flag(), aged)
    assert m_io.read_props(FILENAME) == props


def test_a_file_stored_as_zarr_alone_is_left_out(tof_file):
    assert script.left_out(FILENAME) is None
    os.remove(os.path.join(tof_file, "data.h5"))

    assert script.left_out(FILENAME) == script.TOF_ZARR
