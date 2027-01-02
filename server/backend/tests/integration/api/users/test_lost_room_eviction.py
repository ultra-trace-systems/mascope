"""
Integration tests: a live socket leaves the rooms its user loses access to, and
is held to its own room while its account owes a second-factor enrolment.

Subscribe asks the workspace ACL before it lets a socket into a room. These
tests subscribe a socket through the real handler and the real ACL, then take
the access away through the API (or arm the enrolment policy), emit a record
event to the room as the app does, and look at what the socket received.

The Socket.IO server is a stand-in that keeps each socket's rooms and delivers
an emit to the sockets in the room, as the Redis manager does across workers.
Redis is this package's in-memory stub.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import delete, select, update

from mascope_backend.api.controllers.dataset.acquisition import (
    service as acquisition_service,
)
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.mfa import policy
from mascope_backend.api.new.auth.mfa import service as mfa_service
from mascope_backend.api.new.users.mfa.service import reset_user_mfa
from mascope_backend.app.fast import fast
from mascope_backend.db import (
    Dataset,
    SampleBatch,
    User,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id
from mascope_backend.socket import eviction
from mascope_backend.socket.auth.service import authenticate_socket_connection
from mascope_backend.socket.events.handlers.default.connection import connect
from mascope_backend.socket.events.handlers.default.subscription import subscribe
from mascope_backend.socket.eviction import (
    evict_ended_sessions,
    evict_held_socket,
    evict_lost_rooms,
    stop_sign_out_retries,
)
from mascope_backend.socket.records.service import (
    emit_record_reload,
    emit_record_updated,
)
from mascope_backend.socket.signed_in import SIGNED_IN_ROOM
from mascope_backend.socket.storage import (
    get_session_user,
    room_tracker,
    stop_session_renewal,
    stop_worker_heartbeat,
)
from mascope_backend.socket.storage import sessions as session_store
from mascope_backend.socket.storage.config import storage_config


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
INSTRUMENT = "lost-room-instrument"
ACL = "mascope_backend.api.new.workspaces.dependencies.user_can_subscribe_to_room"


class FakeSio:
    """Keeps each socket's rooms and delivers an emit to the sockets in one."""

    def __init__(self):
        self.held: dict[str, set[str]] = {}
        self.received: list[tuple[str, str, str]] = []

    async def enter_room(self, sid, room, namespace="/"):
        self.held.setdefault(sid, set()).add(room)

    async def leave_room(self, sid, room, namespace="/"):
        self.held.get(sid, set()).discard(room)

    async def emit(self, event, payload=None, room=None, skip_sid=None, namespace="/"):
        for sid, rooms in self.held.items():
            if (room in rooms or room == sid) and sid != skip_sid:
                self.received.append((sid, event, room))

    def rooms(self, sid, namespace="/"):
        return [sid, *self.held.get(sid, ())]


@pytest.fixture
def sio():
    server = FakeSio()
    base = "mascope_backend.socket"
    with (
        patch(f"{base}.events.handlers.default.subscription.sio", server),
        patch(f"{base}.eviction.sio", server),
        patch(f"{base}.signed_in.sio", server),
        patch(f"{base}.records.service.sio", server),
    ):
        yield server


@pytest_asyncio.fixture(autouse=True)
async def stop_background_tasks():
    yield
    for sid in list(session_store._renewal_tasks):
        await stop_session_renewal(sid)
    await stop_worker_heartbeat()
    eviction._retries.clear()
    await stop_sign_out_retries()


