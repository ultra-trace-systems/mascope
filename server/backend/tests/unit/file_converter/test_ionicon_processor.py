"""``IoniconProcessor``: what it takes from an IoniTOF file, and what a
converted one reads as.

The files are synthetic, written by the writer the reader's own tests use, and
the trimmed real one that is committed. The conversions are whole ones, into a
filestore of their own (``conftest.server``).
"""

import logging
from datetime import UTC, datetime
from pathlib import Path
from queue import Queue
from threading import Event
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
from ionitof_acquisition import ionicon_test_support  # the tests root, on sys.path
from tofdaq_acquisition import write_tofdaq_file

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.compute as m_compute
from mascope_backend.api.controllers.calibration.lib import acquisition_axis
from mascope_backend.api.models.sample.files.sample_file_pydantic_model import (
    SampleFileCreate,
)
from mascope_backend.file_converter.errors import (
    EMPTY_ACQUISITION_MESSAGE,
    SINGLE_SCAN_MESSAGE,
    EmptyAcquisitionError,
)
from mascope_ionicon import ionitof as reader
from mascope_ionicon.metadata import get_acquisition_params
from mascope_ionicon.processor import MAX_MODEL_LENGTH, IoniconProcessor
from mascope_signal.instrument_func.fit import r_tof
from mascope_tofwerk.processor import H5Processor


ionitof = ionicon_test_support()
FIXTURE = (
    Path(ionitof.__file__).parent / "test_files" / "zenodo13869976_test3_7_5cycles.h5"
)

NAME = "Ptr_2026.01.01-12h00m00s_synthetic"
CALIBRATION = (10_000.0, -20_000.0)

#: A short axis, up to m/z 64, with a peak at every other nominal mass: enough
#: of a like width for the instrument functions to be fitted, and few masses
#: that hold noise alone, which take the detector longest.
AXIS = {"bins": 30_000, "calibration": (5_000.0, -10_000.0)}
RESOLUTION = 2000.0
PEAKS = tuple(
    ionitof.Peak(mz + 0.02 + mz * 4e-4, 3.0e5, RESOLUTION) for mz in range(20, 62, 2)
)


def _processor(path, processor=IoniconProcessor, client=None):
    made = processor(socket_client=client, file_queue=Queue(), shutdown_event=Event())
    made.file_to_process = str(path)
    return made


def _write(folder, name=NAME, **options):
    folder.mkdir(exist_ok=True)
    return ionitof.write_ionitof_file(
        folder / f"{name}.h5", **{"calibration": CALIBRATION, **options}
    )


def _without(path, *attributes):
    with h5py.File(path, "r+") as h5_file:
        for attribute in attributes:
            del h5_file.attrs[attribute]
    return path


def _with_noise(path):
    """Counts of a background in every bin, which the blank test and the fits
    measure a peak against."""
    rng = np.random.default_rng(1603)
    with h5py.File(path, "r+") as h5_file:
        spectra = h5_file["SPECdata/Intensities"]
        for cycle in range(spectra.shape[0]):
            spectra[cycle] = spectra[cycle] + rng.poisson(2.0, spectra.shape[1])
    return path


# ---- What it takes from a file ----------------------------------------------


@pytest.mark.parametrize("layout", ionitof.LAYOUTS)
def test_the_props_are_what_the_file_says(tmp_path, layout):
    path = _write(
        tmp_path,
        layout=layout,
        cycles=5,
        cycle_ms=500.0,
        timebin_width_ps=80.0,
        start=datetime(2026, 1, 1, 1, 30, 15, 750_000, tzinfo=UTC),
        utc_offset_s=-12_600.0,
    )

    props = _processor(path)._get_sample_file_props()

    assert props.timestamp == "2025-12-31T22:00:15"
    assert (props.utc_offset, props.utc_offset_source) == (-12_600.0, "file")
    assert props.sample_interval == 0.08  # [ns]
    assert props.interval == pytest.approx(0.5)
    assert props.length == pytest.approx(2.5)
    assert props.mz_calibration == {"mode": 0, "par": list(CALIBRATION)}
    # The axis the spectra are read on, without the bins below m/z 10
    assert props.range == pytest.approx([10.0, 168.9974], abs=1e-3)
    assert props.range[0] >= 10.0
    assert props.polarity == "+"
    assert props.single_ion_signal == 1.0
    assert props.method_file is None
    assert props.instrument_type == "tof"
    assert props.source_format == "ionicon_h5"
    assert props.vendor == "IONICON Analytik"
    assert props.instrument_model is None  # as the two real files at hand
    assert props.scan_streams == []
    with h5py.File(path, "r") as h5_file:
        assert props.acquisition_params == get_acquisition_params(h5_file)
    assert props.acquisition_params["layout"] == layout


