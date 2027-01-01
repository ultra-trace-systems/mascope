"""
Integration tests: a sample file's name starts with its own instrument.

``POST /api/sample/files`` and ``PATCH /api/sample/files/{id}`` take
``filename`` and ``instrument`` as separate fields. Every access check reads
the row's ``instrument``, and every data path is built from its ``filename``.
A name such as ``./<other instrument>_<time>`` is a new string for the
uniqueness check, yet its path normalises into the other instrument's folder:
a row filed under one instrument would then read, process and delete
another's data. Both routes now refuse a name that is not one segment
starting with ``<instrument>_``, for the row as it will be stored.
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from mascope_backend.db import SampleFile
from mascope_backend.db.id import gen_id


OWN = "name-rule-own"
OTHER = "name-rule-other"
STAMP = "2026.01.01-12h00m00s"


def _create_body(filename: str, instrument: str = OWN) -> dict:
    return {
        "filename": filename,
        "instrument": instrument,
        "instrument_type": "orbi",
        "datetime": "2026-01-01T12:00:00",
        "datetime_utc": "2026-01-01T12:00:00Z",
        "length": 60.0,
        "range": [0, 500],
        "polarity": "+",
    }


@pytest.mark.parametrize(
    "filename",
    [
        f"./{OTHER}_{STAMP}",
        f"{OTHER}_{STAMP}",
        f"{OWN}_{STAMP}/../../{OTHER}/2026.01.01/{OTHER}_{STAMP}",
    ],
)
@pytest.mark.asyncio
async def test_create_refuses_a_name_of_another_instrument(
    admin_client, async_session_factory, filename
):
    resp = await admin_client.post("/api/sample/files", json=_create_body(filename))

    assert resp.status_code == 422, resp.text
    # The refusal names the rule: the pentest control INJ-04 reads it as its
    # positive control.
    assert (
        "no path separator" in resp.text
        or "must start with its instrument's name" in resp.text
    ), resp.text
    async with async_session_factory() as session:
        stored = (
            await session.execute(
                select(SampleFile.sample_file_id).where(SampleFile.filename == filename)
            )
        ).all()
    assert stored == []


async def _store(async_session_factory, filename: str, instrument: str) -> str:
    """Write a row straight to the table, bypassing the routes' checks."""
    file_id = gen_id(16)
    async with async_session_factory() as session:
        session.add(
            SampleFile(
                sample_file_id=file_id,
                filename=filename,
                instrument=instrument,
                instrument_type="orbi",
                datetime=datetime(2026, 1, 1, 12, 0),
                datetime_utc=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
                length=60.0,
                range=[0, 500],
                polarity="+",
            )
        )
        await session.commit()
    return file_id


@pytest_asyncio.fixture
async def stored_rows(async_session_factory):
    """Rows the test stores, removed afterwards."""
    ids: list[str] = []

    async def store(filename: str, instrument: str = OWN) -> str:
        ids.append(await _store(async_session_factory, filename, instrument))
        return ids[-1]

    yield store

    async with async_session_factory() as session:
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(ids))
        )
        await session.commit()


async def _row(async_session_factory, file_id: str) -> tuple[str, str, float]:
    async with async_session_factory() as session:
        return tuple(
            (
                await session.execute(
                    select(
                        SampleFile.filename, SampleFile.instrument, SampleFile.length
                    ).where(SampleFile.sample_file_id == file_id)
                )
            ).one()
        )


def _update_body(filename: str, instrument: str, length: float = 60.0) -> dict:
    return {
        "filename": filename,
        "instrument": instrument,
        "datetime": "2026-01-01T12:00:00",
        "datetime_utc": "2026-01-01T12:00:00Z",
        "length": length,
        "range": [0, 500],
        "polarity": "+",
    }


@pytest.mark.parametrize(
    ("new_filename", "new_instrument", "what"),
    [
        (f"./{OTHER}_{STAMP}_a", OWN, "a leading ./ into the other's folder"),
        (f"{OTHER}_{STAMP}_a", OWN, "the filename alone, to the other's name"),
        (None, OTHER, "the instrument alone, leaving a name of the old one"),
    ],
)
@pytest.mark.asyncio
async def test_update_refuses_a_pair_that_disagrees(
    admin_client, async_session_factory, stored_rows, new_filename, new_instrument, what
):
    filename = f"{OWN}_{STAMP}_{gen_id(6)}"
    file_id = await stored_rows(filename)

    resp = await admin_client.patch(
        f"/api/sample/files/{file_id}",
        json=_update_body(new_filename or filename, new_instrument),
    )

    assert resp.status_code == 422, f"{what}: {resp.text}"
    assert await _row(async_session_factory, file_id) == (filename, OWN, 60.0)


@pytest.mark.asyncio
async def test_update_of_a_row_that_already_breaks_the_rule(
    admin_client, async_session_factory, stored_rows
):
    """Its other fields can be patched; its name cannot move to another bad one."""
    bad = f"./{OTHER}_{STAMP}_{gen_id(6)}"
    file_id = await stored_rows(bad)

    resp = await admin_client.patch(
        f"/api/sample/files/{file_id}", json=_update_body(bad, OWN, length=90.0)
    )
    assert resp.status_code == 200, resp.text
    assert await _row(async_session_factory, file_id) == (bad, OWN, 90.0)

    resp = await admin_client.patch(
        f"/api/sample/files/{file_id}",
        json=_update_body(f"{OTHER}_{STAMP}_b", OWN, length=90.0),
    )
    assert resp.status_code == 422, resp.text
    resp = await admin_client.patch(
        f"/api/sample/files/{file_id}", json=_update_body(bad, OTHER, length=90.0)
    )
    assert resp.status_code == 422, resp.text
    assert await _row(async_session_factory, file_id) == (bad, OWN, 90.0)

    # Repairing it is a change too, and a good pair is accepted.
    fixed = f"{OWN}_{STAMP}_{gen_id(6)}"
    resp = await admin_client.patch(
        f"/api/sample/files/{file_id}", json=_update_body(fixed, OWN, length=90.0)
    )
    assert resp.status_code == 200, resp.text
    assert await _row(async_session_factory, file_id) == (fixed, OWN, 90.0)


@pytest.mark.asyncio
async def test_bulk_delete_refuses_a_name_that_carries_a_path(admin_client):
    """The name authorised is the name deleted: a path is not a stored name."""
    resp = await admin_client.post(
        "/api/sample/files/delete",
        json={"filenames": [f"{OWN}_{STAMP}/../../{OTHER}/x/{OTHER}_{STAMP}"]},
    )

    assert resp.status_code == 422, resp.text
    # Refused by the body's check, before any file was looked up.
    assert "path separator" in resp.text, resp.text
