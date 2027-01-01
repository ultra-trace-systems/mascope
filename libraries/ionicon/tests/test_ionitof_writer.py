"""
The synthetic IoniTOF writer writes the two layouts of
``docs/dev/ptr_tof_support.md`` (section 2.6), read back here with plain h5py.

What a reader takes from either layout is pinned: the spectra's shape, type and
chunks, the cycle times, the root attributes, the calibration per cycle, and
peaks that sit where the file's own calibration says, ``bin = a * sqrt(m) + b``.
"""

import math
from datetime import UTC, datetime
from pathlib import Path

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
    peak_centre,
    peak_fwhm_bins,
    read_strings,
    write_ionitof_file,
)


START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
LABVIEW_EPOCH = datetime(1904, 1, 1, tzinfo=UTC)

# Two calibration periods, far enough apart that every peak moves by bins.
# Neither pair is a float32: stored as file B stores it, each is rounded by
# about 0.0005 in a and 0.001 in b, which moves the peaks by 0.001 to 0.005
# bins, ten times and more the centroid's tolerance.
CALIBRATION_STEP = [(10_000.00048, -20_000.00097)] * 2 + [
    (10_004.50048, -20_013.25097)
] * 2


def _write(tmp_path, layout, **kwargs):
    return write_ionitof_file(tmp_path / f"{layout}.h5", layout, **kwargs)


def _calibration(h5, layout):
    """``(a, b)`` per cycle, from where each layout keeps it."""
    if layout == ACQUISITION:
        return h5["CALdata/Spectrum"][:]
    return h5["PROCESSED/MassCalibration/ParametersData"][:]


def _traces(h5, group):
    """``{name: (unit, values)}`` of an ``AddTraces`` group, names and units
    decoded but not stripped."""
    info = h5[f"AddTraces/{group}/Info"]
    data = h5[f"AddTraces/{group}/Data"][:]
    names = read_strings(info[0])
    units = read_strings(info[1])
    return {
        name: (unit, data[:, i]) for i, (name, unit) in enumerate(zip(names, units))
    }


def _window(spectrum, centre, fwhm):
    """The bins within ten standard deviations of a peak's centre."""
    half = math.ceil(10 * fwhm / 2.3548)
    low = math.floor(centre) - half
    bins = np.arange(low, math.ceil(centre) + half + 1)
    return bins, spectrum[bins].astype(np.float64)


def test_the_package_is_installed():
    import mascope_ionicon

    assert Path(mascope_ionicon.__file__).parts[-4:-1] == (
        "ionicon",
        "src",
        "mascope_ionicon",
    )


def test_the_acquisition_layout_has_the_groups_of_file_a(tmp_path):
    with h5py.File(_write(tmp_path, ACQUISITION), "r") as h5:
        assert set(h5) == {
            "SPECdata",
            "CALdata",
            "AddTraces",
            "PTR-PrimaryIons",
            "PTR-Transmission",
        }
        assert set(h5["SPECdata"]) == {"Intensities", "Times"}
        assert set(h5["CALdata"]) == {"Spectrum", "Mapping"}
        assert set(h5["AddTraces"]) == {"PTR-Reaction", "PTR-Instrument"}


def test_the_reduced_layout_has_the_groups_of_file_b(tmp_path):
    """No ``CALdata``, no ``PTR-Reaction``, no primary-ion or transmission
    tables: the calibration is in ``AddTraces/Misc`` and under ``PROCESSED``."""
    with h5py.File(_write(tmp_path, REDUCED), "r") as h5:
        assert set(h5) == {"SPECdata", "AddTraces", "PROCESSED"}
        assert set(h5["SPECdata"]) == {"Intensities", "Times"}
        assert set(h5["AddTraces"]) == {"PTR-Instrument", "Misc"}
        assert set(h5["PROCESSED"]) == {"MassCalibration"}
        assert set(h5["PROCESSED/MassCalibration"]) == {
            "ParametersData",
            "ParametersInfo",
            "SettingsData",
            "SettingsInfo",
        }


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_spectra_are_float32_rows_in_one_gzip_chunk_each(tmp_path, layout):
    with h5py.File(_write(tmp_path, layout, cycles=3, bins=100_000), "r") as h5:
        intensities = h5["SPECdata/Intensities"]
        assert intensities.shape == (3, 100_000)
        assert intensities.dtype == np.float32
        assert intensities.chunks == (1, 100_000)
        assert intensities.compression == "gzip"
        spectra = intensities[:]
    # Sparse and non-negative, as IoniTOF's are: zero but at the peaks.
    assert (spectra >= 0).all()
    assert 0 < np.count_nonzero(spectra) < 0.01 * spectra.size