@pytest_asyncio.fixture
async def world(async_session_factory, roles):
    """
    Two accounts in a source workspace, one of them in the target too.

    ``leaver`` is an editor of the source alone; ``stayer`` of both. The
    source holds a dataset with a batch, and another dataset that stays.
    """
    ids = SimpleNamespace(
        source=gen_id(),
        target=gen_id(),
        dataset=gen_id(),
        batch=gen_id(),
        other_dataset=gen_id(),
    )
    async with async_session_factory() as session:
        for name in ("leaver", "stayer"):
            user = User(
                email=f"{name}-{gen_id()}@test.com",
                username=f"{name}_{gen_id()}",
                hashed_password="123456",
                is_active=True,
                is_verified=False,
                role_id=roles["editor"].role_id,
            )
            session.add(user)
            setattr(ids, name, user)
        for workspace_id in (ids.source, ids.target):
            session.add(
                Workspace(
                    workspace_id=workspace_id,
                    workspace_name=f"Lost rooms {workspace_id}",
                    workspace_status="active",
                    workspace_utc_created=_NOW,
                    workspace_utc_modified=_NOW,
                )
            )
        await session.flush()
        for user, workspace_id in (
            (ids.leaver, ids.source),
            (ids.stayer, ids.source),
            (ids.stayer, ids.target),
        ):
            session.add(
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=workspace_id,
                    user_id=user.id,
                    workspace_role="editor",
                    granted_at=_NOW,
                )
            )
        for dataset_id in (ids.dataset, ids.other_dataset):
            session.add(
                Dataset(
                    dataset_id=dataset_id,
                    workspace_id=ids.source,
                    dataset_name=f"Lost rooms {dataset_id}",
                    dataset_type="ANALYSIS",
                    dataset_utc_created=_NOW,
                    dataset_utc_modified=_NOW,
                    locked=0,
                )
            )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=ids.batch,
                dataset_id=ids.dataset,
                sample_batch_name="Lost rooms",
                sample_batch_type="ANALYSIS",
                sample_batch_utc_created=_NOW,
                sample_batch_utc_modified=_NOW,
                locked=0,
            )
        )
        await session.commit()
        await session.refresh(ids.leaver)
        await session.refresh(ids.stayer)

    yield ids

    async with async_session_factory() as session:
        await session.execute(
            delete(Workspace).where(
                Workspace.workspace_id.in_([ids.source, ids.target])
            )
        )
        await session.execute(
            delete(User).where(User.id.in_([ids.leaver.id, ids.stayer.id]))
        )
        await session.commit()


@pytest_asyncio.fixture
async def instrument_workspace(async_session_factory):
    """An instrument's system workspace, with no members."""
    workspace_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=workspace_id,
                workspace_name=f"Acquisitions {INSTRUMENT}",
                workspace_status="active",
                is_system=True,
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        await session.commit()
    yield workspace_id
    async with async_session_factory() as session:
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace_id)
        )
        await session.commit()


def _token(user: User) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(user.id),
            "aud": auth_settings.JWT_AUDIENCE,
            "exp": now + timedelta(days=1),
            "iat": now,
        },
        auth_settings.JWT_SECRET_KEY,
        algorithm=auth_settings.JWT_ALGORITHM,
    )


@asynccontextmanager
async def _client(user: User):
    async with AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: _token(user)},
    ) as client:
        yield client


async def _open_socket(sio, sid: str, user: User, *rooms: str) -> None:
    """Connect a web socket and subscribe it, checking every room let it in."""
    cookie = f"{auth_settings.COOKIE_NAME}={_token(user)}"
    assert await connect(sid, {"HTTP_COOKIE": cookie})
    for room in (*rooms, f"user-{user.id}"):
        await subscribe(sid, room)
    assert sio.held[sid] == {*rooms, f"user-{user.id}", SIGNED_IN_ROOM}


async def _join(async_session_factory, user: User, workspace_id: str) -> None:
    async with async_session_factory() as session:
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=workspace_id,
                user_id=user.id,
                workspace_role="guest",
                granted_at=_NOW,
            )
        )
        await session.commit()


async def _hears(sio, room: str) -> set[str]:
    """The sockets that receive a record event emitted to ``room`` now."""
    sio.received.clear()
    await emit_record_updated(
        record_type="batch", record_id=room, record={"id": room}, room=room
    )
    return {sid for sid, _, _ in sio.received}


async def _update_user(async_session_factory, user: User, **values) -> None:
    async with async_session_factory() as session:
        await session.execute(update(User).where(User.id == user.id).values(**values))
        await session.commit()


# --- Access to a room is lost ---


