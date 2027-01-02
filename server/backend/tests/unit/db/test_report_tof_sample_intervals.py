"""
Tests: the report of the stored TOF files' sample intervals.

A file that records an interval, one that records none and one that records
null had their peak areas integrated three different ways, so the report
counts them apart (``report_tof_sample_intervals``). It is passed on from
production servers, so it names no instrument, file or path.
"""

import json
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy import delete
from test_utils import gen_test_id

import mascope_file.name as m_name
from mascope_backend.db import SampleFile
from mascope_backend.db.scripts import report_tof_sample_intervals as script


FIRST, SECOND = "ZuluTof", "AlphaTof"

#: The seeded files, oldest first: instrument, type, and the ``.props`` text,
#: None for a file that has none on disk.
FILES = {
    "quarter": (FIRST, "tof", json.dumps({"sample_interval": 0.25})),
    "second-tof": (SECOND, "tof", json.dumps({"sample_interval": 0.2})),
    "quarter-again": (FIRST, "tof", json.dumps({"sample_interval": 0.25})),
    "nearly": (FIRST, "tof", json.dumps({"sample_interval": 0.25000000000000006})),
    "absent": (FIRST, "tof", json.dumps({"interval": 1.0})),
    "null": (FIRST, "tof", json.dumps({"sample_interval": None})),
    "null-again": (FIRST, "tof", json.dumps({"sample_interval": None})),
    "gone": (FIRST, "tof", None),
    "cut-short": (FIRST, "tof", '{"sample_interval": 0.2'),
    "not-finite": (FIRST, "tof", '{"sample_interval": NaN}'),
    "after-the-unreadable": (FIRST, "tof", json.dumps({"sample_interval": 0.5})),
    "orbi": (FIRST, "orbi", json.dumps({"sample_interval": None})),
}


@pytest_asyncio.fixture
async def stored_files(async_session_factory, tmp_path, monkeypatch):
    """The files' rows, and their ``.props`` in a filestore of their own."""
    monkeypatch.setattr(
        m_name, "parse_path_from_item_filename", lambda name: str(tmp_path / name)
    )
    ids = []
    async with async_session_factory() as session:
        for hour, (name, (instrument, kind, props)) in enumerate(FILES.items()):
            ids.append(gen_test_id())
            session.add(
                SampleFile(
                    sample_file_id=ids[-1],
                    filename=f"{instrument}_{name}",
                    instrument=instrument,
                    instrument_type=kind,
                    datetime=datetime(2026, 10, 1, hour),
                    datetime_utc=datetime(2026, 10, 1, hour, tzinfo=UTC),
                    length=1.0,
                    range=[10.0, 500.0],
                    polarity="-",
                )
            )
            if props is not None:
                folder = tmp_path / f"{instrument}_{name}"
                folder.mkdir()
                (folder / ".props").write_text(props)
        await session.commit()
    yield
    async with async_session_factory() as session:
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(ids))
        )
        await session.commit()


@pytest.mark.asyncio
async def test_each_case_is_counted_apart_per_instrument(stored_files, monkeypatch):
    """Through the script's own run: the Orbitrap file is left out, and the
    three files that cannot be read do not stop the one after them."""
    lines = []

    async def configured():
        """The suite's engine is the one to read."""
        lines.append("configured")

    monkeypatch.setattr(script, "configure_database_engine", configured)
    monkeypatch.setattr(script.runtime.logger, "info", lines.append)

    await script.run()

    assert lines == [
        "configured",
        "TOF sample intervals: 11 TOF file(s) of 2 instrument(s). Nothing is written.",
        "Instrument A: 10 file(s)",
        "    recorded 0.25 ns: 2 file(s)",
        "    recorded 0.25000000000000006 ns: 1 file(s)",
        "    recorded 0.5 ns: 1 file(s)",
        "    not recorded (default of 0.25 ns used): 1 file(s)",
        "    recorded as null (area integrated in m/z): 2 file(s)",
        "    could not be read: 3 file(s) "
        "(1 FileNotFoundError, 1 JSONDecodeError, 1 ValueError)",
        "Instrument B: 1 file(s)",
        "    recorded 0.2 ns: 1 file(s)",
        "    not recorded (default of 0.25 ns used): 0 file(s)",
        "    recorded as null (area integrated in m/z): 0 file(s)",
        "    could not be read: 0 file(s)",
    ]


def test_it_tells_the_runner_that_it_writes_nothing():
    """What keeps the runner from dumping the database before a report."""
    assert script.WRITES_NOTHING is True


def test_letters_go_on_after_z():
    assert [script.letter(index) for index in (0, 1, 25, 26, 27, 52)] == [
        "A",
        "B",
        "Z",
        "AA",
        "AB",
        "BA",
    ]
