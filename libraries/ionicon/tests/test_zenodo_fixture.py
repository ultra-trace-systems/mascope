"""
The committed PTR-TOF fixture, ``test_files/zenodo13869976_test3_7_5cycles.h5``,
and the script that trims it, ``make_fixture.py``.

The fixture is pinned as the brief for it asks: it opens with h5py, holds 5
cycles of 580,001 bins and the source's attributes with their types, stays
under 2 MB, and its README carries the attribution CC-BY-4.0 asks for. The
script is pinned on synthetic files, since the source is 65 MB and not in the
repository.
"""

from pathlib import Path

import h5py
import numpy as np
import pytest
from ionicon_test_support import ACQUISITION, REDUCED, write_ionitof_file
from make_fixture import COMPRESS_FROM, LEFT_OUT, trim


TEST_FILES = Path(__file__).parent / "test_files"
FIXTURE = TEST_FILES / "zenodo13869976_test3_7_5cycles.h5"

CYCLES = 5
BINS = 580_001

#: The source's root attributes, with the type each is stored with.
ROOT_ATTRS = {
    "CPS": "float64",
    "IC_StartTime": "float64",
    "InstrumentType": "S256",
    "Pulsing Period (ns)": "float64",
    "Single Spec Duration (ms)": "float64",
    "Start Delay (ns)": "float64",
    "Timebin width (ps)": "float64",
    "UTC_Offset": "float64",
}

#: The source's datasets with one row per cycle, and their columns.
PER_CYCLE = {
    "SPECdata/Intensities": (BINS,),
    "SPECdata/Times": (3,),
    "AddTraces/Misc/Data": (56,),
    "AddTraces/PTR-Instrument/Data": (83,),
    "PROCESSED/MassCalibration/ParametersData": (2,),
    "PROCESSED/TraceData/ConcentrationsData": (1049,),
    "PROCESSED/TraceData/CorrectedData": (1049,),
    "PROCESSED/TraceData/RawData": (211,),
}


@pytest.fixture(scope="module")
def fixture_h5():
    with h5py.File(FIXTURE, "r") as h5:
        yield h5


def _datasets(h5):
    found = {}
    h5.visititems(
        lambda name, obj: (
            found.__setitem__(name, obj) if isinstance(obj, h5py.Dataset) else None
        )
    )
    return found


class TestCommittedFixture:
    def test_under_two_megabytes(self):
        assert FIXTURE.stat().st_size < 2_000_000

    def test_whitelisted_in_git(self):
        lines = (TEST_FILES / ".gitignore").read_text().splitlines()
        assert "*.h5" in lines
        assert f"!{FIXTURE.name}" in lines

    def test_spectra_keep_five_cycles_of_every_bin(self, fixture_h5):
        spectra = fixture_h5["SPECdata/Intensities"]
        assert spectra.shape == (CYCLES, BINS)
        assert spectra.dtype == np.float32
        assert spectra.compression == "gzip"
        assert spectra.compression_opts == 9
        assert spectra.shuffle
        assert spectra.chunks == (1, BINS)
        # Real counts in every cycle, not an empty or zeroed copy.
        assert (spectra[:].sum(axis=1) > 1e6).all()

    def test_per_cycle_datasets_keep_five_rows(self, fixture_h5):
        for name, columns in PER_CYCLE.items():
            assert fixture_h5[name].shape == (CYCLES, *columns), name

    def test_cycles_are_the_first_five_in_order(self, fixture_h5):
        times = fixture_h5["SPECdata/Times"][:]
        assert np.all(np.diff(times[:, 0]) == 1)
        assert np.allclose(np.diff(times[:, 1]), 1.0, atol=0.05)

    def test_root_attributes_keep_their_types(self, fixture_h5):
        attrs = fixture_h5.attrs
        assert {name: attrs.get_id(name).dtype.str.lstrip("<|") for name in attrs} == {
            name: np.dtype(kind).str.lstrip("<|") for name, kind in ROOT_ATTRS.items()
        }
        assert attrs["InstrumentType"][0] == b"IoniTof"
        assert attrs["Timebin width (ps)"][0] == 100.0

    def test_other_datasets_are_whole(self, fixture_h5):
        # One row per peak, not per cycle: 211 peaks of the authors' table.
        assert fixture_h5["PROCESSED/TraceData/PeakTableData"].shape == (211, 10)
        assert fixture_h5["PROCESSED/AverageSpectrum/MassAxis"].shape == (BINS,)
        assert len(fixture_h5["PROCESSED/TraceData/PeakTable"]) == 211

    def test_average_spectrum_left_out(self, fixture_h5):
        assert "PROCESSED/AverageSpectrum/AverageSpectrum" not in fixture_h5

    def test_readme_carries_the_attribution(self):
        readme = (TEST_FILES / "README.md").read_text()
        for needed in (
            FIXTURE.name,
            "Olivier Durif",
            "10.5281/zenodo.13869976",
            "CC-BY-4.0",
            "trimmed",
            "PROCESSED/",
        ):
            assert needed in readme, needed


def _peak_table(h5, peaks):
    """A per-peak table under ``PROCESSED/TraceData`` whose name matches a
    per-cycle pattern, as file B's ``PeakTableData`` does."""
    h5.create_dataset(
        "PROCESSED/TraceData/PeakTableData",
        data=np.arange(peaks * 3, dtype=np.float64).reshape(peaks, 3),
    )