@pytest.mark.asyncio
async def test_a_removed_member_hears_no_more_of_the_workspace(
    owner_client, world, sio
):
    rooms = (world.batch, world.dataset, world.source)
    await _open_socket(sio, "left-a", world.leaver, *rooms)
    await _open_socket(sio, "left-b", world.leaver, world.batch)
    await _open_socket(sio, "stays", world.stayer, *rooms)
    assert await _hears(sio, world.batch) == {"left-a", "left-b", "stays"}
    sio.received.clear()

    resp = await owner_client.delete(
        f"/api/workspaces/{world.source}/members/{world.leaver.id}"
    )
    assert resp.status_code == 200, resp.text

    # The removal's own reload reached the workspace's room without them, and
    # their tabs on their own.
    own_room = f"user-{world.leaver.id}"
    assert [got for got in sio.received if got[0] == "left-a"] == [
        ("left-a", "workspace_reload", own_room)
    ]
    for room in rooms:
        assert await _hears(sio, room) == {"stays"}
    assert await _hears(sio, own_room) == {"left-a", "left-b"}
    for sid in ("left-a", "left-b"):
        assert sio.held[sid] == {own_room, SIGNED_IN_ROOM}
        assert await room_tracker.socket_rooms(sid) == {own_room, SIGNED_IN_ROOM}
    # Notification routing no longer counts them as in the room.
    assert not await room_tracker.is_in_room(world.leaver.id, world.batch)
    assert await room_tracker.is_in_room(world.stayer.id, world.batch)


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_by", ["removal", "deletion"])
async def test_a_lost_instrument_reloads_the_member_s_instrument_list(
    owner_client, world, sio, instrument_workspace, async_session_factory, lost_by
):
    """
    A tab asks for an instrument's room when its list of readable instruments
    changes, so it has to hear of the loss to ask again once access is back.
    """
    await _join(async_session_factory, world.leaver, instrument_workspace)
    await _open_socket(sio, "sid-a", world.leaver, INSTRUMENT)
    await _open_socket(sio, "other", world.stayer, world.batch)

    path = f"/api/workspaces/{instrument_workspace}"
    if lost_by == "removal":
        path += f"/members/{world.leaver.id}"
    resp = await owner_client.delete(path)
    assert resp.status_code == 200, resp.text

    reloads = [got for got in sio.received if got[1] == "instrument_reload"]
    assert reloads == [("sid-a", "instrument_reload", f"user-{world.leaver.id}")]
    assert await _hears(sio, INSTRUMENT) == set()


@pytest.mark.asyncio
async def test_a_role_change_puts_the_member_s_rooms_to_the_check(
    owner_client, world, sio
):
    """Every workspace role reads, so the ACL is made to refuse the new one."""
    await _open_socket(sio, "sid-a", world.leaver, world.batch, world.dataset)

    async def refuses_the_batch(room, user):
        return room != world.batch

    with patch(ACL, refuses_the_batch):
        resp = await owner_client.patch(
            f"/api/workspaces/{world.source}/members/{world.leaver.id}",
            json={"workspace_role": "guest"},
        )
    assert resp.status_code == 200, resp.text

    assert await _hears(sio, world.batch) == set()
    assert await _hears(sio, world.dataset) == {"sid-a"}


@pytest.mark.asyncio
async def test_a_member_made_guest_keeps_the_rooms_a_guest_reads(
    owner_client, world, sio
):
    await _open_socket(sio, "sid-a", world.leaver, world.batch)

    resp = await owner_client.patch(
        f"/api/workspaces/{world.source}/members/{world.leaver.id}",
        json={"workspace_role": "guest"},
    )
    assert resp.status_code == 200, resp.text

    assert await _hears(sio, world.batch) == {"sid-a"}


@pytest.mark.asyncio
async def test_a_deleted_workspace_s_rooms_are_left(owner_client, world, sio):
    await _open_socket(sio, "sid-a", world.leaver, world.batch, world.source)
    await _open_socket(sio, "sid-b", world.stayer, world.batch, world.target)

    resp = await owner_client.delete(f"/api/workspaces/{world.source}")
    assert resp.status_code == 200, resp.text

    # No instrument's workspace, so no tab reads its instruments again.
    assert "instrument_reload" not in {event for _, event, _ in sio.received}
    assert await _hears(sio, world.batch) == set()
    assert await _hears(sio, world.source) == set()
    assert await _hears(sio, world.target) == {"sid-b"}


@pytest.mark.asyncio
async def test_a_cleaned_up_instrument_workspace_s_rooms_are_left(
    world, sio, instrument_workspace, async_session_factory, monkeypatch
):
    """The cleanup of empty instrument workspaces is a delete like any other."""
    await _join(async_session_factory, world.leaver, instrument_workspace)
    async with async_session_factory() as session:
        session.add(
            Dataset(
                dataset_id=gen_id(),
                workspace_id=instrument_workspace,
                dataset_name="2026",
                dataset_type="ACQUISITION",
                instrument=INSTRUMENT,
            )
        )
        await session.commit()
        others = await session.scalars(
            select(Dataset.instrument).where(
                Dataset.instrument.is_not(None), Dataset.instrument != INSTRUMENT
            )
        )
        present = {"data": [{"instrument": instrument} for instrument in others]}
    monkeypatch.setattr(
        acquisition_service, "get_instruments", AsyncMock(return_value=present)
    )
    await _open_socket(sio, "sid-a", world.leaver, world.batch, instrument_workspace)

    await acquisition_service.delete_acquisition_datasets()

    assert await _hears(sio, instrument_workspace) == set()
    assert await _hears(sio, world.batch) == {"sid-a"}