def test_acquisition_times_are_relative_and_absolute_cycles_and_seconds(tmp_path):
    path = _write(
        tmp_path, ACQUISITION, cycles=3, start=START, first_cycle=250, cycle_ms=500.0
    )
    with h5py.File(path, "r") as h5:
        times = h5["SPECdata/Times"]
        assert times.shape == (3, 4)
        assert times.dtype == np.float64
        times = times[:]
    np.testing.assert_array_equal(times[:, 0], [0, 1, 2])
    np.testing.assert_array_equal(times[:, 1], [250, 251, 252])
    labview = (START - LABVIEW_EPOCH).total_seconds()
    np.testing.assert_allclose(
        times[:, 2], labview + np.array([0, 0.5, 1.0]), rtol=0, atol=1e-6
    )
    np.testing.assert_allclose(times[:, 3], [0, 0.5, 1.0], rtol=0, atol=1e-9)


def test_reduced_times_are_cycle_labview_seconds_and_seconds_since_ic_start(tmp_path):
    """File B's three columns: its third is its second less ``IC_StartTime``."""
    path = _write(tmp_path, REDUCED, cycles=3, start=START, first_cycle=250)
    with h5py.File(path, "r") as h5:
        times = h5["SPECdata/Times"]
        assert times.shape == (3, 3)
        assert times.dtype == np.float64
        times = times[:]
        ic_start = h5.attrs["IC_StartTime"][0]
    np.testing.assert_array_equal(times[:, 0], [250, 251, 252])
    labview = (START - LABVIEW_EPOCH).total_seconds()
    np.testing.assert_allclose(
        times[:, 1], labview + np.array([0, 1, 2]), rtol=0, atol=1e-6
    )
    assert ic_start < times[0, 1]
    np.testing.assert_allclose(times[:, 2], times[:, 1] - ic_start, rtol=0, atol=1e-6)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_root_attributes_are_one_element_arrays(tmp_path, layout):
    path = _write(
        tmp_path,
        layout,
        bins=100_000,
        timebin_width_ps=125.0,
        cycle_ms=2000.0,
        utc_offset_s=-3600.0,
        start=START,
    )
    with h5py.File(path, "r") as h5:
        attrs = dict(h5.attrs)
        first_cycle_time = h5["SPECdata/Times"][0, 2 if layout == ACQUISITION else 1]
    for value in attrs.values():
        assert value.shape == (1,)
    assert attrs["InstrumentType"].dtype == np.dtype("S256")
    assert read_strings(attrs["InstrumentType"]) == ["IoniTof"]
    assert attrs["Timebin width (ps)"][0] == 125.0
    # The axis fills the extraction period unless told otherwise.
    assert attrs["Pulsing Period (ns)"][0] == pytest.approx(100_000 * 125.0 / 1000)
    assert attrs["Single Spec Duration (ms)"][0] == 2000.0
    assert attrs["UTC_Offset"][0] == -3600.0
    if layout == ACQUISITION:
        assert "IC_StartTime" not in attrs
        assert attrs["FileCreatedTime_UTC"][0] == first_cycle_time
    else:
        # File B has no FileCreatedTime_UTC.
        assert "FileCreatedTime_UTC" not in attrs
        assert attrs["IC_StartTime"][0] < first_cycle_time