class TestTrim:
    @pytest.fixture
    def reduced(self, tmp_path):
        path = write_ionitof_file(tmp_path / "source.h5", REDUCED, cycles=6)
        with h5py.File(path, "a") as h5:
            # Growable, as file B's spectra are.
            spectra = h5["SPECdata/Intensities"][()]
            del h5["SPECdata/Intensities"]
            h5.create_dataset(
                "SPECdata/Intensities",
                data=spectra,
                maxshape=(None, None),
                chunks=(1, spectra.shape[1]),
            )
            _peak_table(h5, peaks=4)
            h5["PROCESSED/TraceData/PeakTableData"].attrs.create(
                "label", b"peaks", dtype="S256"
            )
            # As many rows as cycles, but under no per-cycle name: file B's
            # holds 5 transmission curves.
            h5.create_dataset(
                "PROCESSED/Transmission/TransmissionData",
                data=np.arange(6 * 2 * 8, dtype=np.float32).reshape(6, 2, 8),
            )
            h5.create_dataset(
                LEFT_OUT[0], data=np.ones(h5["SPECdata/Intensities"].shape[1])
            )
            calibration = h5["PROCESSED/MassCalibration"].attrs
            calibration["MeanNumber"] = np.array([1], dtype=np.int32)
            # A scalar fixed-length string reads back as a short bytes value.
            calibration.create("Method", b"abc", dtype="S256")
        return path

    def test_per_cycle_rows_trimmed_rest_whole(self, reduced, tmp_path):
        out = tmp_path / "out.h5"
        trim(reduced, out, cycles=2)
        with h5py.File(reduced, "r") as src, h5py.File(out, "r") as dst:
            for name in (
                "SPECdata/Intensities",
                "SPECdata/Times",
                "AddTraces/PTR-Instrument/Data",
                "PROCESSED/MassCalibration/ParametersData",
            ):
                assert dst[name].shape == (2, *src[name].shape[1:]), name
                np.testing.assert_array_equal(dst[name][()], src[name][:2])
            for name in (
                "AddTraces/PTR-Instrument/Info",
                "PROCESSED/MassCalibration/SettingsData",
                "PROCESSED/TraceData/PeakTableData",
                "PROCESSED/Transmission/TransmissionData",
            ):
                assert dst[name].dtype == src[name].dtype, name
                np.testing.assert_array_equal(dst[name][()], src[name][()])

    def test_every_object_copied_but_the_left_out(self, reduced, tmp_path):
        out = tmp_path / "out.h5"
        trim(reduced, out, cycles=2)
        with h5py.File(reduced, "r") as src, h5py.File(out, "r") as dst:
            src_names, dst_names = [], []
            src.visit(src_names.append)
            dst.visit(dst_names.append)
        assert sorted(dst_names) == sorted(set(src_names) - set(LEFT_OUT))
        assert "PROCESSED/AverageSpectrum" in dst_names

    def test_attributes_keep_type_and_shape(self, reduced, tmp_path):
        out = tmp_path / "out.h5"
        trim(reduced, out, cycles=2)
        with h5py.File(reduced, "r") as src, h5py.File(out, "r") as dst:
            for path in (
                "/",
                "PROCESSED/MassCalibration",
                "PROCESSED/TraceData/PeakTableData",
            ):
                s, d = src[path].attrs, dst[path].attrs
                assert list(d) == list(s), path
                for name in s:
                    assert d.get_id(name).dtype == s.get_id(name).dtype, name
                    assert d.get_id(name).shape == s.get_id(name).shape, name
                    np.testing.assert_array_equal(d[name], s[name])
            assert dst.attrs.get_id("InstrumentType").dtype == np.dtype("S256")
            method = dst["PROCESSED/MassCalibration"].attrs.get_id("Method")
            assert method.dtype == np.dtype("S256")
            assert method.shape == ()

    def test_filters(self, reduced, tmp_path):
        out = tmp_path / "out.h5"
        trim(reduced, out, cycles=2)
        with h5py.File(out, "r") as dst:
            spectra = dst["SPECdata/Intensities"]
            assert spectra.nbytes >= COMPRESS_FROM
            assert (spectra.compression, spectra.compression_opts) == ("gzip", 9)
            assert spectra.shuffle
            assert spectra.chunks == (1, spectra.shape[1])
            assert spectra.maxshape == (None, None)
            small = dst["PROCESSED/MassCalibration/ParametersData"]
            assert small.nbytes < COMPRESS_FROM
            assert small.chunks is None and small.compression is None

    def test_acquisition_layout_trims_too(self, tmp_path):
        source = write_ionitof_file(tmp_path / "source.h5", ACQUISITION, cycles=4)
        out = tmp_path / "out.h5"
        trim(source, out, cycles=3)
        with h5py.File(out, "r") as dst:
            assert dst["SPECdata/Intensities"].shape[0] == 3
            assert dst["AddTraces/PTR-Reaction/Data"].shape[0] == 3

    def test_refuses_more_cycles_than_the_source(self, reduced, tmp_path):
        with pytest.raises(SystemExit, match="6 cycles"):
            trim(reduced, tmp_path / "out.h5", cycles=7)

    def test_same_bytes_every_run(self, reduced, tmp_path):
        trim(reduced, tmp_path / "a.h5", cycles=2)
        trim(reduced, tmp_path / "b.h5", cycles=2)
        assert (tmp_path / "a.h5").read_bytes() == (tmp_path / "b.h5").read_bytes()
