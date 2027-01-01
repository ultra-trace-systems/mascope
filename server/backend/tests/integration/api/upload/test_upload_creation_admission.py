"""
Integration tests: a resumable upload is created without a body, and the disk
floor counts what the uploads before it have yet to send.

Both close a way for an admitted upload to take disk nobody checked. The
upload library writes a creation's body to the spool without comparing it with
the length the creation declares, so a creation that carries one is refused.
And an upload declares its size at creation but sends its bytes later, so the
floor compares the free space less those outstanding claims; a claim ends when
the upload's file leaves the spool.

The real routes are driven over a spool of each test's own: the claims are read
off the spool, and the shared one holds other runs' uploads.
"""

import asyncio
import base64
import inspect
import os
import time
from unittest.mock import AsyncMock

import pytest

from mascope_backend.api.controllers.sample.files import sample_files_controller
from mascope_backend.api.lib import disk_floor
from mascope_backend.api.routes.sample.files import sample_files_routes


TUS_URL = "/api/sample/files/upload/tus/"
TUS_HEADERS = {"Tus-Resumable": "1.0.0"}

FLOOR = 1000


@pytest.fixture(autouse=True)
def _converter_connected(monkeypatch):
    """Connected, and answering only after giving up the event loop, as the
    real check does when it asks Redis."""

    async def connected(*_args, **_kwargs):
        await asyncio.sleep(0.01)
        return True

    monkeypatch.setattr(sample_files_controller, "is_service_connected", connected)