def test_a_pulsing_period_can_be_set(tmp_path):
    path = _write(tmp_path, ACQUISITION, pulsing_period_ns=20_000.0)
    with h5py.File(path, "r") as h5:
        assert h5.attrs["Pulsing Period (ns)"][0] == 20_000.0


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_start_delay_comes_before_the_axis(tmp_path, layout):
    """File B's extraction period is its start delay and its axis."""
    path = _write(tmp_path, layout, bins=100_000, start_delay_ns=22_000.0)
    with h5py.File(path, "r") as h5:
        assert h5.attrs["Start Delay (ns)"].tolist() == [22_000.0]
        assert h5.attrs["Pulsing Period (ns)"].tolist() == [32_000.0]
        assert h5["SPECdata/Intensities"].shape == (4, 100_000)
    with h5py.File(_write(tmp_path, layout), "r") as h5:
        assert "Start Delay (ns)" not in h5.attrs


def test_caldata_spectrum_can_be_empty(tmp_path):
    path = _write(tmp_path, ACQUISITION, cal_spectrum=False)
    with h5py.File(path, "r") as h5:
        assert h5["CALdata/Spectrum"].shape == (0, 2)
        assert h5["CALdata/Mapping"].shape == (3, 2)


def test_the_acquisition_layout_calibrates_each_cycle_in_caldata(tmp_path):
    path = _write(
        tmp_path,
        ACQUISITION,
        cycles=4,
        calibration=CALIBRATION_STEP,
        calibrants=(21.0221, 59.0491, 137.1325),
    )
    with h5py.File(path, "r") as h5:
        spectrum = h5["CALdata/Spectrum"]
        assert spectrum.shape == (4, 2)
        assert spectrum.dtype == np.float64
        np.testing.assert_array_equal(spectrum[:], CALIBRATION_STEP)
        mapping = h5["CALdata/Mapping"]
        assert mapping.shape == (3, 2)
        mapping = mapping[:]
    # The points' bins are the first cycle's, as file A's are.
    a, b = CALIBRATION_STEP[0]
    np.testing.assert_array_equal(mapping[:, 0], [21.0221, 59.0491, 137.1325])
    np.testing.assert_allclose(
        mapping[:, 1], a * np.sqrt(mapping[:, 0]) + b, rtol=1e-12
    )


def test_the_reduced_layout_calibrates_each_cycle_under_processed(tmp_path):
    path = _write(
        tmp_path,
        REDUCED,
        cycles=4,
        calibration=CALIBRATION_STEP,
        calibrants=(21.0221, 59.0491, 137.1325),
    )
    with h5py.File(path, "r") as h5:
        mass_cal = h5["PROCESSED/MassCalibration"]
        parameters = mass_cal["ParametersData"]
        assert parameters.shape == (4, 2)
        assert parameters.dtype == np.float32
        np.testing.assert_array_equal(
            parameters[:], np.asarray(CALIBRATION_STEP, dtype=np.float32)
        )
        assert read_strings(mass_cal["ParametersInfo"]) == ["a", "b"]
        settings = mass_cal["SettingsData"]
        assert settings.shape == (3, 2)
        assert settings.dtype == np.float32
        assert read_strings(mass_cal["SettingsInfo"]) == ["Mass", "Timebin"]
        a, b = parameters[0].astype(np.float64)
        np.testing.assert_allclose(
            settings[:, 1],
            a * np.sqrt(settings[:, 0].astype(np.float64)) + b,
            rtol=1e-6,
        )


def test_the_reduced_layout_calibrates_each_cycle_in_misc_too(tmp_path):
    """Under file B's names, in float32, and apart from the recalibration a
    tool left under ``PROCESSED``."""
    recalibrated = (10_001.0, -20_005.5)
    path = _write(
        tmp_path,
        REDUCED,
        calibration=CALIBRATION_STEP,
        processed_calibration=recalibrated,
    )
    with h5py.File(path, "r") as h5:
        misc = _traces(h5, "Misc")
        processed = h5["PROCESSED/MassCalibration/ParametersData"][:]
    own = np.column_stack(
        [misc[f"Misc.DataCollection.ACQ_SRV_MassCal_{x}_Act"][1] for x in "ab"]
    )
    np.testing.assert_array_equal(own, np.asarray(CALIBRATION_STEP, dtype=np.float32))
    np.testing.assert_array_equal(processed, [recalibrated] * 4)


