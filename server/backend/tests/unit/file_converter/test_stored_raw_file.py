"""A stored raw file is read as its conversion reads it.

``StoredRawFile`` reads, off a path, what ``RawProcessor`` reads of a file it
converts. Both inherit the reads (``RawFileReading``), so what can go wrong is
which fields are read, in which order, and what a failed read is called.
"""

from contextlib import contextmanager
from pathlib import Path
from queue import Queue
from threading import Event

import pytest

from mascope_backend.file_converter.errors import (
    EMPTY_ACQUISITION_MESSAGE,
    UNFINISHED_ACQUISITION_MESSAGE,
    EmptyAcquisitionError,
)
from mascope_backend.file_converter.schema import SampleFileProps
from mascope_thermo import processor
from mascope_thermo.processor import RAW_FILE_FIELDS, RawProcessor, StoredRawFile
from mascope_thermo.thermo import NoScansFoundError, UnfinishedAcquisitionError


_REPO_ROOT = Path(__file__).resolve().parents[5]
RAW_FILE = (
    _REPO_ROOT / "libraries/thermo/tests/test_files/KORBI2_AMB_POS_20260109174345.raw"
)

#: The fields a stored file keeps when it is read again: its name, its time
#: and its zone, which its upload gave as much as the file; the record of its
#: MS2 store, which is written with the store; and the instrument class and the
#: source format, which the reader that opens the file decides.
NOT_READ_FROM_THE_FILE = {
    "filename",
    "timestamp",
    "utc_offset",
    "utc_offset_source",
    "acquisition_timezone",
    "ms2_store",
    "instrument_type",
    "source_format",
}


def test_every_field_is_either_read_from_the_file_or_kept():
    """A field added to the schema has to be one or the other: read by
    ``RawFileReading``, or named above."""
    assert set(SampleFileProps.model_fields) == (
        set(RAW_FILE_FIELDS) | NOT_READ_FROM_THE_FILE
    )
    assert not set(RAW_FILE_FIELDS) & NOT_READ_FROM_THE_FILE


def test_the_fields_are_read_in_the_order_of_the_schema():
    """The censuses first: they are what refuses a misread file."""
    assert list(RAW_FILE_FIELDS) == [
        name for name in SampleFileProps.model_fields if name in RAW_FILE_FIELDS
    ]
    assert RAW_FILE_FIELDS[:2] == ("acquisition_params", "scan_streams")


def test_it_reads_what_the_converter_reads():
    if not RAW_FILE.exists():
        pytest.skip(f"sample file missing: {RAW_FILE}")
    converter = RawProcessor(
        socket_client=None, file_queue=Queue(), shutdown_event=Event()
    )
    converter.file_to_process = str(RAW_FILE)

    stored = StoredRawFile(str(RAW_FILE))
    fields = stored.read_fields()

    converted = converter._get_sample_file_props().model_dump()
    # When it was computed, and how long that took, differ run by run
    fingerprint = fields.pop("axis_fingerprint")
    assert fingerprint["status"] == converted["axis_fingerprint"]["status"]
    assert fields == {name: converted[name] for name in fields}
    assert tuple(fields) == tuple(n for n in RAW_FILE_FIELDS if n != "axis_fingerprint")
    assert stored.records_survey_scans() is converter._records_survey_scans is True


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (NoScansFoundError("none"), EMPTY_ACQUISITION_MESSAGE),
        (UnfinishedAcquisitionError("cut short"), UNFINISHED_ACQUISITION_MESSAGE),
    ],
)
def test_an_acquisition_with_nothing_in_it_is_named_as_one(monkeypatch, error, message):
    @contextmanager
    def broken(path):
        raise error
        yield

    monkeypatch.setattr(processor, "open_backend", broken)
    monkeypatch.setattr(processor, "RAW_FILE_FIELDS", ("length",))

    with pytest.raises(EmptyAcquisitionError, match=message[:20]) as raised:
        StoredRawFile("a file").read_fields()

    assert raised.value.__cause__ is error