def test_the_props_of_a_real_file():
    """Against the file's own datasets, read without the reader."""
    props = _processor(FIXTURE)._get_sample_file_props()

    with h5py.File(FIXTURE, "r") as h5_file:
        offset_s = float(h5_file.attrs["UTC_Offset"][0])
        width_ps = float(h5_file.attrs["Timebin width (ps)"][0])
        labview_s = h5_file["SPECdata/Times"][:, 1]
        bins = h5_file["SPECdata/Intensities"].shape[1]
        names = [
            name.decode("latin-1").strip() for name in h5_file["AddTraces/Misc/Info"][0]
        ]
        pairs = h5_file["AddTraces/Misc/Data"][
            :,
            [names.index(f"Misc.DataCollection.ACQ_SRV_MassCal_{p}_Act") for p in "ab"],
        ]
    local = labview_s[0] - ionitof.LABVIEW_TO_UNIX_S + offset_s
    assert props.timestamp == datetime.fromtimestamp(local, tz=UTC).strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    assert props.utc_offset == offset_s
    assert props.sample_interval == width_ps / 1000 == 0.1
    assert props.length == pytest.approx(5.0, abs=0.01)
    assert props.mz_calibration["mode"] == 0
    assert props.mz_calibration["par"] in pairs.astype(float).tolist()
    a, b = props.mz_calibration["par"]
    assert props.range[1] == pytest.approx(((bins - 1 - b) / a) ** 2)


def test_the_file_is_read_once_for_all_of_them(tmp_path, monkeypatch):
    """Every property answers from one reading of the cycles' times and
    calibrations, and the next file gets a reading of its own."""
    reads = []
    monkeypatch.setattr(
        "mascope_ionicon.processor.read_acquisition",
        lambda h5_file: (
            reads.append(h5_file.filename) or reader.read_acquisition(h5_file)
        ),
    )
    first = _write(tmp_path, cycles=3)
    second = _write(tmp_path, f"{NAME}_2", cycles=2)
    processor = _processor(first)

    assert processor._get_sample_file_props().length == pytest.approx(3.0)
    assert reads == [str(first)]

    processor._await_file_context = lambda: None
    processor.socket_client = SimpleNamespace(
        emit=lambda *_: None,
        context_manager=SimpleNamespace(
            clear_context=lambda _: None, get_context=lambda _: None
        ),
    )
    lengths = []
    processor._process_file = lambda props, _path: lengths.append(props.length)
    processor.convert(str(second))
    assert lengths == [pytest.approx(2.0)]


@pytest.mark.parametrize(
    "context, offset, source",
    [
        (
            {"instrument_timezone": "Asia/Tokyo", "browser_timezone": "UTC"},
            32_400.0,
            "agent",
        ),
        ({"browser_timezone": "America/New_York"}, -18_000.0, "browser"),
    ],
)
def test_a_file_without_an_offset_takes_the_uploads_zone(
    tmp_path, context, offset, source
):
    path = _without(_write(tmp_path), "UTC_Offset")
    client = SimpleNamespace(
        context_manager=SimpleNamespace(
            get_context=lambda _name: SimpleNamespace(**context)
        )
    )

    props = _processor(path, client=client)._get_sample_file_props()

    assert (props.utc_offset, props.utc_offset_source) == (offset, source)
    # Noon UTC, at that offset
    assert (
        props.timestamp
        == {
            "agent": "2026-01-01T21:00:00",
            "browser": "2026-01-01T07:00:00",
        }[source]
    )


def test_an_instrument_on_utc_is_one_that_says_its_offset(tmp_path):
    """An offset of zero is what the file says, not a file that says nothing."""
    path = _write(tmp_path, utc_offset_s=0.0)
    client = SimpleNamespace(
        context_manager=SimpleNamespace(
            get_context=lambda _name: SimpleNamespace(instrument_timezone="Asia/Tokyo")
        )
    )

    props = _processor(path, client=client)._get_sample_file_props()

    assert (props.utc_offset, props.utc_offset_source) == (0.0, "file")
    assert props.timestamp == "2026-01-01T12:00:00"


def test_with_no_zone_anywhere_the_offset_is_a_guess(tmp_path):
    path = _without(_write(tmp_path), "UTC_Offset")

    props = _processor(path)._get_sample_file_props()

    assert props.utc_offset_source == "guess"