@pytest.fixture(autouse=True)
def spool(monkeypatch, tmp_path):
    """An empty spool, for the library's routes and the admission checks both."""
    options = {
        id(found): found
        for route in sample_files_routes._tus_upload_router.routes
        if (found := inspect.getclosurevars(route.endpoint).nonlocals.get("options"))
    }
    assert len(options) == 1, "the generated routes no longer share their options"
    monkeypatch.setattr(next(iter(options.values())), "files_dir", str(tmp_path))
    monkeypatch.setattr(sample_files_routes, "_tus_files_dir", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def disk(monkeypatch, spool):
    """A disk with ``room`` bytes above the floor while the spool is empty.

    What the spool holds is taken off it, as on a real disk, so a chunk that
    lands lowers the free space as it lowers the upload's claim.
    """
    state = {"room": 100}

    def free(_path):
        held = sum(
            entry.stat().st_size
            for entry in os.scandir(spool)
            if entry.is_file() and ".info" not in entry.name
        )
        return FLOOR + state["room"] - held

    monkeypatch.setattr(disk_floor, "free_disk_bytes", free)
    monkeypatch.setattr(disk_floor, "min_free_bytes", lambda: FLOOR)
    return state


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def _create_headers(size: int) -> dict:
    metadata = {
        "filename": "admission.h5",
        "filetype": "application/octet-stream",
        # Reported, so the name need not start with a known instrument.
        "instrument": "admission-tof",
    }
    return {
        **TUS_HEADERS,
        "Upload-Length": str(size),
        "Upload-Metadata": ",".join(f"{k} {_b64(v)}" for k, v in metadata.items()),
    }


async def _create(client, size: int):
    return await client.post(TUS_URL, headers=_create_headers(size))


async def _created(client, size: int) -> str:
    """Create an upload that must be admitted; its id."""
    resp = await _create(client, size)
    assert resp.status_code == 201, resp.text
    return resp.headers["location"].rstrip("/").rsplit("/", 1)[-1]


async def _patch(client, upload_id: str, offset: int, content: bytes):
    return await client.patch(
        f"{TUS_URL}{upload_id}",
        content=content,
        headers={
            **TUS_HEADERS,
            "Upload-Offset": str(offset),
            "Content-Type": "application/offset+octet-stream",
        },
    )


# --- A creation carries no body ------------------------------------------------


async def _chunks(*chunks: bytes):
    for chunk in chunks:
        yield chunk


@pytest.mark.parametrize(
    "size, body",
    [
        pytest.param(1, lambda: b"far more than one byte", id="over-length"),
        pytest.param(8, lambda: b"8 bytes!", id="as-declared"),
        pytest.param(8, lambda: _chunks(b"", b"8 bytes!"), id="chunked"),
    ],
)
@pytest.mark.asyncio
async def test_a_creation_with_a_body_is_refused_and_leaves_nothing(
    editor_client, spool, size, body
):
    resp = await editor_client.post(
        TUS_URL, headers=_create_headers(size), content=body()
    )

    assert resp.status_code == 400, resp.text
    assert "created without a body" in resp.json()["error"]
    assert "location" not in resp.headers
    assert list(spool.iterdir()) == []


@pytest.mark.asyncio
async def test_an_empty_chunked_body_is_no_body(editor_client):
    """What a proxy may make of a creation that has none."""
    resp = await editor_client.post(
        TUS_URL, headers=_create_headers(8), content=_chunks(b"")
    )
    assert "transfer-encoding" in resp.request.headers
    assert resp.status_code == 201, resp.text


# --- The floor counts what admitted uploads have yet to send -------------------


@pytest.mark.asyncio
async def test_an_upload_is_refused_when_those_before_it_claim_the_room(
    editor_client, spool
):
    """Each fits alone; together they would cross the floor."""
    await _created(editor_client, 60)
    before = sorted(spool.iterdir())

    resp = await _create(editor_client, 41)

    assert resp.status_code == 507, resp.text
    assert "held for uploads in progress" in resp.json()["error"]
    assert sorted(spool.iterdir()) == before
    # Exactly the room that is left is still given out.
    await _created(editor_client, 40)


@pytest.mark.asyncio
async def test_a_refusal_speaks_of_uploads_in_progress_only_when_there_are_any(
    editor_client,
):
    resp = await _create(editor_client, 101)
    assert resp.status_code == 507, resp.text
    assert "uploads in progress" not in resp.json()["error"]


@pytest.mark.asyncio
async def test_a_refusal_reads_right_when_more_is_held_than_is_free(
    editor_client, disk
):
    """Something else took the disk after the uploads were admitted: the held
    space is then no part of the free space, and is not said to be."""
    gb = 1024**3
    disk["room"] = 20 * gb
    for _ in range(4):
        await _created(editor_client, 5 * gb)
    disk["room"] = 5 * gb

    resp = await _create(editor_client, gb)

    assert resp.status_code == 507, resp.text
    free = (FLOOR + 5 * gb) / gb
    assert (
        f"{free:.1f} GB free (20.0 GB held for uploads in progress), "
        in resp.json()["error"]
    )


@pytest.mark.asyncio
async def test_uploads_created_at_the_same_time_share_one_room(editor_client):
    """The floor is read after the last check that waits, so a second creation
    sees the first one's claim however the two interleave."""
    answers = await asyncio.gather(*(_create(editor_client, 60) for _ in range(4)))
    assert sorted(resp.status_code for resp in answers) == [201, 507, 507, 507]


@pytest.mark.asyncio
async def test_bytes_that_have_landed_are_not_counted_twice(editor_client):
    """They are off the free space already, so they leave the claim."""
    upload_id = await _created(editor_client, 60)
    resp = await _patch(editor_client, upload_id, 0, b"x" * 50)
    assert resp.status_code == 204, resp.text

    assert (await _create(editor_client, 41)).status_code == 507
    await _created(editor_client, 40)


@pytest.mark.asyncio
async def test_a_negative_length_takes_nothing_from_the_others(editor_client):
    """The library admits one; it must not cancel an honest upload's claim."""
    await _created(editor_client, 60)
    await _created(editor_client, -1000)
    assert (await _create(editor_client, 41)).status_code == 507


@pytest.mark.parametrize("record", ["", "{", "[]", "{}", '{"size": null}'])
@pytest.mark.asyncio
async def test_an_unusable_record_claims_nothing(editor_client, spool, record):
    """It must not fail the uploads that come after it either."""
    upload_id = await _created(editor_client, 60)
    (spool / f"{upload_id}.info").write_text(record)
    await _created(editor_client, 100)


@pytest.mark.asyncio
async def test_a_spool_that_cannot_be_read_refuses_nothing(
    editor_client, monkeypatch, spool
):
    """As with free space that cannot be read."""
    await _created(editor_client, 60)
    monkeypatch.setattr(sample_files_routes, "_tus_files_dir", str(spool / "gone"))
    await _created(editor_client, 100)


# --- What ends a claim ---------------------------------------------------------


@pytest.mark.asyncio
async def test_an_abandoned_upload_stops_counting_when_it_is_swept(
    editor_client, spool
):
    upload_id = await _created(editor_client, 60)
    await _patch(editor_client, upload_id, 0, b"x" * 10)

    def untouched_for(seconds: float) -> None:
        then = time.time() - seconds
        for path in (spool / upload_id, spool / f"{upload_id}.info"):
            os.utime(path, (then, then))

    # Silent for a while is not abandoned: its client may yet resume it.
    untouched_for(sample_files_routes._TUS_PARTIAL_MAX_AGE_S - 3600)
    assert (await _create(editor_client, 100)).status_code == 507

    untouched_for(sample_files_routes._TUS_PARTIAL_MAX_AGE_S + 3600)
    await _created(editor_client, 100)
    assert not (spool / upload_id).exists()


@pytest.mark.asyncio
async def test_a_deleted_upload_stops_counting(editor_client):
    """As the SDK deletes the upload it gives up on."""
    upload_id = await _created(editor_client, 60)
    resp = await editor_client.delete(f"{TUS_URL}{upload_id}", headers=TUS_HEADERS)
    assert resp.status_code == 204, resp.text
    await _created(editor_client, 100)


@pytest.mark.asyncio
async def test_a_completed_upload_stops_counting(
    editor_client, monkeypatch, disk, spool
):
    """Its record outlives it in the spool; its claim does not."""
    processed = AsyncMock()
    monkeypatch.setattr(sample_files_routes, "upload_sample_file", processed)
    upload_id = await _created(editor_client, 60)
    resp = await _patch(editor_client, upload_id, 0, b"x" * 60)
    assert resp.status_code == 204, resp.text
    processed.assert_awaited_once()

    # Processed and filed elsewhere.
    os.remove(processed.await_args.args[0])
    assert (spool / f"{upload_id}.info").exists()
    await _created(editor_client, 100)