def test_the_reduced_layouts_calibrations_can_be_left_out(tmp_path):
    with h5py.File(_write(tmp_path, REDUCED, processed=False), "r") as h5:
        assert "PROCESSED" not in h5
        assert "Misc" in h5["AddTraces"]
    with h5py.File(_write(tmp_path, REDUCED, misc_calibration=False), "r") as h5:
        assert "PROCESSED" in h5
        assert "Misc" not in h5["AddTraces"]


def test_the_acquisition_traces_are_set_and_act_pairs(tmp_path):
    reagent = [0, 0, 3]
    with h5py.File(_write(tmp_path, ACQUISITION, cycles=3, reagent=reagent), "r") as h5:
        for group in ("PTR-Reaction", "PTR-Instrument"):
            info = h5[f"AddTraces/{group}/Info"]
            data = h5[f"AddTraces/{group}/Data"]
            assert info.dtype == np.dtype("S256")
            assert info.shape[0] == 2
            assert data.dtype == np.float32
            assert data.shape == (3, info.shape[1])
            names = read_strings(info[0])
            assert names[0::2] == [name.replace("_Act", "_Set") for name in names[1::2]]
            assert all(name.endswith("_Act") for name in names[1::2])
        reaction = _traces(h5, "PTR-Reaction")
        instrument = _traces(h5, "PTR-Instrument")
        raw_units = h5["AddTraces/PTR-Reaction/Info"][1]
    assert {
        "Udrift_Act",
        "p-Drift_Act",
        "T-Drift_Act",
        "E/N_Act",
        "PrimIon_Act",
        "TransSet_Act",
    } <= set(reaction)
    assert reaction["p-Drift_Act"][0] == "mbar"
    assert reaction["E/N_Act"][0] == "Td"
    # latin-1, one byte for the degree sign.
    assert reaction["T-Drift_Act"][0] == "°C"
    assert b"\xb0C" in list(raw_units)
    np.testing.assert_array_equal(reaction["PrimIon_Act"][1], reagent)
    np.testing.assert_array_equal(reaction["PrimIon_Set"][1], reagent)
    # A unit padded with spaces, as IoniTOF sometimes writes one.
    assert "sccm   " in {unit for unit, _ in instrument.values()}


def test_the_reduced_layout_keeps_drift_values_in_ptr_instrument(tmp_path):
    """File B's names: no drift voltage, E/N or primary ion, and an actual value
    with a unit carries a trailing space in its name."""
    with h5py.File(_write(tmp_path, REDUCED, cycles=2), "r") as h5:
        info = h5["AddTraces/PTR-Instrument/Info"]
        assert info.dtype == np.dtype("S256")
        assert h5["AddTraces/PTR-Instrument/Data"].dtype == np.float32
        instrument = _traces(h5, "PTR-Instrument")
    assert "p-Drift_Act " in instrument
    assert instrument["p-Drift_Act "][0] == "mbar"
    assert instrument["T-Drift_Act "][0] == "°C"
    stripped = {name.strip() for name in instrument}
    assert {"p-Drift_Act", "T-Drift_Act"} <= stripped
    assert not stripped & {"Udrift_Act", "E/N_Act", "PrimIon_Act"}


