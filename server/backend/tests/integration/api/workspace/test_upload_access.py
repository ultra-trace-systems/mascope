"""
Tests: who may upload a raw file, asked when the upload is created.

An instrument with a workspace takes editor in it; a new one takes the global
editor role, since its first file creates the workspace and makes the uploader
its owner. A refusal comes before any byte is sent and leaves nothing in the
spool. The completion asks again.

Fixtures used:
- ``acquisitions_workspace``, the ``test-orbion`` instrument workspace, with
  ``acq_editor_user`` and ``acq_guest_user`` as members; the standard test
  users are not
"""

import base64
import inspect
from datetime import datetime, timezone
from random import randrange
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, update

from mascope_backend.api.controllers.sample.files import sample_files_controller
from mascope_backend.api.lib import disk_floor
from mascope_backend.api.new.auth.exceptions import ForbiddenAccessException
from mascope_backend.api.new.workspaces.dependencies import (
    check_instrument_workspace_access,
)
from mascope_backend.api.routes.sample.files import sample_files_routes
from mascope_backend.app.fast import fast
from mascope_backend.db import AgentDevice, User, WorkspaceMember
from mascope_backend.db.id import gen_id


TUS_URL = "/api/sample/files/upload/tus/"
TUS_HEADERS = {"Tus-Resumable": "1.0.0"}
KNOWN = "test-orbion"
BODY = b"8 bytes!"


@pytest.fixture(autouse=True)
def spool(monkeypatch, tmp_path):
    """An empty spool of the test's own, a converter and room on the disk."""
    options = {
        id(found): found
        for route in sample_files_routes._tus_upload_router.routes
        if (found := inspect.getclosurevars(route.endpoint).nonlocals.get("options"))
    }
    assert len(options) == 1, "the generated routes no longer share their options"
    monkeypatch.setattr(next(iter(options.values())), "files_dir", str(tmp_path))
    monkeypatch.setattr(sample_files_routes, "_tus_files_dir", str(tmp_path))
    monkeypatch.setattr(disk_floor, "min_free_bytes", lambda: 0)
    monkeypatch.setattr(
        sample_files_controller, "is_service_connected", AsyncMock(return_value=True)
    )
    return tmp_path


@pytest.fixture
def processed(monkeypatch):
    """What the completion hands on, in place of processing it."""
    handed_on = AsyncMock()
    monkeypatch.setattr(sample_files_routes, "upload_sample_file", handed_on)
    return handed_on


@pytest.fixture
def new_instrument():
    return f"new-orbi-{gen_id(6)}"


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


async def _create(client, filename: str, instrument: str | None = None):
    metadata = {"filename": filename, "filetype": "application/octet-stream"}
    if instrument is not None:
        metadata["instrument"] = instrument
    return await client.post(
        TUS_URL,
        headers={
            **TUS_HEADERS,
            "Upload-Length": str(len(BODY)),
            "Upload-Metadata": ",".join(f"{k} {_b64(v)}" for k, v in metadata.items()),
        },
    )


async def _send(client, created):
    return await client.patch(
        f"{TUS_URL}{created.headers['location'].rstrip('/').rsplit('/', 1)[-1]}",
        content=BODY,
        headers={
            **TUS_HEADERS,
            "Upload-Offset": "0",
            "Content-Type": "application/offset+octet-stream",
        },
    )


def _assert_refused(resp, spool):
    assert resp.status_code == 403, resp.text
    assert "needs the editor role in its workspace" in resp.json()["error"]
    assert list(spool.iterdir()) == []


# --- A new instrument ----------------------------------------------------------


@pytest.mark.parametrize("reports", [True, False], ids=["reported", "by-name"])
@pytest.mark.asyncio
async def test_a_guest_cannot_add_an_instrument(
    guest_client, spool, new_instrument, reports
):
    filename = "run_1.raw" if reports else f"{new_instrument}_run_1.raw"
    resp = await _create(guest_client, filename, new_instrument if reports else None)
    _assert_refused(resp, spool)


@pytest.mark.asyncio
async def test_a_guest_editing_one_instrument_cannot_add_another(
    guest_client, async_session_factory, test_users, acquisitions_workspace, spool
):
    """A role in one instrument's workspace says nothing of a new one."""
    async with async_session_factory() as session:
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=acquisitions_workspace,
                user_id=test_users["guest"].id,
                workspace_role="editor",
                granted_at=datetime.now(timezone.utc),
                granted_by=test_users["guest"].id,
            )
        )
        await session.commit()
    try:
        _assert_refused(
            await _create(guest_client, "run_1.raw", f"new-{gen_id(6)}"), spool
        )
        allowed = await _create(guest_client, "run_1.raw", KNOWN)
        assert allowed.status_code == 201, allowed.text
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == acquisitions_workspace,
                    WorkspaceMember.user_id == test_users["guest"].id,
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_a_global_editor_adds_an_instrument(
    editor_client, processed, new_instrument
):
    created = await _create(editor_client, "run_1.raw", new_instrument)
    assert created.status_code == 201, created.text
    sent = await _send(editor_client, created)
    assert sent.status_code == 204, sent.text
    assert processed.await_args.args[0].endswith(f"/{new_instrument}_run_1.raw")