@pytest.mark.parametrize("width", [None, 0.0])
def test_a_file_that_gives_no_bin_width_is_refused(tmp_path, width):
    """Without it a peak's area would be integrated over m/z."""
    path = _without(_write(tmp_path), "Timebin width (ps)")
    if width is not None:
        with h5py.File(path, "r+") as h5_file:
            h5_file.attrs["Timebin width (ps)"] = np.array([width])

    with pytest.raises(ValueError, match=r"Timebin width \(ps\)"):
        _processor(path)._get_sample_file_props()


def test_a_file_with_no_recorded_cycle_is_an_empty_acquisition(tmp_path):
    path = _write(tmp_path)
    with h5py.File(path, "r+") as h5_file:
        h5_file["SPECdata/Times"][...] = 0.0

    with pytest.raises(EmptyAcquisitionError) as refused:
        _processor(path)._get_sample_file_props()

    assert str(refused.value) == EMPTY_ACQUISITION_MESSAGE


def test_a_file_with_one_cycle_is_refused_as_a_tofdaq_file_is(tmp_path):
    with pytest.raises(EmptyAcquisitionError) as refused:
        _processor(_write(tmp_path, cycles=1))._get_sample_file_props()

    assert str(refused.value) == SINGLE_SCAN_MESSAGE


@pytest.mark.parametrize(
    "name, stored",
    [
        (NAME, NAME),
        ("Ptr_ambient", "Ptr_2026.01.01-14h00m00s_ambient"),
        ("ambient", "ambient_2026.01.01-14h00m00s"),
    ],
)
def test_the_stored_name_carries_the_acquisition_time(tmp_path, name, stored):
    assert _processor(_write(tmp_path, name)).filename == stored


def _named(path, subtype, instrument_type=b"IoniTof"):
    with h5py.File(path, "r+") as h5_file:
        h5_file.attrs["InstSubType"] = np.array([subtype], dtype="S256")
        h5_file.attrs["InstrumentType"] = np.array([instrument_type], dtype="S256")
    return path


@pytest.mark.parametrize(
    "subtype, model",
    [
        (b"PTR-TOF 8000", "PTR-TOF 8000"),
        (b"  model Y ", "model Y"),
        (b"", None),
        (b"   ", None),
        (b"IoniTof", None),  # the software again, not the instrument
        (b"8000", None),
        (b"model\x00Y", None),
        (b"m" * 128, "m" * 128),
        (b"m" * 129, None),
    ],
)
def test_the_model_is_the_subtype_where_it_names_one(tmp_path, subtype, model):
    path = _named(_write(tmp_path), subtype)

    assert _processor(path)._get_sample_file_props().instrument_model == model


def test_the_longest_model_is_the_longest_the_registration_takes():
    field = SampleFileCreate.model_fields["instrument_model"]

    assert [rule.max_length for rule in field.metadata] == [MAX_MODEL_LENGTH]


# ---- What a converted file reads as -----------------------------------------


def _convert(path, server, processor=IoniconProcessor):
    """Convert a file as the converter does, and give its stored name."""
    _processor(path, processor, server.client).convert(str(path))
    assert [event for event, _ in server.events[-1:]] == ["file_processing_success"], (
        server.events[-1]
    )
    return server.records[-1][1]["filename"]


@pytest.fixture
def streams(tmp_path):
    folder = tmp_path / "streams"
    folder.mkdir()
    return folder


def test_a_converted_file_reads_back_as_ionitofs(streams, server):
    path = _with_noise(_write(streams, cycle_ms=500.0, peaks=PEAKS, **AXIS))
    written, _ = reader.compute_sum_signal(path)

    filename = _convert(path, server)

    assert filename == NAME
    assert not path.exists()
    assert m_name.get_sample_file_type(filename) == "ionicon_h5"
    np.testing.assert_allclose(m_compute.get_sum_signal(filename), written, rtol=1e-6)
    np.testing.assert_allclose(
        m_compute.get_scan_timestamps(filename), [0.0, 0.5, 1.0, 1.5]
    )
    assert m_compute.get_polarity_options(filename) == "+"
    found = m_io.load_peak_data(filename)
    for peak in PEAKS:
        assert np.abs(found.mz.values / peak.mz - 1).min() < 5e-6


def _voltages_as_text(path):
    """A type the reader does not expect there."""
    with h5py.File(path, "r+") as h5_file:
        h5_file["PTR-Transmission/Voltages"] = np.array([b"150 V"])


def _damaged_masses(path):
    """A compressed table whose bytes are gone from the disk."""
    name = "PTR-Transmission/Masses_Factors"
    with h5py.File(path, "r+") as h5_file:
        table = h5_file[name][()]
        del h5_file[name]
        stored = h5_file.create_dataset(
            name, data=table, chunks=table.shape, compression="gzip"
        )
        h5_file.flush()
        chunk = stored.id.get_chunk_info(0)
    with open(path, "r+b") as raw:
        raw.seek(chunk.byte_offset)
        raw.write(bytes(chunk.size))


