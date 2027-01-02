"""``H5Converter``: an ``.h5`` file goes to the processor for what wrote it.

TofDaq and IoniTOF both write ``.h5``, so the file's content decides. A file
IoniTOF wrote goes to ``IoniconProcessor``, one TofDaq wrote on Ionicon's PTR
instrument to ``TofDaqPtrProcessor``, and every other to ``H5Processor``, one
that cannot be read included.
"""

import subprocess
import sys
from pathlib import Path
from queue import Queue
from threading import Event

import h5py
import numpy as np
import pytest
from ionitof_acquisition import ionicon_test_support  # the tests root, on sys.path
from tofdaq_acquisition import write_tofdaq_file

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_backend.file_converter.h5_converter import H5Converter, processor_for
from mascope_backend.file_converter.peak_guard import PeakDetectionGuard
from mascope_ionicon.processor import IoniconProcessor
from mascope_tofwerk.processor import H5Processor


ionitof = ionicon_test_support()

CALIBRATION = (5_000.0, -10_000.0)
RESOLUTION = 2000.0
#: A peak at every other nominal mass of a short axis, which ends at m/z 64.
MASSES = [mz + 0.02 + mz * 4e-4 for mz in range(20, 62, 2)]


def _spectra(scans: int = 4, samples: int = 30_000) -> np.ndarray:
    """Scans with a peak at each of :data:`MASSES` over a background."""
    a, b = CALIBRATION
    sample = np.arange(float(samples))
    spectrum = np.zeros(samples)
    for mz in MASSES:
        sigma = a * np.sqrt(mz) / (2 * RESOLUTION) / 2.355
        spectrum += 5e4 * np.exp(-0.5 * ((sample - a * np.sqrt(mz) - b) / sigma) ** 2)
    return spectrum + np.random.default_rng(1603).poisson(2.0, (scans, samples))


def _tofdaq(path, **options):
    return write_tofdaq_file(
        path, _spectra(), **{"calibration": CALIBRATION, **options}
    )


def _without_attributes(path):
    """Drop every attribute of a file, as a tool that copies its datasets does."""
    with h5py.File(path, "r+") as h5_file:

        def drop(_name, item):
            for attribute in list(item.attrs):
                del item.attrs[attribute]

        drop("/", h5_file)
        h5_file.visititems(drop)
    return path


@pytest.fixture
def made(monkeypatch):
    """A converter whose processors only note what they are handed, as
    ``(processor's class, path)`` in ``made.handed``."""
    converter = H5Converter(
        socket_client=None, file_queue=Queue(), shutdown_event=Event()
    )
    converter.handed = []
    for processor in converter.processors.values():

        def convert(path, name=type(processor).__name__):
            converter.handed.append((name, path))

        monkeypatch.setattr(processor, "convert", convert)
    return converter


# ---- Which processor a file goes to -----------------------------------------


@pytest.mark.parametrize("layout", ionitof.LAYOUTS)
def test_an_ionitof_file_goes_to_ionicons_processor(tmp_path, made, layout):
    path = str(ionitof.write_ionitof_file(tmp_path / "ptr.h5", layout))

    made.convert(path)

    assert made.handed == [("IoniconProcessor", path)]


@pytest.mark.parametrize(
    "ptr, processor", [(False, "H5Processor"), (True, "TofDaqPtrProcessor")]
)
def test_a_tofdaq_file_goes_to_the_processor_of_its_maker(
    tmp_path, made, ptr, processor
):
    path = _tofdaq(tmp_path / "tof.h5", ptr=ptr)

    made.convert(path)

    assert made.handed == [(processor, path)]


def _not_hdf5(path):
    path.write_bytes(b"not an HDF5 file")


def _linked(path):
    """What makes a file IoniTOF's, but in another file."""
    other = ionitof.write_ionitof_file(path.with_name("other.h5"))
    with h5py.File(path, "w") as h5_file:
        h5_file["SPECdata"] = h5py.ExternalLink(str(other), "/SPECdata")


@pytest.mark.parametrize("write", [_not_hdf5, _linked, lambda path: None])
def test_a_file_that_cannot_be_read_goes_to_tofdaqs_processor(tmp_path, made, write):
    """Which fails it and says why; the look at it never does."""
    path = tmp_path / "file.h5"
    write(path)

    made.convert(str(path))

    assert made.handed == [("H5Processor", str(path))]


#: Holds a file open for writing until its input closes.
_WRITER = """
import sys, h5py
with h5py.File(sys.argv[1], "r+") as h5_file:
    print("open", flush=True)
    sys.stdin.read()
"""