@pytest.mark.asyncio
async def test_a_moved_dataset_s_rooms_go_with_the_access(owner_client, world, sio):
    rooms = (world.batch, world.dataset, world.other_dataset)
    await _open_socket(sio, "source-only", world.leaver, *rooms)
    await _open_socket(sio, "both", world.stayer, *rooms)

    resp = await owner_client.post(
        f"/api/workspaces/{world.source}/datasets/{world.dataset}/move",
        json={"target_workspace_id": world.target},
    )
    assert resp.status_code == 200, resp.text

    assert await _hears(sio, world.batch) == {"both"}
    assert await _hears(sio, world.dataset) == {"both"}
    # What did not move is still the source's.
    assert await _hears(sio, world.other_dataset) == {"source-only", "both"}


@pytest.mark.asyncio
async def test_a_lowered_global_role_leaves_the_instrument_s_room(
    owner_client, world, sio, roles, instrument_workspace, async_session_factory
):
    """An admin reads every instrument; an editor the ones they are a member of."""
    await _update_user(
        async_session_factory, world.leaver, role_id=roles["admin"].role_id
    )
    await _open_socket(sio, "sid-a", world.leaver, INSTRUMENT, world.batch)

    resp = await owner_client.patch(
        f"/api/users/owner/{world.leaver.id}",
        json={"role_id": roles["editor"].role_id},
    )
    assert resp.status_code == 200, resp.text

    # Its tab reads again what it may list, to ask for the rooms once more
    # when the role is raised.
    own_room = f"user-{world.leaver.id}"
    for event in ("workspace_reload", "instrument_reload"):
        assert ("sid-a", event, own_room) in sio.received
    assert await _hears(sio, INSTRUMENT) == set()
    assert await _hears(sio, world.batch) == {"sid-a"}


@pytest.mark.asyncio
async def test_an_account_that_is_gone_keeps_no_room(world, sio, async_session_factory):
    await _open_socket(sio, "sid-a", world.leaver, world.batch)
    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.id == world.leaver.id))
        await session.commit()

    assert await evict_lost_rooms([world.leaver.id]) == 1
    # Its own room stays, where its tab hears that the account is gone.
    assert sio.held["sid-a"] == {f"user-{world.leaver.id}", SIGNED_IN_ROOM}


@pytest.mark.asyncio
@pytest.mark.parametrize("cut_off_at", ["sid lookup", "leaving the record"])
async def test_a_check_redis_cut_off_is_made_again(
    world, sio, async_session_factory, monkeypatch, cut_off_at
):
    monkeypatch.setattr(storage_config, "sign_out_retry_interval", 0.01)
    await _open_socket(sio, "sid-a", world.leaver, world.batch, world.source)
    async with async_session_factory() as session:
        await session.execute(
            delete(WorkspaceMember).where(WorkspaceMember.user_id == world.leaver.id)
        )
        await session.commit()

    refused = RedisConnectionError("Connection refused.")
    if cut_off_at == "sid lookup":
        broken = patch.object(
            eviction, "get_user_socket_sids", AsyncMock(side_effect=refused)
        )
    else:
        broken = patch.object(
            room_tracker, "leave_socket", AsyncMock(side_effect=refused)
        )
    with broken:
        assert await evict_lost_rooms([world.leaver.id]) == 0

    deadline = time.monotonic() + 2
    while eviction._retries:
        assert time.monotonic() < deadline, "the check was not made again"
        await asyncio.sleep(0.01)
    own_room = f"user-{world.leaver.id}"
    assert sio.held["sid-a"] == {own_room, SIGNED_IN_ROOM}
    assert await room_tracker.socket_rooms("sid-a") == {own_room, SIGNED_IN_ROOM}


# --- The account owes a second-factor enrolment ---


@pytest.fixture
def editors_owe_a_factor(monkeypatch, roles):
    monkeypatch.setattr(policy, "REQUIRED_LEVEL", roles["editor"].role_id)


@pytest.mark.asyncio
async def test_a_web_socket_owing_an_enrolment_is_held_to_its_own_room(
    world, sio, editors_owe_a_factor
):
    cookie = f"{auth_settings.COOKIE_NAME}={_token(world.leaver)}"
    assert await connect("sid-a", {"HTTP_COOKIE": cookie})
    await subscribe("sid-a", world.batch)
    await subscribe("sid-a", f"user-{world.leaver.id}")

    assert sio.held["sid-a"] == {f"user-{world.leaver.id}"}