def test_the_primary_ion_and_transmission_tables(tmp_path):
    with h5py.File(_write(tmp_path, ACQUISITION), "r") as h5:
        descriptions = h5["PTR-PrimaryIons/Descriptions"]
        masses_factors = h5["PTR-PrimaryIons/Masses_Factors"]
        assert descriptions.shape == (10,)
        assert descriptions.dtype == np.dtype("S256")
        assert masses_factors.shape == (10, 2, 10)
        names = read_strings(descriptions)
        masses_factors = masses_factors[:]
        transmission = h5["PTR-Transmission/Masses_Factors"]
        assert h5["PTR-Transmission/Descriptions"].shape == (1,)
        assert transmission.shape[:2] == (1, 2)
        transmission = transmission[0]
    # H3O+ is measured on H3(18)O+ at m/z 21.0221, times 500.
    h3o = names.index("H3O+")
    assert masses_factors[h3o, :, 0].tolist() == [21.0221, 500.0]
    assert names[:4] == ["H3O+", "O2+", "NH4+", "NO+"]
    assert names[4:] == [""] * 6
    assert (np.diff(transmission[0]) > 0).all()
    assert (transmission[1] > 0).all() and transmission[1].max() == 1.0


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_peaks_sit_at_a_sqrt_m_plus_b_of_each_cycle(tmp_path, layout):
    """Each peak's centroid is at the bin the file's own calibration of its
    cycle puts its m/z at, its bins add up to its area, and it moves with the
    calibration."""
    peaks = [
        Peak(21.0221, 2.0e4, 3000.0),
        Peak(59.0491, 800.0, 4500.0),
        Peak(137.1325, 150.0, 6000.0),
    ]
    path = _write(tmp_path, layout, cycles=4, calibration=CALIBRATION_STEP, peaks=peaks)
    with h5py.File(path, "r") as h5:
        spectra = h5["SPECdata/Intensities"][:]
        calibration = _calibration(h5, layout).astype(np.float64)

    centres = np.empty((4, len(peaks)))
    for cycle in range(4):
        a, b = calibration[cycle]
        for index, peak in enumerate(peaks):
            centre = a * math.sqrt(peak.mz) + b
            centres[cycle, index] = centre
            bins, counts = _window(
                spectra[cycle], centre, peak_fwhm_bins(peak.mz, a, peak.resolution)
            )
            assert bins[np.argmax(counts)] == round(centre)
            assert np.sum(bins * counts) / np.sum(counts) == pytest.approx(
                centre, abs=1e-4
            )
            assert np.sum(counts) == pytest.approx(peak.area, rel=1e-5)
    # The step moved every peak by more than a bin, and the periods' spectra
    # are the same within each.
    assert (np.abs(centres[2] - centres[0]) > 1).all()
    np.testing.assert_array_equal(spectra[0], spectra[1])
    np.testing.assert_array_equal(spectra[2], spectra[3])
    # Nothing but the peaks.
    total = sum(peak.area for peak in peaks)
    np.testing.assert_allclose(spectra.sum(axis=1, dtype=np.float64), total, rtol=1e-5)