@pytest.mark.parametrize("spoil", [_voltages_as_text, _damaged_masses])
def test_a_table_that_cannot_be_read_costs_the_summary_alone(
    streams, server, caplog, spoil
):
    """What the spectra need is read, so the file is converted, and the log
    says what of it was not."""
    path = _with_noise(_write(streams, peaks=PEAKS, **AXIS))
    spoil(path)

    with caplog.at_level(logging.WARNING, logger="mascope_ionicon.processor"):
        filename = _convert(path, server)

    props = m_io.read_props(filename)
    assert props["acquisition_params"] == {}
    assert props["vendor"] == "IONICON Analytik"
    assert props["instrument_model"] is None
    assert props["mz_calibration"] == {"mode": 0, "par": list(AXIS["calibration"])}
    assert len(m_io.load_peak_data(filename).mz) >= len(PEAKS)
    (record,) = [r for r in caplog.records if r.name == "mascope_ionicon.processor"]
    assert record.getMessage() == f"Could not read the PTR metadata of {path}"
    assert record.exc_info


def test_what_the_server_is_sent_of_it(streams, server):
    """The instrument function's row names a method file, which an IoniTOF file
    has not, as the empty text; the sample file's may be null."""
    path = _with_noise(_write(streams, peaks=PEAKS, **AXIS))
    _convert(_named(path, b"PTR-TOF 8000"), server)

    (function_route, function), (file_route, file) = server.records
    assert function_route == "instrument_configs"
    assert function["method_file"] == ""
    # A TOF's resolution function has two coefficients
    assert r_tof(40.0, *function["resolution_function"]) == pytest.approx(
        RESOLUTION, rel=0.1
    )
    assert file_route == "sample/files"
    assert file["method_file"] is None
    assert file["instrument_function_id"] == "a-function"
    assert file["datetime"] == "2026-01-01T14:00:00"
    assert file["datetime_utc"] == "2026-01-01T12:00:00+00:00"
    assert file["polarity"] == "+"
    assert file["vendor"] == "IONICON Analytik"
    assert file["instrument_model"] == "PTR-TOF 8000"


def test_the_stored_calibration_is_the_axis_the_raw_file_gives(streams, server):
    """Of a file IoniTOF recalibrated as it ran: the record the converter
    stores and what a refit reads from the raw file are one calibration, and
    not that of the first cycle or of the last."""
    first, most, last = (5e3, -10_000.0), (5_001.0, -10_005.0), (5_003.0, -10_015.0)
    path = _write(
        streams,
        cycles=5,
        bins=AXIS["bins"],
        calibration=[first, most, most, most, last],
        peaks=PEAKS,
    )

    filename = _convert(path, server)

    stored = m_io.read_props(filename)["mz_calibration"]
    raw = acquisition_axis.read_raw_axis(filename)
    assert stored == {"mode": 0, "par": list(most)}
    assert {key: raw[key] for key in ("mode", "par")} == stored
    assert server.records[-1][1]["mz_calibration"] == stored


def test_a_peaks_area_is_what_a_tofdaq_file_of_the_same_ions_gives(streams, server):
    """One acquisition in both formats, in ions/s per bin at one sample
    interval: an ion counts the same in either."""
    path = _with_noise(
        _write(streams, cycle_ms=500.0, timebin_width_ps=250.0, peaks=PEAKS, **AXIS)
    )
    with h5py.File(path, "r") as h5_file:
        ions_per_s = h5_file["SPECdata/Intensities"][:] / 0.5
    tofdaq = write_tofdaq_file(
        streams / "Tof_2026.01.01-12h00m00s_synthetic.h5",
        ions_per_s,
        calibration=AXIS["calibration"],
        sample_interval_ns=0.25,
        scan_s=0.5,
    )

    ionicon = m_io.load_peak_data(_convert(path, server)).compute()
    tofwerk = m_io.load_peak_data(_convert(tofdaq, server, H5Processor)).compute()

    for peak in PEAKS:
        areas = [
            float(found.sum_peak_areas[np.abs(found.mz.values - peak.mz).argmin()])
            for found in (ionicon, tofwerk)
        ]
        assert areas[0] == pytest.approx(areas[1], rel=1e-3)
        # Its ions per second over the four cycles, times the bin's width [ns],
        # as closely as the one fitted peak shape follows each peak
        assert areas[0] == pytest.approx(4 * peak.area / 0.5 * 0.25, rel=0.15)
