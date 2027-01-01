"""
Integration tests: a resumable upload without a file name or type is refused
when it is created.

tuspyserver takes any metadata at creation and insists on a file name and a
file type only on HEAD, which a resuming client calls next. An upload missing
either was accepted, then refused at that step, and left a stranded partial in
the spool and an error report behind, one per file. The server now turns it
away at creation with a 400 that names the missing field, before anything is
written. These tests follow that through the real routes: the refusal, what it
says, that the spool holds nothing of the refused upload, and that both of the
keys the library takes for each field still let an upload in and through to
processing once its last byte has arrived.

The last test pins the library's own rule, so that a tuspyserver upgrade that
drops it shows here rather than as a check guarding nothing.
"""

import base64
import json
import logging
import os
from unittest.mock import AsyncMock

import pytest
from test_utils import gen_test_id

from mascope_backend.api.controllers.sample.files import sample_files_controller
from mascope_backend.api.lib import disk_floor
from mascope_backend.api.routes.sample.files import sample_files_routes


TUS_URL = "/api/sample/files/upload/tus/"
TUS_HEADERS = {"Tus-Resumable": "1.0.0"}


@pytest.fixture(autouse=True)
def _every_other_check_passes(monkeypatch):
    """A connected converter and no disk floor, so a refusal is the metadata's."""
    monkeypatch.setattr(
        sample_files_controller, "is_service_connected", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(disk_floor, "min_free_bytes", lambda: 0)


@pytest.fixture
def filename() -> str:
    """A name of this test's own, to find its upload in the shared spool by."""
    return f"required-metadata-{gen_test_id(12)}.h5"


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def _create_headers(**metadata: str) -> dict:
    """Creation headers whose Upload-Metadata carries exactly ``metadata``.

    An empty value is sent as a bare key, as the tus protocol writes one.
    """
    return {
        **TUS_HEADERS,
        "Upload-Length": "8",
        "Upload-Metadata": ",".join(
            f"{key} {_b64(value)}" if value else key for key, value in metadata.items()
        ),
    }


def _spooled(filename: str) -> list[str]:
    """The spool's entries whose upload record names ``filename``.

    The spool is shared by every backend run on the machine, so an upload is
    found by the name it was created under, not by counting entries.
    """
    found = []
    for entry in os.scandir(sample_files_routes._tus_files_dir):
        if not entry.name.endswith(".info"):
            continue
        try:
            with open(entry.path) as info:
                record = json.load(info)
        except (OSError, ValueError):
            continue  # another run's upload, mid-write or already removed
        if filename in (record.get("metadata") or {}).values():
            found.append(entry.name)
    return found


def _upload_id(resp) -> str:
    return resp.headers["location"].rstrip("/").rsplit("/", 1)[-1]


@pytest.mark.parametrize(
    "metadata, said",
    [
        pytest.param(
            {"filename": "{name}", "timezone": "Europe/Helsinki"},
            "the file type ('filetype')",
            id="no-type",
        ),
        pytest.param(
            {"filename": "{name}", "filetype": ""},
            "the file type ('filetype')",
            id="empty-type",
        ),
        pytest.param(
            {"filetype": "application/octet-stream", "source_filename": "{name}"},
            "the file name ('filename')",
            id="no-name",
        ),
        pytest.param(
            {"source_filename": "{name}"},
            "the file name ('filename') and the file type ('filetype')",
            id="neither",
        ),
    ],
)
@pytest.mark.asyncio
async def test_an_upload_missing_a_field_is_refused_and_leaves_nothing(
    editor_client, filename, metadata, said
):
    metadata = {key: value.format(name=filename) for key, value in metadata.items()}

    resp = await editor_client.post(TUS_URL, headers=_create_headers(**metadata))

    assert resp.status_code == 400, resp.text
    # The app's error body says it as "<context>. <detail>".
    assert resp.json()["error"] == (
        f"Bad request. Upload-Metadata must carry {said}. "
        "mascope-sdk's upload sends both."
    )
    assert "location" not in resp.headers
    assert _spooled(filename) == []


@pytest.mark.parametrize(
    "name_key, type_key",
    [
        pytest.param("filename", "filetype", id="sdk-keys"),
        pytest.param("name", "type", id="library-alternatives"),
    ],
)
@pytest.mark.asyncio
async def test_an_upload_with_both_fields_is_created(
    editor_client, filename, name_key, type_key
):
    """Under either key the library takes. This repository's clients all send
    ``filename`` and ``filetype``; another tus client may send only ``name``
    and ``type``."""
    resp = await editor_client.post(
        TUS_URL,
        headers=_create_headers(
            **{name_key: filename, type_key: "application/octet-stream"}
        ),
    )
    assert resp.status_code == 201, resp.text
    upload_id = _upload_id(resp)
    try:
        assert _spooled(filename) == [f"{upload_id}.info"]
        head = await editor_client.head(f"{TUS_URL}{upload_id}", headers=TUS_HEADERS)
        assert head.status_code == 200, head.text
    finally:
        await editor_client.delete(f"{TUS_URL}{upload_id}", headers=TUS_HEADERS)


@pytest.mark.parametrize(
    "names",
    [
        pytest.param({"filename": "{name}"}, id="filename"),
        pytest.param({"name": "{name}"}, id="name"),
        pytest.param({"filename": "", "name": "{name}"}, id="empty-filename"),
        pytest.param({"filename": "{name}", "name": "other.h5"}, id="both"),
    ],
)
@pytest.mark.asyncio
async def test_a_completed_upload_is_processed_under_its_name(
    editor_client, filename, monkeypatch, names
):
    """Through the final PATCH, where the completion handler reads the name: an
    upload let in under ``name`` alone must not be lost once it has arrived."""
    processed = AsyncMock()
    monkeypatch.setattr(sample_files_routes, "upload_sample_file", processed)
    metadata = {key: value.format(name=filename) for key, value in names.items()}

    resp = await editor_client.post(
        TUS_URL,
        headers=_create_headers(
            **metadata,
            type="application/octet-stream",
            # Reported, so the name need not start with an instrument the
            # server already has.
            instrument="reqmeta-tof",
        ),
    )
    assert resp.status_code == 201, resp.text
    upload_id = _upload_id(resp)
    stored = None
    try:
        patch = await editor_client.patch(
            f"{TUS_URL}{upload_id}",
            headers={
                **TUS_HEADERS,
                "Upload-Offset": "0",
                "Content-Type": "application/offset+octet-stream",
            },
            content=b"8 bytes!",
        )
        assert patch.status_code == 204, patch.text
        processed.assert_awaited_once()
        stored = processed.await_args.args[0]
        assert os.path.basename(stored).endswith(filename)
        assert processed.await_args.kwargs["source_filename"] == filename
        with open(stored, "rb") as file:
            assert file.read() == b"8 bytes!"
    finally:
        if stored and os.path.exists(stored):
            os.remove(stored)
        await editor_client.delete(f"{TUS_URL}{upload_id}", headers=TUS_HEADERS)


@pytest.mark.asyncio
async def test_the_library_refuses_such_an_upload_only_at_head(
    editor_client, filename, monkeypatch, caplog
):
    """What the check at creation stands in for, in the pinned tuspyserver:
    without it the upload is created, and HEAD refuses it with 400 and logs an
    error carrying the upload's id, the report that reached error monitoring
    once per file."""
    monkeypatch.setattr(
        sample_files_routes, "_reject_incomplete_metadata", lambda metadata: None
    )

    resp = await editor_client.post(TUS_URL, headers=_create_headers(filename=filename))
    assert resp.status_code == 201, resp.text
    upload_id = _upload_id(resp)
    try:
        assert _spooled(filename) == [f"{upload_id}.info"]
        head = await editor_client.head(f"{TUS_URL}{upload_id}", headers=TUS_HEADERS)
        assert head.status_code == 400
        assert any(
            record.levelno == logging.ERROR
            and upload_id in record.getMessage()
            and "missing required field: filetype" in record.getMessage()
            for record in caplog.records
        )
    finally:
        await editor_client.delete(f"{TUS_URL}{upload_id}", headers=TUS_HEADERS)