@pytest.mark.asyncio
async def test_a_role_below_the_policy_is_not_held(world, sio, monkeypatch, roles):
    monkeypatch.setattr(policy, "REQUIRED_LEVEL", roles["admin"].role_id)
    await _open_socket(sio, "sid-a", world.leaver, world.batch)


@pytest.mark.asyncio
async def test_an_enrolled_account_is_not_held(
    world, sio, editors_owe_a_factor, async_session_factory
):
    await _update_user(async_session_factory, world.leaver, mfa_enabled=True)
    await _open_socket(sio, "sid-a", world.leaver, world.batch)


@pytest.mark.asyncio
async def test_a_token_authenticated_socket_is_not_held(
    world, sio, editors_owe_a_factor
):
    """An agent's socket has no screen to enrol on, as over REST."""
    with patch(
        "mascope_backend.socket.auth.service.validate_service_access_token",
        AsyncMock(return_value=world.leaver),
    ):
        await authenticate_socket_connection(
            "agent", "token", "editor", service_name="tof-agent"
        )
    await sio.enter_room("agent", "agent-room", namespace="/tof-agent")
    await evict_ended_sessions(world.leaver.id)

    session = await get_session_user("agent", namespace="/tof-agent")
    assert session["user_id"] == world.leaver.id
    assert sio.held["agent"] == {"agent-room"}


@pytest.mark.asyncio
async def test_the_renewal_evicts_a_socket_that_came_to_owe_an_enrolment(
    world, sio, monkeypatch, roles
):
    """A factor cleared on the host tells no worker; the hourly check finds it."""
    await _open_socket(sio, "sid-a", world.leaver, world.batch)
    monkeypatch.setattr(policy, "REQUIRED_LEVEL", roles["editor"].role_id)

    assert await evict_held_socket("sid-a", await get_session_user("sid-a"))
    assert await _hears(sio, world.batch) == set()


@pytest.mark.asyncio
async def test_a_factor_reset_evicts_and_tells_the_tab(
    world, sio, editors_owe_a_factor, async_session_factory
):
    await _update_user(async_session_factory, world.leaver, mfa_enabled=True)
    await _open_socket(sio, "sid-a", world.leaver, world.batch)

    await reset_user_mfa(world.leaver.id)

    own_room = f"user-{world.leaver.id}"
    assert sio.held["sid-a"] == {own_room}
    assert ("sid-a", "user_me_updated", own_room) in sio.received


@pytest.fixture
def any_code_enrols(async_session_factory, monkeypatch):
    async def confirm(user, code):
        await _update_user(async_session_factory, user, mfa_enabled=True)
        return ["a-recovery-code"]

    monkeypatch.setattr(mfa_service, "confirm_enrollment", confirm)


@pytest.mark.asyncio
async def test_a_confirmed_enrolment_tells_the_account_s_other_tabs(
    world, sio, editors_owe_a_factor, any_code_enrols
):
    """Not the tab that enrolled, which is showing its recovery codes."""
    cookie = f"{auth_settings.COOKIE_NAME}={_token(world.leaver)}"
    own_room = f"user-{world.leaver.id}"
    for sid in ("enrols", "waits"):
        assert await connect(sid, {"HTTP_COOKIE": cookie})
        await subscribe(sid, own_room)

    async with _client(world.leaver) as client:
        resp = await client.post(
            "/api/auth/mfa/enroll/confirm",
            json={"code": "123456"},
            headers={"X-SID": "enrols"},
        )
    assert resp.status_code == 200, resp.text

    assert sio.received == [("waits", "user_me_updated", own_room)]


@pytest.mark.asyncio
async def test_a_confirmed_enrolment_lets_the_socket_back_in(
    world, sio, editors_owe_a_factor, any_code_enrols
):
    cookie = f"{auth_settings.COOKIE_NAME}={_token(world.leaver)}"
    assert await connect("sid-a", {"HTTP_COOKIE": cookie})
    assert sio.held.get("sid-a", set()) == set()

    async with _client(world.leaver) as client:
        resp = await client.post(
            "/api/auth/mfa/enroll/confirm", json={"code": "123456"}
        )
    assert resp.status_code == 200, resp.text

    sio.received.clear()
    await emit_record_reload(record_type="workspace")
    assert ("sid-a", "workspace_reload", SIGNED_IN_ROOM) in sio.received
    await subscribe("sid-a", world.batch)
    assert await _hears(sio, world.batch) == {"sid-a"}