def test_overlapping_peaks_add_up(tmp_path):
    """Two peaks a few bins apart share bins; each bin holds both."""
    peaks = [Peak(58.0413, 600.0, 3000.0), Peak(58.0426, 400.0, 3000.0)]
    with h5py.File(_write(tmp_path, ACQUISITION, cycles=1, peaks=peaks), "r") as h5:
        spectrum = h5["SPECdata/Intensities"][0].astype(np.float64)
        a, b = h5["CALdata/Spectrum"][0]
    centres = [peak_centre(peak.mz, a, b) for peak in peaks]
    assert abs(centres[1] - centres[0]) < peak_fwhm_bins(58.0, a, 3000.0)
    assert spectrum.sum() == pytest.approx(1000.0, rel=1e-5)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_peaks_width_is_its_m_over_r_on_the_time_axis(tmp_path, layout):
    """FWHM in bins is ``m / R`` times ``d(bin)/dm = a / (2 sqrt(m))``. The
    bins of a Gaussian of variance s^2 have variance s^2 + 1/12."""
    peaks = [Peak(33.0335, 1.0e4, 2000.0), Peak(93.0699, 1.0e4, 7000.0)]
    with h5py.File(_write(tmp_path, layout, cycles=1, peaks=peaks), "r") as h5:
        spectrum = h5["SPECdata/Intensities"][0]
        a, b = _calibration(h5, layout)[0].astype(np.float64)
    for peak in peaks:
        centre = peak_centre(peak.mz, a, b)
        fwhm = a * math.sqrt(peak.mz) / (2 * peak.resolution)
        bins, counts = _window(spectrum, centre, fwhm)
        mean = np.sum(bins * counts) / np.sum(counts)
        variance = np.sum((bins - mean) ** 2 * counts) / np.sum(counts)
        measured = 2 * math.sqrt(2 * math.log(2)) * math.sqrt(variance - 1 / 12)
        assert measured == pytest.approx(fwhm, rel=1e-4)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_reagent_switch_changes_the_peaks_of_its_cycles(tmp_path, layout):
    """A peak tied to a reagent shows only in that reagent's cycles."""
    peaks = [
        Peak(21.0221, 2.0e4, 4000.0, reagent=0),  # H3(18)O+
        Peak(30.99, 5.0e3, 4000.0, reagent=3),  # (15)NO+
        Peak(59.0491, 800.0, 4000.0),  # in every cycle
    ]
    path = _write(tmp_path, layout, cycles=4, reagent=[0, 0, 3, 3], peaks=peaks)
    with h5py.File(path, "r") as h5:
        spectra = h5["SPECdata/Intensities"][:]
        a, b = _calibration(h5, layout)[0].astype(np.float64)
        primary_ion_traces = [
            name
            for group in h5["AddTraces"]
            for name in _traces(h5, group)
            if name.strip().startswith("PrimIon")
        ]

    def area(cycle, peak):
        centre = peak_centre(peak.mz, a, b)
        _, counts = _window(
            spectra[cycle], centre, peak_fwhm_bins(peak.mz, a, peak.resolution)
        )
        return np.sum(counts)

    h3o, no, acetone = peaks
    for cycle in (0, 1):
        assert area(cycle, h3o) == pytest.approx(h3o.area, rel=1e-5)
        assert area(cycle, no) == 0
    for cycle in (2, 3):
        assert area(cycle, h3o) == 0
        assert area(cycle, no) == pytest.approx(no.area, rel=1e-5)
    for cycle in range(4):
        assert area(cycle, acetone) == pytest.approx(acetone.area, rel=1e-5)
    # Only the acquisition layout records the switch (the test above reads it).
    assert bool(primary_ion_traces) == (layout == ACQUISITION)


def test_the_defaults_make_a_file_of_four_cycles(tmp_path):
    with h5py.File(write_ionitof_file(tmp_path / "default.h5"), "r") as h5:
        assert "CALdata" in h5
        assert h5["SPECdata/Intensities"].shape == (4, DEFAULT_BINS)
        spectra = h5["SPECdata/Intensities"][:]
    np.testing.assert_allclose(
        spectra.sum(axis=1, dtype=np.float64),
        sum(peak.area for peak in DEFAULT_PEAKS),
        rtol=1e-5,
    )


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"layout": "tofdaq"}, "layout"),
        ({"cycles": 0}, "at least one cycle"),
        ({"cycles": 3, "calibration": [(1e4, -2e4)] * 2}, "calibration"),
        ({"cycles": 3, "reagent": [0, 0]}, "reagent"),
        ({"reagent": 4}, "names no primary ion"),
        ({"reagent": -1}, "names no primary ion"),
        ({"peaks": [Peak(300.0, 1.0, 4000.0)]}, "runs off the axis"),
        ({"peaks": [Peak(4.0, 1.0, 4000.0)]}, "runs off the axis"),
        ({"start": datetime(2026, 1, 1)}, "aware"),
        ({"calibration": (1e4, -2e4, 0.0)}, "a pair"),
        ({"reagent": 1.0}, "an integer"),
    ],
)
def test_the_writer_refuses_what_it_cannot_write(tmp_path, kwargs, message):
    with pytest.raises(ValueError, match=message):
        write_ionitof_file(tmp_path / "refused.h5", **kwargs)