@pytest.mark.asyncio
async def test_a_guest_cannot_add_an_instrument_by_the_other_upload_route(
    guest_client, new_instrument
):
    resp = await guest_client.post(
        "/api/sample/files/upload",
        files={"files": (f"{new_instrument}_run_1.raw", BODY)},
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_a_guest_cannot_add_an_instrument_by_recording_a_file(
    guest_client, new_instrument
):
    now = datetime.now(timezone.utc).isoformat()
    resp = await guest_client.post(
        "/api/sample/files",
        json={
            "filename": f"{new_instrument}_run_1",
            "instrument": new_instrument,
            "datetime": now,
            "datetime_utc": now,
            "length": 60.0,
            "range": [50.0, 500.0],
            "polarity": "-",
            "tic": 1.0,
        },
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_an_account_with_no_global_role_cannot_add_an_instrument(
    test_users, new_instrument
):
    account = User(id=test_users["guest"].id, role_id=None, is_superuser=False)
    with pytest.raises(ForbiddenAccessException):
        await check_instrument_workspace_access(
            new_instrument, account, "editor", allow_new=True
        )


# --- An instrument with a workspace --------------------------------------------


@pytest.mark.parametrize("who", ["outsider", "guest of it", "global editor"])
@pytest.mark.asyncio
async def test_no_editor_of_the_instrument_is_refused(
    guest_client, acq_guest_client, editor_client, acquisitions_workspace, spool, who
):
    """A global editor's role is no role in the instrument's workspace."""
    client = {
        "outsider": guest_client,
        "guest of it": acq_guest_client,
        "global editor": editor_client,
    }[who]
    _assert_refused(await _create(client, "run_1.raw", KNOWN), spool)


@pytest.mark.asyncio
async def test_an_editor_of_the_instrument_uploads_to_it(acq_editor_client, processed):
    created = await _create(acq_editor_client, "run_1.raw", KNOWN)
    assert created.status_code == 201, created.text
    sent = await _send(acq_editor_client, created)
    assert sent.status_code == 204, sent.text
    processed.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_role_lost_while_sending_is_refused_at_completion(
    acq_editor_client,
    acq_editor_user,
    acquisitions_workspace,
    async_session_factory,
    processed,
):
    async def set_role(role):
        async with async_session_factory() as session:
            await session.execute(
                update(WorkspaceMember)
                .where(
                    WorkspaceMember.workspace_id == acquisitions_workspace,
                    WorkspaceMember.user_id == acq_editor_user.id,
                )
                .values(workspace_role=role)
            )
            await session.commit()

    created = await _create(acq_editor_client, "run_1.raw", KNOWN)
    assert created.status_code == 201, created.text
    await set_role("guest")
    try:
        sent = await _send(acq_editor_client, created)
    finally:
        await set_role("editor")
    assert sent.status_code == 403, sent.text
    processed.assert_not_awaited()


# --- What the name and the file say --------------------------------------------


@pytest.mark.asyncio
async def test_a_name_that_places_no_instrument_is_refused_at_creation(
    editor_client, spool
):
    # Digits, not letters: "ambient" ends in a t, so a random "of" after it says
    # "tof", and the server takes a name that says its own class.
    resp = await _create(editor_client, f"ambient{randrange(10**6):06d}_1.raw")
    assert resp.status_code == 400, resp.text
    assert "Cannot tell what instrument" in resp.json()["error"]
    assert list(spool.iterdir()) == []


@pytest.mark.asyncio
async def test_a_name_no_instrument_can_have_is_said_to_be_one(guest_client, spool):
    """Whoever sends it: no role would let it in."""
    resp = await _create(guest_client, "bad name_1.raw")
    assert resp.status_code == 400, resp.text
    assert "Invalid instrument name 'bad name'" in resp.json()["error"]
    assert list(spool.iterdir()) == []


@pytest.mark.asyncio
async def test_a_file_of_the_other_class_is_refused_at_creation(
    acq_editor_client, guest_client, acquisitions_workspace, monkeypatch, spool
):
    """And its class is told only to an account that may upload to it."""
    monkeypatch.setattr(
        sample_files_routes, "recorded_instrument_type", AsyncMock(return_value="tof")
    )
    resp = await _create(acq_editor_client, "run_1.raw", KNOWN)
    assert resp.status_code == 400, resp.text
    assert "is a tof instrument" in resp.json()["error"]
    assert list(spool.iterdir()) == []

    _assert_refused(await _create(guest_client, "run_1.raw", KNOWN), spool)


# --- A paired agent ------------------------------------------------------------


@pytest_asyncio.fixture
async def agent_client(provision_device, acq_editor_user, async_session_factory):
    """A file agent an editor of the instrument paired."""
    device_id, machine, token = await provision_device(
        acq_editor_user.id, machine_name="ORBI-UPLOAD-ACCESS"
    )
    async with AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}", "X-Service-Name": "file-agent"},
    ) as client:
        yield client
    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.id == machine.id))
        await session.execute(
            delete(AgentDevice).where(AgentDevice.device_id == device_id)
        )
        await session.commit()


@pytest.mark.parametrize("known", [True, False], ids=["known", "new"])
@pytest.mark.asyncio
async def test_a_paired_agent_uploads(agent_client, processed, new_instrument, known):
    instrument = KNOWN if known else new_instrument
    created = await _create(agent_client, "run_1.raw", instrument)
    assert created.status_code == 201, created.text
    sent = await _send(agent_client, created)
    assert sent.status_code == 204, sent.text
    processed.assert_awaited_once()