def test_a_file_another_process_is_writing_is_told_all_the_same(tmp_path):
    """HDF5 refuses to lock it, and the look at it takes no lock."""
    path = ionitof.write_ionitof_file(tmp_path / "ptr.h5")
    writer = subprocess.Popen(
        [sys.executable, "-c", _WRITER, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    with writer:
        assert writer.stdout.readline().strip() == "open"
        with pytest.raises(OSError):
            h5py.File(path, "r").close()

        assert processor_for(str(path)) is IoniconProcessor


# ---- The file in hand -------------------------------------------------------


class _ThreadKilled(BaseException):
    """What no handler of a processor stops."""


def test_a_file_dealt_with_is_no_longer_in_hand(tmp_path, made):
    made.convert(_tofdaq(tmp_path / "tof.h5"))

    assert made.file_to_process is None
    assert made.requeue_inflight() is None


def test_a_file_the_thread_died_of_is_handed_back(tmp_path, made, monkeypatch):
    path = _tofdaq(tmp_path / "tof.h5")

    def die(file_path):
        made.processors[H5Processor].file_to_process = file_path
        raise _ThreadKilled

    monkeypatch.setattr(made.processors[H5Processor], "convert", die)
    with pytest.raises(_ThreadKilled):
        made.convert(path)

    assert made.requeue_inflight() == path
    assert made.file_queue.get_nowait() == path


def test_a_file_the_look_at_it_died_of_is_handed_back(tmp_path, made, monkeypatch):
    path = _tofdaq(tmp_path / "tof.h5")

    def die(_path):
        raise _ThreadKilled

    monkeypatch.setattr("mascope_backend.file_converter.h5_converter.is_ionitof", die)
    with pytest.raises(_ThreadKilled):
        made.convert(path)

    assert made.requeue_inflight() == path


def test_a_thread_that_dies_after_the_file_hands_nothing_back(
    tmp_path, made, monkeypatch
):
    """A processor that is done with a file says so, whatever ends the thread
    after that: the file would be converted twice."""
    path = _tofdaq(tmp_path / "tof.h5")

    def die(_path):
        made.processors[H5Processor].file_to_process = None
        raise _ThreadKilled

    monkeypatch.setattr(made.processors[H5Processor], "convert", die)
    with pytest.raises(_ThreadKilled):
        made.convert(path)

    assert made.requeue_inflight() is None
    assert made.file_queue.empty()


def test_a_worker_with_nothing_to_convert_ends_at_the_stop():
    converter = H5Converter(
        socket_client=None, file_queue=Queue(), shutdown_event=Event()
    )
    converter.daemon = True  # so that a failure does not keep pytest from ending
    converter.start()
    converter.join(timeout=0.3)
    assert converter.is_alive()

    converter.shutdown_event.set()
    converter.join(timeout=10)
    assert not converter.is_alive()


def test_every_processor_works_with_what_the_worker_was_given():
    """The stop ends a wait inside any, and the guard keeps each from
    detecting a file's peaks while a request detects them."""
    client, queue, stop, guard = object(), Queue(), Event(), PeakDetectionGuard()

    converter = H5Converter(client, queue, stop, guard)

    assert (converter.file_queue, converter.shutdown_event) == (queue, stop)
    for processor in converter.processors.values():
        assert processor.socket_client is client
        assert processor.file_queue is queue
        assert processor.shutdown_event is stop
        assert processor.peak_guard is guard


# ---- Whole conversions ------------------------------------------------------


@pytest.fixture
def streams(tmp_path) -> Path:
    folder = tmp_path / "streams"
    folder.mkdir()
    return folder


def test_one_worker_converts_the_files_of_both(streams, server):
    """Through the thread's own loop and one queue. The PTR file TofDaq wrote
    converts as any TofDaq file, with TofDaq's format and its peaks, and is
    Ionicon's all the same: in its props and in what the server is sent."""
    ptr = _tofdaq(streams / "PtrTof_2026.01.01-12h00m00s_tofdaq.h5", ptr=True)
    # No background, so it is stored as a blank, which is quick
    ionicon = ionitof.write_ionitof_file(
        streams / "Ptr_2026.01.01-12h00m00s_ionitof.h5"
    )
    queue, stop = Queue(), Event()
    queue.put(ptr)
    queue.put(str(ionicon))
    converter = H5Converter(
        socket_client=server.client, file_queue=queue, shutdown_event=stop
    )
    emit = server.client.emit

    def stop_after_the_second(event, data):
        emit(event, data)
        if event != "file_processing_progress" and "ionitof" in data["filename"]:
            stop.set()

    server.client.emit = stop_after_the_second
    converter.start()
    try:
        converter.join(timeout=60)
        assert not converter.is_alive()
    finally:
        stop.set()  # a thread left running would keep pytest from ending
    done = [
        (event, data["filename"])
        for event, data in server.events
        if event != "file_processing_progress"
    ]
    assert done == [
        ("file_processing_success", Path(ptr).name),
        ("file_processing_success", ionicon.name),
    ]
    assert list(streams.iterdir()) == []
    names = [Path(ptr).stem, ionicon.stem]
    assert [m_io.read_props(name)["source_format"] for name in names] == [
        "tofwerk_h5",
        "ionicon_h5",
    ]
    assert m_name.get_sample_file_type(names[0]) == "tof_h5"
    assert [m_io.read_props(name)["vendor"] for name in names] == [
        "IONICON Analytik",
        "IONICON Analytik",
    ]
    sent = [body for route, body in server.records if route == "sample/files"]
    assert [body["vendor"] for body in sent] == ["IONICON Analytik"] * 2
    found = m_io.load_peak_data(names[0])
    for mz in MASSES:
        assert np.abs(found.mz.values / mz - 1).min() < 2e-5


#: What a TofDaq file's spectra, times and settings cannot be read without.
ATTRIBUTES = (
    "Configuration File, IonMode, NbrWaveforms, FullSpectra/SampleInterval, "
    "FullSpectra/Single Ion Signal, FullSpectra/MassCalibMode, "
    "FullSpectra/MassCalibration nbrParameters, TimingData/AcquisitionTimeZero, "
    "TimingData/TofPeriod"
)


def _only_ion_mode_lost(path):
    with h5py.File(path, "r+") as h5_file:
        del h5_file.attrs["IonMode"]


def _only_timing_lost(path):
    with h5py.File(path, "r+") as h5_file:
        del h5_file["TimingData"]


@pytest.mark.parametrize(
    "lose, missing",
    [
        (_without_attributes, ATTRIBUTES),
        (_only_ion_mode_lost, "IonMode"),
        (_only_timing_lost, "the group TimingData"),
    ],
)
def test_a_file_that_lost_its_attributes_is_refused_by_name(
    streams, server, lose, missing
):
    """The uploader is told every one that is missing, and not the one h5py
    was asked for first."""
    path = _tofdaq(streams / "PtrTof_2026.01.01-12h00m00s_repacked.h5", ptr=True)
    lose(path)
    converter = H5Converter(
        socket_client=server.client, file_queue=Queue(), shutdown_event=Event()
    )

    converter.convert(path)

    ((_, told),) = [e for e in server.events if e[0] == "file_processing_error"]
    assert told["error"] == (
        f"The file lacks what a TofDaq file is read by: {missing}. A program that "
        "copied or repacked the file may have left them out; upload it as the "
        "acquisition software wrote it."
    )
    assert (streams / "failed_files" / Path(path).name).exists()
    assert server.records == []


def test_a_failure_of_another_kind_keeps_its_own_words(tmp_path, server):
    """A file with all of them, but without a dataset."""
    path = _tofdaq(tmp_path / "Tof_2026.01.01-12h00m00s_no_axis.h5")
    with h5py.File(path, "r+") as h5_file:
        del h5_file["FullSpectra/MassAxis"]
    converter = H5Converter(
        socket_client=server.client, file_queue=Queue(), shutdown_event=Event()
    )

    converter.convert(path)

    ((_, told),) = [e for e in server.events if e[0] == "file_processing_error"]
    assert "MassAxis" in told["error"]
    assert "lacks" not in told["error"]


def test_a_ptr_file_tofdaq_wrote_differs_in_its_vendor_alone(tmp_path):
    """The PTR groups change nothing else of what is read."""
    converter = H5Converter(
        socket_client=None, file_queue=Queue(), shutdown_event=Event()
    )
    props = []
    for folder, ptr in (("plain", False), ("ptr", True)):
        (tmp_path / folder).mkdir()
        path = _tofdaq(tmp_path / folder / "Tof_ambient.h5", ptr=ptr)
        processor = converter.processors[processor_for(path)]
        processor.file_to_process = path
        props.append(processor._get_sample_file_props())

    assert (props[0].vendor, props[1].vendor) == ("TOFWERK", "IONICON Analytik")
    assert props[0].model_copy(update={"vendor": props[1].vendor}) == props[1]
    assert props[1].polarity == "+"
