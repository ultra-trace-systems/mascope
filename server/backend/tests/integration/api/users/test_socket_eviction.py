"""
Integration tests: a live socket leaves its rooms when its session may no
longer read.

Subscribe refuses a resource room to an account that owes a password change,
is disabled, or whose session cutoff has moved past the socket's token. These
tests open a socket *before* that happens - authenticated with a real token
through the real session store, subscribed through the real handler - then
change the account through the API and check that the socket was made to leave
every room but its own ``user-{id}``, on whichever worker holds it.

The Socket.IO server is a mock: ``leave_room`` is the call the Redis manager
routes to the worker holding the connection, so it is the boundary these tests
can observe in one process. Redis is this package's in-memory stub (see
``conftest.py``), so the session index and the room records are the real code.
"""

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, call, patch

import jwt
import pytest
import pytest_asyncio
from fastapi_users.password import PasswordHelper
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import delete
from test_utils import captured_logs

from mascope_backend.api.new.auth.backend import auth_backend_jwt
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.app.fast import fast
from mascope_backend.db import AccessToken, User
from mascope_backend.db.id import gen_id
from mascope_backend.db.scripts import (
    clear_password_change_requirement as clear_script,
)
from mascope_backend.db.scripts import require_password_change as sweep_script
from mascope_backend.socket import eviction, password_change
from mascope_backend.socket.auth.exceptions import SocketUnauthenticatedError
from mascope_backend.socket.auth.service import authenticate_socket_connection
from mascope_backend.socket.events.handlers.default.connection import (
    connect,
    disconnect,
)
from mascope_backend.socket.events.handlers.default.subscription import (
    subscribe,
    unsubscribe,
)
from mascope_backend.socket.events.handlers.tof_agent.connection import (
    disconnect as tof_agent_disconnect,
)
from mascope_backend.socket.eviction import (
    SIGNED_OUT_EVENT,
    evict_ended_sessions,
    sign_out_expired_socket,
    stop_sign_out_retries,
)
from mascope_backend.socket.signed_in import SIGNED_IN_ROOM
from mascope_backend.socket.storage import (
    SocketSessionError,
    clear_user_session,
    get_session_user,
    get_user_socket_sids,
    has_session,
    redis_storage_client,
    room_tracker,
    save_user_session,
    socket_is_held,
    stop_session_renewal,
    stop_worker_heartbeat,
)
from mascope_backend.socket.storage import sessions as session_store
from mascope_backend.socket.storage import workers as worker_store
from mascope_backend.socket.storage.config import storage_config


ORIGINAL_PASSWORD = "nine bushels of slate"
COMPLIANT_PASSWORD = "sixteen tonnes of quartz"

#: Comfortably beyond the session cutoff's tolerance.
LONG_AGO = timedelta(minutes=10)

RESOURCE_ROOM = "some-sample-batch-id"
OTHER_ROOM = "another-sample-batch-id"


def _token(user: User, issued: datetime, expires: datetime | None = None) -> str:
    """A session token for ``user`` issued at ``issued``, by default for a day."""
    return jwt.encode(
        {
            "sub": str(user.id),
            "aud": auth_settings.JWT_AUDIENCE,
            "exp": expires or datetime.now(timezone.utc) + timedelta(days=1),
            "iat": issued,
        },
        auth_settings.JWT_SECRET_KEY,
        algorithm=auth_settings.JWT_ALGORITHM,
    )


def _cookie_client(token: str) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: token},
    )


async def _throwaway_account(async_session_factory, roles):
    """An editor account with a known password and no cutoff yet, then gone."""
    async with async_session_factory() as session:
        user = User(
            email=f"evict-{gen_id()[:8]}@test.com",
            username=f"evict_{gen_id()[:8]}",
            hashed_password=PasswordHelper().hash(ORIGINAL_PASSWORD),
            is_active=True,
            is_verified=False,
            role_id=roles["editor"].role_id,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

    yield user

    async with async_session_factory() as session:
        await session.execute(delete(AccessToken).where(AccessToken.user_id == user.id))
        stored = await session.get(User, user.id)
        if stored is not None:
            await session.delete(stored)
        await session.commit()


@pytest_asyncio.fixture
async def person(async_session_factory, roles):
    """A throwaway editor account with a known password and no cutoff yet."""
    async for user in _throwaway_account(async_session_factory, roles):
        yield user


@pytest_asyncio.fixture
async def other_person(async_session_factory, roles):
    """A second throwaway account, for what must happen once per account."""
    async for user in _throwaway_account(async_session_factory, roles):
        yield user


@pytest.fixture
def sio():
    """
    The Socket.IO server, as the subscribe handler, eviction and the signed-in
    room see it.

    The workspace ACL is opened too: what is under test is the credential
    state, not the room's access check.
    """
    server = MagicMock()
    # The rooms the server holds each socket in, as this worker's manager
    # keeps them for the connections it holds: its own sid's and those it
    # entered and has not left.
    server.held = {}

    async def enter_room(sid, room, namespace="/"):
        server.held.setdefault(sid, set()).add(room)

    async def leave_room(sid, room, namespace="/"):
        server.held.get(sid, set()).discard(room)

    server.enter_room = AsyncMock(side_effect=enter_room)
    server.leave_room = AsyncMock(side_effect=leave_room)
    server.rooms = MagicMock(
        side_effect=lambda sid, namespace="/": [sid, *server.held.get(sid, ())]
    )
    server.emit = AsyncMock()
    with (
        patch(
            "mascope_backend.socket.events.handlers.default.subscription.sio", server
        ),
        patch("mascope_backend.socket.eviction.sio", server),
        patch("mascope_backend.socket.signed_in.sio", server),
        patch(
            "mascope_backend.api.new.workspaces.dependencies.user_can_subscribe_to_room",
            AsyncMock(return_value=True),
        ),
    ):
        yield server


@pytest_asyncio.fixture(autouse=True)
async def stop_renewals():
    """Cancel the session renewals of the sockets a test left connected."""
    yield
    for sid in list(session_store._renewal_tasks):
        await stop_session_renewal(sid)
    await stop_worker_heartbeat()
    eviction._retries.clear()
    await stop_sign_out_retries()


async def _open_socket(sid: str, user: User, issued: datetime) -> None:
    """Connect a web socket and subscribe it to a resource and its own room."""
    await _connect_with(sid, user, _token(user, issued))


async def _connect_with(sid: str, user: User, token: str) -> None:
    """:func:`_open_socket`, with the session of ``token``."""
    cookie = f"{auth_settings.COOKIE_NAME}={token}"
    assert await connect(sid, {"HTTP_COOKIE": cookie})
    assert await get_session_user(sid), "the socket did not authenticate"
    await subscribe(sid, RESOURCE_ROOM)
    await subscribe(sid, f"user-{user.id}")


def _told_signed_out(sio) -> list[str]:
    """The sockets told, on their own connection, that they were signed out."""
    return [
        kwargs["room"]
        for args, kwargs in sio.emit.await_args_list
        if args[0] == SIGNED_OUT_EVENT
    ]


def _left(sio, sid: str) -> set[str]:
    """The rooms ``sid`` was made to leave."""
    return {args[1] for args, _ in sio.leave_room.await_args_list if args[0] == sid}


async def _assert_evicted(sio, sid: str, user: User) -> None:
    own_room = f"user-{user.id}"
    # The signed-in room too: the room-less broadcasts stop with the rest.
    assert _left(sio, sid) == {RESOURCE_ROOM, SIGNED_IN_ROOM}
    # The record of its rooms follows, so a second eviction has nothing to do.
    assert await room_tracker.socket_rooms(sid) == {own_room}
    # And notification routing no longer counts the user as in the room.
    assert not await room_tracker.is_in_room(user.id, RESOURCE_ROOM)
    assert await room_tracker.is_in_room(user.id, own_room)


# --- Every event that ends the session evicts ---


@pytest.mark.asyncio
async def test_the_sweep_evicts_a_socket_subscribed_before_it(
    owner_client, person, sio
):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    assert sio.enter_room.await_args_list == [
        call("sid-a", SIGNED_IN_ROOM),
        call("sid-a", RESOURCE_ROOM),
        call("sid-a", f"user-{person.id}"),
    ]

    resp = await owner_client.post(
        "/api/users/owner/require-password-change", json={"confirm": True}
    )
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_an_administrator_reset_evicts(owner_client, person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    resp = await owner_client.post(f"/api/users/owner/{person.id}/reset-password")
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_disabling_the_account_evicts(owner_client, person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    resp = await owner_client.patch(
        f"/api/users/owner/{person.id}", json={"is_active": False}
    )
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_signing_out_everywhere_evicts(person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    async with _cookie_client(_token(person, datetime.now(timezone.utc))) as client:
        resp = await client.post("/api/users/me/sign-out-everywhere")
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_an_owner_signing_an_account_out_evicts(owner_client, person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    resp = await owner_client.post(f"/api/users/owner/{person.id}/sign-out-everywhere")
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_deleting_the_account_evicts(owner_client, person, sio):
    """The row is gone before eviction reads it; no account may read nothing."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc))

    resp = await owner_client.delete(f"/api/users/owner/{person.id}")
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-a", person)


@pytest.fixture
def script_redis(monkeypatch):
    """
    The maintenance script's Redis connection, kept on this package's stub.

    The script connects the session store itself, as a process of its own must;
    here the stub is already in place, and the database engine is the test's.
    """
    connect = AsyncMock()
    disconnect = AsyncMock()
    monkeypatch.setattr(redis_storage_client, "connect", connect)
    monkeypatch.setattr(redis_storage_client, "disconnect", disconnect)
    monkeypatch.setattr(sweep_script, "configure_database_engine", AsyncMock())
    monkeypatch.setattr(clear_script, "configure_database_engine", AsyncMock())
    monkeypatch.delenv("MASCOPE_REQUIRE_PASSWORD_CHANGE_DRY_RUN", raising=False)
    monkeypatch.delenv("MASCOPE_CLEAR_PASSWORD_CHANGE_EMAILS", raising=False)
    return connect, disconnect


@pytest.fixture
def record_sio(sio):
    """
    The Socket.IO server as the record-sync emitters see it.

    One log with eviction's ``leave_room`` keeps the order the two were called in.
    """
    calls = []
    sio.leave_room.side_effect = lambda sid, room: calls.append(("leave", sid, room))
    server = MagicMock()
    server.emit = AsyncMock(
        side_effect=lambda event, payload, room=None, skip_sid=None, namespace=None: (
            calls.append(("emit", event, room, payload))
        )
    )
    with patch("mascope_backend.socket.records.service.sio", server):
        yield server, calls


@pytest.mark.asyncio
async def test_the_maintenance_script_evicts(person, sio, script_redis):
    """
    The script serves no sockets, but its ``leave_room`` reaches the worker.

    Under the Redis manager a ``leave_room`` for a socket this process does not
    hold is published to the workers, so the mocked server's call is the same
    boundary the route's eviction is checked at.
    """
    connect, disconnect = script_redis
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    await sweep_script.run_require_password_change()

    await _assert_evicted(sio, "sid-a", person)
    connect.assert_awaited_once()
    disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_maintenance_script_survives_an_unreachable_redis(
    person, sio, script_redis, async_session_factory
):
    """The requirement already stands; the sockets are left as they were."""
    connect, disconnect = script_redis
    connect.side_effect = ConnectionError("Redis connection failed")
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    await sweep_script.run_require_password_change()

    sio.leave_room.assert_not_awaited()
    disconnect.assert_not_awaited()
    async with async_session_factory() as session:
        assert (await session.get(User, person.id)).must_change_password


@pytest.mark.asyncio
async def test_the_maintenance_script_notifies_open_tabs(
    person, other_person, sio, record_sio, script_redis
):
    """
    As the owner's route does: each armed account hears on its own room, after
    its sockets are evicted, and open user tables are told to reload once.
    """
    server, calls = record_sio
    issued = datetime.now(timezone.utc) - LONG_AGO
    await _open_socket("sid-a", person, issued)
    await _open_socket("sid-b", other_person, issued)

    await sweep_script.run_require_password_change()

    for sid, user in (("sid-a", person), ("sid-b", other_person)):
        notices = [c for c in calls if c[0] == "emit" and c[2] == f"user-{user.id}"]
        assert len(notices) == 1
        _, event, _, payload = notices[0]
        assert event == "user_me_updated"
        assert payload["record_id"] == str(user.id)
        assert payload["record"] == {"id": user.id, "must_change_password": True}
        assert calls.index(("leave", sid, RESOURCE_ROOM)) < calls.index(notices[0])

    reloads = [c for c in calls if c[0] == "emit" and c[1] == "user_reload"]
    assert len(reloads) == 1
    # Room-less: every signed-in socket, none of the evicted ones.
    assert reloads[0][2] == SIGNED_IN_ROOM
    assert calls[-1] == reloads[0]


@pytest.mark.asyncio
async def test_the_maintenance_script_notifies_nothing_without_redis(
    person, sio, record_sio, script_redis
):
    """An unreachable Redis is reported once, not once per account."""
    server, _ = record_sio
    connect, _ = script_redis
    connect.side_effect = ConnectionError("Redis connection failed")

    await sweep_script.run_require_password_change()

    server.emit.assert_not_awaited()


def _notices(calls, user: User) -> list[tuple]:
    """The emits ``user``'s own room heard."""
    return [c for c in calls if c[0] == "emit" and c[2] == f"user-{user.id}"]


@pytest.mark.asyncio
async def test_the_owner_route_notifies_open_tabs(
    owner_client, person, sio, record_sio
):
    """The tab hears it owes a change after its sockets are evicted."""
    _, calls = record_sio
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    resp = await owner_client.post(
        "/api/users/owner/require-password-change", json={"confirm": True}
    )
    assert resp.status_code == 200, resp.text

    notices = _notices(calls, person)
    assert len(notices) == 1
    _, event, _, payload = notices[0]
    assert event == "user_me_updated"
    assert payload["record"] == {"id": person.id, "must_change_password": True}
    assert calls.index(("leave", "sid-a", RESOURCE_ROOM)) < calls.index(notices[0])
    reloads = [c for c in calls if c[0] == "emit" and c[1] == "user_reload"]
    assert len(reloads) == 1
    assert calls[-1] == reloads[0]


@pytest.mark.asyncio
async def test_the_clear_script_notifies_released_tabs(
    person, other_person, sio, record_sio, script_redis, async_session_factory
):
    """
    The way back is heard as the requirement was: each released tab on its own
    room, and user tables once. A tab signed in at the password screen is let
    back into the signed-in room; one whose session the sweep ended is not.
    """
    _, calls = record_sio
    redis_connect, redis_disconnect = script_redis
    await _open_socket("sid-old", person, datetime.now(timezone.utc) - LONG_AGO)
    await sweep_script.run_require_password_change()
    now = datetime.now(timezone.utc)
    for sid, user in (("sid-a", person), ("sid-b", other_person)):
        cookie = f"{auth_settings.COOKIE_NAME}={_token(user, now)}"
        assert await connect(sid, {"HTTP_COOKIE": cookie})
    calls.clear()
    sio.enter_room.reset_mock()
    redis_connect.reset_mock()
    redis_disconnect.reset_mock()

    await clear_script.run_clear()

    for sid, user in (("sid-a", person), ("sid-b", other_person)):
        notices = _notices(calls, user)
        assert len(notices) == 1
        _, event, _, payload = notices[0]
        assert event == "user_me_updated"
        assert payload["record_id"] == str(user.id)
        assert payload["record"] == {"id": user.id, "must_change_password": False}
        assert _entered(sio, sid) == {SIGNED_IN_ROOM}
        async with async_session_factory() as session:
            assert not (await session.get(User, user.id)).must_change_password
    assert _entered(sio, "sid-old") == set()
    assert not [c for c in calls if c[0] == "leave"]

    reloads = [c for c in calls if c[0] == "emit" and c[1] == "user_reload"]
    assert len(reloads) == 1
    assert calls[-1] == reloads[0]
    redis_connect.assert_awaited_once()
    redis_disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_clear_script_releases_without_redis(
    person, sio, record_sio, script_redis, async_session_factory
):
    """The requirement is withdrawn all the same; nothing is sent."""
    server, _ = record_sio
    await _hold(async_session_factory, person)
    connect, disconnect = script_redis
    connect.side_effect = ConnectionError("Redis connection failed")

    await clear_script.run_clear()

    server.emit.assert_not_awaited()
    disconnect.assert_not_awaited()
    async with async_session_factory() as session:
        assert not (await session.get(User, person.id)).must_change_password


@pytest.mark.asyncio
async def test_the_clear_script_notifies_nothing_when_nobody_is_held(
    sio, record_sio, script_redis
):
    """Nothing released, nothing to say, and Redis is not even reached."""
    server, _ = record_sio
    connect, _ = script_redis

    await clear_script.run_clear()

    server.emit.assert_not_awaited()
    connect.assert_not_awaited()


# --- Only the sockets subscribe would now refuse ---


@pytest.mark.asyncio
async def test_a_password_change_keeps_the_socket_of_a_later_session(person, sio):
    """
    Changing one's own password evicts the sockets of the sessions it ended.

    Subscribe would still admit a socket whose session postdates the change;
    evicting it would cut a tab the REST API serves off its rooms. The room
    both sockets were in stays the user's for notification routing, because one
    socket still holds it.
    """
    now = datetime.now(timezone.utc)
    await _open_socket("sid-old", person, now - timedelta(seconds=30))
    # Signed in after the change, which a moment ahead stands for.
    await _open_socket("sid-fresh", person, now + timedelta(seconds=30))

    async with _cookie_client(_token(person, now)) as client:
        resp = await client.patch(
            "/api/users/me/creds",
            json={
                "current_password": ORIGINAL_PASSWORD,
                "new_password": COMPLIANT_PASSWORD,
                "verify_new_password": COMPLIANT_PASSWORD,
            },
        )
    assert resp.status_code == 200, resp.text

    assert _left(sio, "sid-old") == {RESOURCE_ROOM, SIGNED_IN_ROOM}
    assert _left(sio, "sid-fresh") == set()
    # Already in the signed-in room: eviction does not enter it again.
    assert sio.enter_room.await_args_list.count(call("sid-fresh", SIGNED_IN_ROOM)) == 1
    assert await room_tracker.socket_rooms("sid-fresh") == {
        RESOURCE_ROOM,
        f"user-{person.id}",
        SIGNED_IN_ROOM,
    }
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_an_update_that_ends_nothing_evicts_nothing(owner_client, person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    resp = await owner_client.patch(
        f"/api/users/owner/{person.id}", json={"username": f"renamed_{gen_id()[:6]}"}
    )
    assert resp.status_code == 200, resp.text

    sio.leave_room.assert_not_awaited()
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


# --- Signing out of one tab signs out its socket ---


#: When the browser signing out signed in; its sockets were authenticated with
#: a token issued then.
THIS_BROWSER = datetime(2026, 10, 27, 9, 0, 0, tzinfo=timezone.utc)

#: When another browser of the same account signed in.
OTHER_BROWSER = THIS_BROWSER - timedelta(seconds=1)


async def _logout(user: User, sid: str | None, issued: datetime = THIS_BROWSER):
    """
    Sign out through the logout route, as the SPA does, naming its socket.

    The cookie is the one the browser signed in with at ``issued``.
    """
    headers = {"X-SID": sid} if sid else None
    async with _cookie_client(_token(user, issued)) as client:
        resp = await client.post("/api/auth/logout", headers=headers)
    assert resp.status_code == 204, resp.text
    # The session cookie is cleared whatever happened to the socket.
    assert f'{auth_settings.COOKIE_NAME}=""' in resp.headers["set-cookie"]
    return resp


@pytest.mark.asyncio
async def test_signing_out_signs_the_tab_socket_out(person, sio):
    """
    Clearing the cookie used to be all: the tab's socket kept its rooms, the
    signed-in room among them, and its session still named the account.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)

    await _logout(person, "sid-a")

    # Every room, its own user room and the signed-in room included.
    assert _left(sio, "sid-a") == {RESOURCE_ROOM, SIGNED_IN_ROOM, f"user-{person.id}"}
    assert await room_tracker.socket_rooms("sid-a") == set()
    # The session is gone, so the socket can no longer subscribe as the account.
    with pytest.raises(SocketSessionError):
        await get_session_user("sid-a")
    assert "sid-a" not in await get_user_socket_sids(person.id)
    sio.enter_room.reset_mock()
    await subscribe("sid-a", OTHER_ROOM)
    sio.enter_room.assert_not_awaited()
    # Notification routing no longer counts the user as listening anywhere.
    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, f"user-{person.id}")
    assert _told_signed_out(sio) == ["sid-a"]


async def _assert_signed_out(sio, sid: str, user: User) -> None:
    """``sid`` left every room it was in, and nothing signed in is left of it."""
    assert _left(sio, sid) == {RESOURCE_ROOM, SIGNED_IN_ROOM, f"user-{user.id}"}
    assert await room_tracker.socket_rooms(sid) == set()
    with pytest.raises(SocketSessionError):
        await get_session_user(sid)
    assert sid not in await get_user_socket_sids(user.id)
    # And told so on its own connection.
    assert sid in _told_signed_out(sio)


@pytest.mark.asyncio
async def test_signing_out_signs_the_browser_s_other_tabs_out(person, sio):
    """
    The cookie is the browser's, so every tab of it is signed out over HTTP.
    Their sockets were authenticated with the same token and used to stay
    signed in, in their rooms; they go with the tab that signed out.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    await subscribe("sid-b", OTHER_ROOM)

    await _logout(person, "sid-a")

    await _assert_signed_out(sio, "sid-a", person)
    assert _left(sio, "sid-b") == {
        RESOURCE_ROOM,
        OTHER_ROOM,
        SIGNED_IN_ROOM,
        f"user-{person.id}",
    }
    assert await room_tracker.socket_rooms("sid-b") == set()
    with pytest.raises(SocketSessionError):
        await get_session_user("sid-b")
    # So it can no longer subscribe as the account either.
    sio.enter_room.reset_mock()
    await subscribe("sid-b", OTHER_ROOM)
    sio.enter_room.assert_not_awaited()
    assert await get_user_socket_sids(person.id) == set()
    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)
    assert not await room_tracker.is_in_room(person.id, f"user-{person.id}")
    # The other tab is told, or it would never know: once the browser signs
    # in again elsewhere, its requests stop failing and its socket stays mute.
    assert sorted(_told_signed_out(sio)) == ["sid-a", "sid-b"]


@pytest.mark.asyncio
async def test_a_socket_is_told_once_it_is_signed_out(person, sio):
    """
    The tab told acts on it at once, opening a new connection and reading the
    profile: by then nothing of the old session may be left to find.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    seen = {}

    async def emit(event, data, room, namespace):
        seen[room] = (
            await has_session(room),
            await room_tracker.socket_rooms(room),
            _left(sio, room),
        )

    sio.emit.side_effect = emit

    await _logout(person, "sid-a")

    every_room = {RESOURCE_ROOM, SIGNED_IN_ROOM, f"user-{person.id}"}
    assert seen == {
        "sid-a": (False, set(), every_room),
        "sid-b": (False, set(), every_room),
    }


@pytest.mark.asyncio
async def test_signing_out_signs_the_named_socket_out_whatever_its_token(person, sio):
    """
    A tab whose socket signed in before the browser's cookie was replaced, by
    a sign-in in another tab, still names its own socket: it goes too.
    """
    await _open_socket("sid-a", person, OTHER_BROWSER)

    await _logout(person, "sid-a", issued=THIS_BROWSER)

    await _assert_signed_out(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_signing_out_keeps_the_account_s_other_browser(person, sio):
    """A socket another sign-in authenticated keeps its session and rooms."""
    await _open_socket("sid-a", person, THIS_BROWSER)
    await subscribe("sid-a", OTHER_ROOM)
    await _open_socket("sid-b", person, OTHER_BROWSER)

    await _logout(person, "sid-a")

    assert _left(sio, "sid-b") == set()
    assert _told_signed_out(sio) == ["sid-a"]
    assert (await get_session_user("sid-b"))["user_id"] == person.id
    assert await get_user_socket_sids(person.id) == {"sid-b"}
    assert await room_tracker.socket_rooms("sid-b") == {
        RESOURCE_ROOM,
        SIGNED_IN_ROOM,
        f"user-{person.id}",
    }
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert await room_tracker.is_in_room(person.id, f"user-{person.id}")
    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)


@pytest.mark.asyncio
async def test_signing_out_leaves_another_accounts_socket_alone(
    person, other_person, sio
):
    """X-SID is the client's to send: a sid of another account changes nothing."""
    # Signed in the same second as the account signing out, which the
    # session's sockets are matched by: the account is what keeps it.
    await _open_socket("sid-b", other_person, THIS_BROWSER)

    await _logout(person, "sid-b")

    sio.leave_room.assert_not_awaited()
    assert _told_signed_out(sio) == []
    assert (await get_session_user("sid-b"))["user_id"] == other_person.id
    assert await room_tracker.socket_rooms("sid-b") == {
        RESOURCE_ROOM,
        SIGNED_IN_ROOM,
        f"user-{other_person.id}",
    }
    assert await room_tracker.is_in_room(other_person.id, RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_signing_out_without_a_socket_signs_out_the_session_s(person, sio):
    """
    A sign-out naming no socket still ends the cookie's session, so the
    sockets it authenticated go; another sign-in's stay.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, OTHER_BROWSER)

    await _logout(person, None)

    await _assert_signed_out(sio, "sid-a", person)
    assert _left(sio, "sid-b") == set()
    assert (await get_session_user("sid-b"))["user_id"] == person.id


@pytest.mark.asyncio
async def test_signing_out_leaves_a_socket_indexed_under_another_account(
    person, other_person, sio
):
    """
    The account's socket index is only an index: a socket on it whose session
    names another account, signed in the same second, keeps that session.
    """
    await _open_socket("sid-b", other_person, THIS_BROWSER)
    await redis_storage_client.client.sadd(
        storage_config.user_sockets_key(person.id), "sid-b"
    )

    await _logout(person, None)

    sio.leave_room.assert_not_awaited()
    assert (await get_session_user("sid-b"))["user_id"] == other_person.id


@pytest.mark.asyncio
async def test_signing_out_does_not_keep_another_session_s_ghost_alive(person, sio):
    """
    Looking a socket's session over for its issue time refreshes nothing: a
    socket its dead worker left lapses as it would have.
    """
    await _open_socket("sid-ghost", person, OTHER_BROWSER)
    await _strand("sid-ghost")
    client = redis_storage_client.client

    with patch.object(client, "expire", wraps=client.expire) as expire:
        await _logout(person, None)

    refreshed = {args[0] for args, _ in expire.await_args_list}
    assert storage_config.session_key("sid-ghost", "/") not in refreshed
    assert await get_session_user("sid-ghost")


@pytest.mark.asyncio
async def test_signing_out_survives_a_socket_that_cannot_be_read(person, sio):
    """One socket failing to sign out leaves the session's others to go."""
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    peek = session_store.peek_session_user

    async def fail_for_a(sid, *args, **kwargs):
        if sid == "sid-a":
            raise RuntimeError("down")
        return await peek(sid, *args, **kwargs)

    with patch("mascope_backend.socket.eviction.peek_session_user", fail_for_a):
        await _logout(person, None)

    await _assert_signed_out(sio, "sid-b", person)
    assert (await get_session_user("sid-a"))["user_id"] == person.id


@pytest.mark.asyncio
async def test_signing_out_survives_an_unreadable_socket_index(person, sio):
    """The session has ended either way; the index failing does not change that."""
    await _open_socket("sid-a", person, THIS_BROWSER)

    with patch(
        "mascope_backend.socket.eviction.get_user_socket_sids",
        AsyncMock(side_effect=RuntimeError("down")),
    ):
        await _logout(person, None)


@pytest.mark.asyncio
async def test_signing_out_survives_a_failing_socket_store(person, sio):
    """The session has ended either way; the socket's cleanup is best effort."""
    await _open_socket("sid-a", person, THIS_BROWSER)

    with patch.object(
        room_tracker, "release_socket", AsyncMock(side_effect=RuntimeError("down"))
    ):
        await _logout(person, "sid-a")


# --- An eviction or a sign-out that finds Redis out of reach ---


@pytest.fixture
def quick_retries(monkeypatch):
    """Kept sign-outs ask Redis again every hundredth of a second."""
    monkeypatch.setattr(storage_config, "sign_out_retry_interval", 0.01)


async def _until(condition, seconds: float = 2.0) -> None:
    """Wait for ``condition()`` to hold, failing after ``seconds``."""
    deadline = time.monotonic() + seconds
    while not await condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.01)


async def _set_active(async_session_factory, user: User, active: bool) -> None:
    async with async_session_factory() as session:
        stored = await session.get(User, user.id)
        stored.is_active = active
        await session.commit()


async def _rooms_left(sid: str) -> bool:
    return RESOURCE_ROOM not in await room_tracker.socket_rooms(sid)


@pytest.mark.asyncio
async def test_an_eviction_redis_missed_is_tried_again_once_it_answers(
    person, sio, live_rate_limiter, async_session_factory, quick_retries
):
    """
    It used to be logged and dropped: the disabled account's tab kept its
    rooms, and the record-sync events once Redis was back.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await _set_active(async_session_factory, person, False)

    live_rate_limiter.out_of_reach = True
    assert await evict_ended_sessions(person.id) == 0
    # Not while Redis still does not answer: only asked whether it does.
    with captured_logs(level="DEBUG") as records:
        await asyncio.sleep(0.05)
    assert not [r for r in records if r["function"] == "evict_ended_sessions"]
    assert any("does not answer yet" in r["message"] for r in records)
    sio.leave_room.assert_not_awaited()

    live_rate_limiter.out_of_reach = False
    await _until(lambda: _rooms_left("sid-a"))
    await _assert_evicted(sio, "sid-a", person)
    assert eviction._retries == {}


@pytest.mark.asyncio
async def test_disabling_the_account_while_redis_is_out_of_reach_evicts_after(
    owner_client, person, sio, live_rate_limiter, quick_retries
):
    """The route's own eviction is the one kept."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)

    sids = AsyncMock(
        side_effect=[RedisConnectionError("Connection refused."), {"sid-a"}]
    )
    with patch("mascope_backend.socket.eviction.get_user_socket_sids", sids):
        resp = await owner_client.patch(
            f"/api/users/owner/{person.id}", json={"is_active": False}
        )
        assert resp.status_code == 200, resp.text
        await _until(lambda: _rooms_left("sid-a"))

    # The route's attempt met Redis out of reach; the retry evicted.
    assert sids.await_count == 2
    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_a_retry_redis_misses_again_is_kept_again(
    person, sio, async_session_factory, quick_retries
):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await _set_active(async_session_factory, person, False)

    refused = RedisConnectionError("Connection refused.")
    sids = AsyncMock(side_effect=[refused, refused, {"sid-a"}])
    with patch("mascope_backend.socket.eviction.get_user_socket_sids", sids):
        await evict_ended_sessions(person.id)
        await _until(lambda: _rooms_left("sid-a"))

    assert sids.await_count == 3
    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_a_retry_reads_the_account_again(
    person, sio, live_rate_limiter, async_session_factory, quick_retries
):
    """An account enabled again before Redis came back keeps its sockets."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await _set_active(async_session_factory, person, False)
    stale = await _fresh(async_session_factory, person)

    live_rate_limiter.out_of_reach = True
    await evict_ended_sessions(person.id, stale)
    await _set_active(async_session_factory, person, True)
    live_rate_limiter.out_of_reach = False

    await _until(lambda: _no_retries())
    sio.leave_room.assert_not_awaited()
    assert RESOURCE_ROOM in await room_tracker.socket_rooms("sid-a")


async def _fresh(async_session_factory, user: User) -> User:
    async with async_session_factory() as session:
        return await session.get(User, user.id)


async def _no_retries() -> bool:
    return not eviction._retries and not eviction._retrying()


@pytest.mark.asyncio
async def test_a_logout_redis_missed_signs_the_tabs_out_once_it_answers(
    person, sio, live_rate_limiter, quick_retries
):
    """Redis took the record that the session ended, and then went away."""
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    record = live_rate_limiter.set

    async def record_then_go(*args, **kwargs):
        await record(*args, **kwargs)
        live_rate_limiter.out_of_reach = True

    with patch.object(live_rate_limiter, "set", record_then_go):
        await _logout(person, "sid-a")
    assert live_rate_limiter.out_of_reach
    await asyncio.sleep(0.05)
    sio.leave_room.assert_not_awaited()

    live_rate_limiter.out_of_reach = False
    await _until(lambda: _no_retries())
    await _assert_signed_out(sio, "sid-a", person)
    await _assert_signed_out(sio, "sid-b", person)


@pytest.mark.asyncio
async def test_a_logout_whose_socket_index_redis_missed_is_tried_again(
    person, sio, quick_retries
):
    await _open_socket("sid-a", person, THIS_BROWSER)
    sids = AsyncMock(
        side_effect=[RedisConnectionError("Connection refused."), {"sid-a"}]
    )

    with patch("mascope_backend.socket.eviction.get_user_socket_sids", sids):
        await _logout(person, None)
        await _until(lambda: _no_retries())

    assert sids.await_count == 2
    await _assert_signed_out(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_a_logout_retry_leaves_the_named_tab_it_reached(
    person, sio, quick_retries
):
    """
    The named tab went at the logout, and may have signed in again before the
    retry: only the tab Redis missed goes then.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    peek = session_store.peek_session_user
    missed = []

    async def miss_b_once(sid, *args, **kwargs):
        if sid == "sid-b" and not missed:
            missed.append(sid)
            raise RedisConnectionError("Connection refused.")
        return await peek(sid, *args, **kwargs)

    with patch("mascope_backend.socket.eviction.peek_session_user", miss_b_once):
        await _logout(person, "sid-a")
        await _assert_signed_out(sio, "sid-a", person)
        # Signed in again, in this browser, before the retry.
        await _open_socket("sid-a", person, THIS_BROWSER - timedelta(seconds=5))
        await _until(lambda: _no_retries())

    await _assert_signed_out(sio, "sid-b", person)
    assert (await get_session_user("sid-a"))["user_id"] == person.id


@pytest.mark.asyncio
async def test_a_logout_retry_signs_out_the_named_tab_redis_missed(
    person, sio, quick_retries
):
    """Named by its sid alone: a socket of another token goes too, as at once."""
    await _open_socket("sid-a", person, OTHER_BROWSER)
    read = session_store.get_session_user
    missed = []

    async def miss_once(sid, *args, **kwargs):
        if not missed:
            missed.append(sid)
            raise SocketSessionError("Session error") from RedisConnectionError(
                "Connection refused."
            )
        return await read(sid, *args, **kwargs)

    with patch("mascope_backend.socket.eviction.get_session_user", miss_once):
        await _logout(person, "sid-a", issued=THIS_BROWSER)
        await _until(lambda: _no_retries())

    await _assert_signed_out(sio, "sid-a", person)


@pytest.mark.parametrize(
    "target, sid",
    [
        pytest.param("get_user_socket_sids", None, id="index"),
        pytest.param("peek_session_user", None, id="each-socket"),
        pytest.param("get_session_user", "sid-a", id="named-socket"),
        pytest.param("_sign_out", "sid-a", id="named-sign-out"),
    ],
)
@pytest.mark.asyncio
async def test_any_other_failure_is_not_tried_again(person, sio, target, sid):
    """Trying again would only meet the fault again."""
    await _open_socket("sid-a", person, THIS_BROWSER)

    with patch(
        f"mascope_backend.socket.eviction.{target}",
        AsyncMock(side_effect=RuntimeError("a bug")),
    ):
        await evict_ended_sessions(person.id)
        await _logout(person, sid)

    assert eviction._retries == {}
    assert not eviction._retrying()


@pytest.mark.asyncio
async def test_one_session_s_sign_out_is_kept_once(person, sio, live_rate_limiter):
    live_rate_limiter.out_of_reach = True
    await evict_ended_sessions(person.id)
    await evict_ended_sessions(person.id)
    task = eviction._retry_task
    await eviction.sign_out_session(person.id, 1000)
    await eviction.sign_out_session(person.id, 1000)

    assert len(eviction._retries) == 2
    # One task tries them all.
    assert eviction._retry_task is task


@pytest.mark.asyncio
async def test_a_worker_keeps_only_so_many(
    person, other_person, sio, live_rate_limiter, monkeypatch
):
    monkeypatch.setattr(storage_config, "sign_out_retry_limit", 1)
    live_rate_limiter.out_of_reach = True

    with captured_logs(level="DEBUG") as records:
        await evict_ended_sessions(person.id)
        # One kept already is kept again, at the limit too.
        await evict_ended_sessions(person.id)
        await evict_ended_sessions(other_person.id)

    assert list(eviction._retries) == [("evict", person.id)]
    (dropped,) = [r for r in records if r["message"].startswith("Dropped a sign-out")]
    assert dropped["level"].name == "ERROR"
    assert f"user {other_person.id}" in dropped["message"]


@pytest.mark.asyncio
async def test_a_worker_stopping_says_what_it_drops(person, sio, live_rate_limiter):
    live_rate_limiter.out_of_reach = True
    await evict_ended_sessions(person.id)
    task = eviction._retry_task

    with captured_logs(level="DEBUG") as records:
        await stop_sign_out_retries()

    assert task.cancelled()

    (dropped,) = [r for r in records if r["message"].startswith("Dropped 1 sign-out")]
    assert dropped["level"].name == "WARNING"
    assert eviction._retries == {}
    assert not eviction._retrying()


@pytest.mark.asyncio
async def test_a_retry_cut_off_by_the_stop_is_said_dropped(person, sio, quick_retries):
    """
    One being tried when the worker or the script stops is lost all the same:
    it used to leave the kept set as it started, and went unsaid.
    """
    refused = RedisConnectionError("Connection refused.")
    hang = asyncio.Event()

    async def sids(user_id):
        if not tried:
            tried.append(user_id)
            raise refused
        tried.append(user_id)
        await hang.wait()
        return set()

    tried: list[int] = []
    with patch("mascope_backend.socket.eviction.get_user_socket_sids", sids):
        await evict_ended_sessions(person.id)

        async def retrying() -> bool:
            return len(tried) == 2

        await _until(retrying)
        with captured_logs(level="DEBUG") as records:
            await stop_sign_out_retries()

    assert [r for r in records if r["message"].startswith("Dropped 1 sign-out")]
    assert eviction._retries == {}


# --- What Redis cut off partway is finished ---


def _cut_socket_rooms(cut: str, live_rate_limiter=None):
    """
    ``room_tracker.socket_rooms`` meeting Redis out of reach once, for ``cut``.

    With ``live_rate_limiter``, Redis then stays out of reach until the test
    lets it answer again, so the retry waits.
    """
    read = room_tracker.socket_rooms
    missed: list[str] = []

    async def socket_rooms(sid):
        if sid == cut and not missed:
            missed.append(sid)
            if live_rate_limiter is not None:
                live_rate_limiter.out_of_reach = True
            raise RedisConnectionError("Connection refused.")
        return await read(sid)

    return patch.object(room_tracker, "socket_rooms", socket_rooms), missed


@pytest.mark.parametrize("cut", ["sid-a", "sid-b"], ids=["named-tab", "other-tab"])
@pytest.mark.asyncio
async def test_a_sign_out_redis_cut_off_partway_is_finished(
    person, sio, quick_retries, cut
):
    """
    The sign-out clears the socket's session and index entry before it reads
    its rooms. Cut off between the two, it used to be kept, but the retry
    found the socket by neither: it kept every room, and was never told.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    cut_off, missed = _cut_socket_rooms(cut)

    with cut_off:
        await _logout(person, "sid-a")
        assert missed == [cut]
        await _until(lambda: _no_retries())

    await _assert_signed_out(sio, "sid-a", person)
    await _assert_signed_out(sio, "sid-b", person)
    assert sorted(_told_signed_out(sio)) == ["sid-a", "sid-b"]
    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_a_sign_out_at_the_expiry_redis_cut_off_is_finished(
    person, sio, quick_retries
):
    """Its session is gone too, so the renewal's next tick would not find it."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _expire_session("sid-a", time.time() - 1)
    cut_off, missed = _cut_socket_rooms("sid-a")

    with cut_off:
        assert await sign_out_expired_socket("sid-a", person.id) is False
        assert missed == ["sid-a"]
        await _until(lambda: _no_retries())

    await _assert_signed_out(sio, "sid-a", person)


@pytest.mark.parametrize("cut", ["sid-a", "sid-b"], ids=["named-tab", "other-tab"])
@pytest.mark.asyncio
async def test_a_sign_out_cut_off_before_its_session_went_is_finished(
    person, sio, live_rate_limiter, quick_retries, cut
):
    """
    Redis gone from the start of the socket's sign-out: its session stays,
    still the one signed out, and is cleared with the rest. The named tab
    signed in with another token than the cookie's, which it goes with all
    the same.
    """
    await _open_socket("sid-a", person, OTHER_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    peek = session_store.peek_session_user
    read = session_store.get_session_user
    reads: list[str] = []

    def then_cut(sid):
        if sid == cut and not reads:
            reads.append(sid)
            live_rate_limiter.out_of_reach = True

    async def read_then_cut(sid, *args, **kwargs):
        session = await read(sid, *args, **kwargs)
        then_cut(sid)
        return session

    async def peek_then_cut(sid, *args, **kwargs):
        session = await peek(sid, *args, **kwargs)
        then_cut(sid)
        return session

    with (
        patch("mascope_backend.socket.eviction.get_session_user", read_then_cut),
        patch("mascope_backend.socket.eviction.peek_session_user", peek_then_cut),
    ):
        await _logout(person, "sid-a", issued=THIS_BROWSER)
        assert reads == [cut]
        # Looked at in the stub: Redis does not answer yet.
        assert storage_config.session_key(cut, "/") in live_rate_limiter.values
        live_rate_limiter.out_of_reach = False
        await _until(lambda: _no_retries())

    await _assert_signed_out(sio, cut, person)


@pytest.mark.asyncio
async def test_a_finish_redis_misses_again_is_kept_again(person, sio, quick_retries):
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    cut_off, _ = _cut_socket_rooms("sid-b")
    peek = session_store.peek_session_user
    peeks: list[str] = []

    async def miss_the_finish(sid, *args, **kwargs):
        if sid == "sid-b":
            peeks.append(sid)
            # The first is the logout's own; the second, the finish's.
            if len(peeks) == 2:
                raise RedisConnectionError("Connection refused.")
        return await peek(sid, *args, **kwargs)

    with (
        cut_off,
        patch("mascope_backend.socket.eviction.peek_session_user", miss_the_finish),
    ):
        await _logout(person, "sid-a")
        await _until(lambda: _no_retries())

    assert len(peeks) == 3
    await _assert_signed_out(sio, "sid-b", person)


@pytest.mark.asyncio
async def test_a_finish_leaves_a_socket_signed_in_again_since(
    person, sio, live_rate_limiter, quick_retries
):
    """What it holds then is the new session's, as for the named tab reached."""
    await _open_socket("sid-a", person, THIS_BROWSER)
    await _open_socket("sid-b", person, THIS_BROWSER)
    cut_off, _ = _cut_socket_rooms("sid-b", live_rate_limiter)

    with cut_off:
        await _logout(person, "sid-a")
        assert eviction._retries
        live_rate_limiter.out_of_reach = False
        # Signed in again, with a newer token, before the retry ran.
        await _open_socket("sid-b", person, THIS_BROWSER + timedelta(seconds=5))
        sio.leave_room.reset_mock()
        sio.emit.reset_mock()
        await _until(lambda: _no_retries())

    assert _left(sio, "sid-b") == set()
    assert _told_signed_out(sio) == []
    assert (await get_session_user("sid-b"))["user_id"] == person.id
    assert RESOURCE_ROOM in await room_tracker.socket_rooms("sid-b")


def _cut_user_leave(live_rate_limiter):
    """
    ``room_tracker.leave``, the account's membership of a room, meeting Redis
    out of reach once; Redis then stays out of reach until the test lets it
    answer.
    """
    leave = room_tracker.leave
    missed: list[str] = []

    async def cut(user_id, room):
        if not missed:
            missed.append(room)
            live_rate_limiter.out_of_reach = True
            raise RedisConnectionError("Connection refused.")
        return await leave(user_id, room)

    return patch.object(room_tracker, "leave", cut), missed


@pytest.mark.asyncio
async def test_an_eviction_cut_off_after_its_sockets_left_drops_the_account_s_rooms(
    person, sio, live_rate_limiter, async_session_factory, quick_retries
):
    """
    The socket had left the rooms, and its record with them, so the retry
    found nothing to leave: the account stayed in them, for notification
    routing, until their records lapsed.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await subscribe("sid-a", OTHER_ROOM)
    await _set_active(async_session_factory, person, False)
    cut_off, missed = _cut_user_leave(live_rate_limiter)

    with cut_off:
        assert await evict_ended_sessions(person.id) == 0
        assert missed
        # The socket has left them, its record too (in the stub: Redis does
        # not answer yet).
        assert live_rate_limiter.sets[storage_config.socket_rooms_key("sid-a")] == {
            f"user-{person.id}"
        }
        live_rate_limiter.out_of_reach = False
        await _until(lambda: _no_retries())

    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)
    assert await room_tracker.is_in_room(person.id, f"user-{person.id}")


@pytest.mark.asyncio
async def test_an_eviction_cut_off_after_its_last_socket_was_forgotten_drops_its_rooms(
    person, sio, live_rate_limiter, async_session_factory, quick_retries
):
    """
    The cut attempt took the account's only socket out of the index itself (its
    session was lost), so the retry found no socket on record and returned
    before it dropped the rooms it carried: the account stayed in them, for
    notification routing, until their records lapsed.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await subscribe("sid-a", OTHER_ROOM)
    await redis_storage_client.client.delete(storage_config.session_key("sid-a", "/"))
    await _set_active(async_session_factory, person, False)
    cut_off, missed = _cut_user_leave(live_rate_limiter)

    with cut_off:
        assert await evict_ended_sessions(person.id) == 0
        assert missed
        live_rate_limiter.out_of_reach = False
        await _until(lambda: _no_retries())

    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)


@pytest.mark.asyncio
async def test_an_eviction_kept_over_a_cut_one_carries_its_rooms(
    person, sio, live_rate_limiter, async_session_factory, quick_retries
):
    """A second eviction of the account, kept before the retry ran, replaces it."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await _set_active(async_session_factory, person, False)
    cut_off, _ = _cut_user_leave(live_rate_limiter)

    with cut_off:
        await evict_ended_sessions(person.id)
        # Redis still out of reach: kept again, under the same key.
        await evict_ended_sessions(person.id)
        assert list(eviction._retries) == [("evict", person.id)]
        live_rate_limiter.out_of_reach = False
        await _until(lambda: _no_retries())

    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


# --- The renewal's hourly check of the account ---


def _user_reads() -> tuple[list[str], object]:
    """A list of the statements the backend's engine runs that read users."""
    from sqlalchemy import event

    from mascope_backend import db

    engine = db.ASYNC_SESSION_MAKER.kw["bind"].sync_engine
    reads: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany):
        if (
            statement.lstrip().upper().startswith("SELECT")
            and 'FROM "user"' in statement
        ):
            reads.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    return reads, lambda: event.remove(engine, "before_cursor_execute", before)


async def _deny(async_session_factory, user: User, how: str) -> None:
    async with async_session_factory() as session:
        stored = await session.get(User, user.id)
        if how == "disabled":
            stored.is_active = False
        elif how == "held":
            stored.must_change_password = True
        elif how == "revoked":
            stored.sessions_revoked_at = datetime.now(timezone.utc)
        else:
            await session.execute(
                delete(AccessToken).where(AccessToken.user_id == user.id)
            )
            await session.delete(stored)
        await session.commit()


@pytest.mark.parametrize("how", ["disabled", "held", "revoked", "deleted"])
@pytest.mark.asyncio
async def test_a_lost_eviction_is_caught_up_at_the_socket_s_renewal(
    person, sio, live_rate_limiter, async_session_factory, monkeypatch, how
):
    """
    The eviction Redis missed was kept by the worker that tried it, which
    stopped before Redis answered; the socket, on a worker that runs on, used
    to keep its rooms until it reconnected or its token expired.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await _deny(async_session_factory, person, how)
    live_rate_limiter.out_of_reach = True
    assert await evict_ended_sessions(person.id) == 0
    # The worker that kept it stops, and drops it.
    await stop_sign_out_retries()
    live_rate_limiter.out_of_reach = False
    assert RESOURCE_ROOM in await room_tracker.socket_rooms("sid-a")

    # The worker holding the socket renews it.
    monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
    session_store.start_session_renewal("sid-a")
    await _until(lambda: _rooms_left("sid-a"))

    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.parametrize("token_id", ["an id", "no id"])
@pytest.mark.asyncio
async def test_a_lost_sign_out_is_caught_up_at_the_socket_s_renewal(
    person, sio, monkeypatch, token_id
):
    """
    A logout whose sockets were not signed out (the worker that kept it for
    Redis stopped) leaves its mark in the record of ended sessions. It used to
    leave none, and the browser's other tabs kept their rooms for days.
    """
    strategy = auth_backend_jwt.get_strategy()
    if token_id == "an id":
        token = await strategy.write_token(person)
    else:
        token = _token(person, datetime.now(timezone.utc))
    await _connect_with("sid-a", person, token)
    # Another browser of the account, which the logout does not concern.
    await _connect_with("sid-b", person, await strategy.write_token(person))

    with patch(
        "mascope_backend.api.new.auth.login.sign_out_session", AsyncMock()
    ) as lost:
        async with _cookie_client(token) as client:
            assert (await client.post("/api/auth/logout")).status_code == 204
    lost.assert_awaited_once()
    assert RESOURCE_ROOM in await room_tracker.socket_rooms("sid-a")

    monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
    session_store.start_session_renewal("sid-a")
    await _until(lambda: _rooms_left("sid-a"))

    assert _left(sio, "sid-a") == {RESOURCE_ROOM, SIGNED_IN_ROOM}
    assert _left(sio, "sid-b") == set()


@pytest.mark.asyncio
async def test_the_renewal_keeps_a_socket_its_account_lets_read(
    person, sio, monkeypatch
):
    """And reads the account once a tick, which is all it costs."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    claim = session_store.renew_socket_claim
    ticks: list[str] = []

    async def tick(sid):
        ticks.append(sid)
        return await claim(sid)

    reads, stop_counting = _user_reads()
    try:
        with (
            patch.object(session_store, "renew_socket_claim", tick),
            captured_logs(level="DEBUG") as records,
        ):
            monkeypatch.setattr(storage_config, "session_renewal_interval", 0.05)
            session_store.start_session_renewal("sid-a")

            async def three_ticks() -> bool:
                return len(ticks) >= 3

            await _until(three_ticks)
            await stop_session_renewal("sid-a")
    finally:
        stop_counting()

    # A tick cancelled before its read is the one it may be short of.
    assert len(ticks) - 1 <= len(reads) <= len(ticks)
    assert not [r for r in records if "at its renewal" in r["message"]]
    sio.leave_room.assert_not_awaited()
    assert await room_tracker.socket_rooms("sid-a") == {
        RESOURCE_ROOM,
        SIGNED_IN_ROOM,
        f"user-{person.id}",
    }


@pytest.mark.asyncio
async def test_the_renewal_does_not_evict_a_held_socket_again(
    person, sio, async_session_factory, monkeypatch
):
    """Once a socket holds its own room alone, there is nothing to evict."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await _set_active(async_session_factory, person, False)
    await evict_ended_sessions(person.id)
    evictions = AsyncMock(wraps=evict_ended_sessions)

    with (
        patch("mascope_backend.socket.eviction.evict_ended_sessions", evictions),
        captured_logs(level="DEBUG") as records,
    ):
        monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
        session_store.start_session_renewal("sid-a")
        await asyncio.sleep(0.1)
        await stop_session_renewal("sid-a")

    evictions.assert_not_awaited()
    assert not [r for r in records if "at its renewal" in r["message"]]


# --- The renewal holds a socket with no session to having no rooms ---


@pytest.fixture
def renew_quickly(monkeypatch):
    """
    Start a socket's renewal ticking, and the check reading again, every
    hundredth of a second.

    Set only then: the renewal a connect started sleeps out the interval it
    had, so nothing ticks while the test sets the socket up.
    """

    def start(sid: str) -> None:
        monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
        monkeypatch.setattr(storage_config, "sessionless_check_pause", 0.01)
        session_store.start_session_renewal(sid)

    return start


async def _forgotten(sid: str) -> bool:
    return await room_tracker.socket_rooms(sid) == set()


def _sessionless_warnings(records) -> list[str]:
    return [
        r["message"]
        for r in records
        if r["level"].name == "WARNING"
        and "room(s) with no session; signing" in r["message"]
    ]


@pytest.mark.asyncio
async def test_a_socket_whose_cut_sign_out_was_lost_leaves_its_rooms_at_its_renewal(
    person, sio, live_rate_limiter, quick_retries, renew_quickly
):
    """
    Redis cut the logout's sign-out off after it cleared the socket's session,
    and the worker that kept it stopped before Redis answered. The socket, on
    a worker that runs on, used to keep its rooms until it reconnected: with
    no session, neither its token's expiry nor the account check reached it.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    cut_off, missed = _cut_socket_rooms("sid-a", live_rate_limiter)
    with cut_off:
        await _logout(person, "sid-a")
    assert missed == ["sid-a"]
    await stop_sign_out_retries()
    live_rate_limiter.out_of_reach = False
    assert not await has_session("sid-a")
    assert RESOURCE_ROOM in await room_tracker.socket_rooms("sid-a")
    assert _told_signed_out(sio) == []

    with captured_logs(level="DEBUG") as records:
        renew_quickly("sid-a")
        await _until(lambda: _forgotten("sid-a"))
        await stop_session_renewal("sid-a")

    await _assert_signed_out(sio, "sid-a", person)
    assert sio.held["sid-a"] == set()
    assert _told_signed_out(sio) == ["sid-a"]
    assert len(_sessionless_warnings(records)) == 1


@pytest.mark.parametrize("tabs", ["one", "two"])
@pytest.mark.asyncio
async def test_a_socket_with_no_session_gives_up_the_account_s_rooms(
    person, sio, renew_quickly, tabs
):
    """
    Its record names its own user room, so the account's membership of its
    rooms goes as on a disconnect: kept where another tab still holds it.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    if tabs == "two":
        await _open_socket("sid-b", person, THIS_BROWSER)
    # What a sign-out cut off right after it cleared the session leaves.
    await clear_user_session("sid-a")
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)

    renew_quickly("sid-a")
    await _until(lambda: _forgotten("sid-a"))

    assert _left(sio, "sid-a") == {RESOURCE_ROOM, SIGNED_IN_ROOM, f"user-{person.id}"}
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM) == (tabs == "two")


@pytest.mark.parametrize("reading", ["record", "server"])
@pytest.mark.asyncio
async def test_a_socket_with_no_session_leaves_the_rooms_either_reading_names(
    person, sio, renew_quickly, reading
):
    """
    Its record in Redis and the rooms this worker's server holds it in are
    read both: what one has lost, the other still names.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await clear_user_session("sid-a")
    if reading == "record":
        sio.held["sid-a"] = set()
    else:
        await room_tracker.forget_socket("sid-a")

    renew_quickly("sid-a")
    await _until(_told_signed_out_to("sid-a", sio))
    await stop_session_renewal("sid-a")

    assert _left(sio, "sid-a") == {RESOURCE_ROOM, SIGNED_IN_ROOM, f"user-{person.id}"}
    assert await room_tracker.socket_rooms("sid-a") == set()


def _told_signed_out_to(sid: str, sio):
    async def told() -> bool:
        return sid in _told_signed_out(sio)

    return told


@pytest.mark.asyncio
async def test_a_socket_that_has_not_signed_in_is_left_alone_at_its_renewal(
    sio, renew_quickly
):
    """A tab on the sign-in screen: no session, and no room but its own sid's."""
    assert await connect("sid-anon", {})
    checks = AsyncMock(wraps=eviction.sign_out_sessionless_socket)

    with (
        patch.object(eviction, "sign_out_sessionless_socket", checks),
        captured_logs(level="DEBUG") as records,
    ):
        renew_quickly("sid-anon")
        await _until(_awaited(checks, 3))
        await stop_session_renewal("sid-anon")

    sio.leave_room.assert_not_awaited()
    sio.emit.assert_not_awaited()
    assert not _sessionless_warnings(records)


def _awaited(mock: AsyncMock, times: int):
    async def enough() -> bool:
        return mock.await_count >= times

    return enough


@pytest.mark.asyncio
async def test_a_socket_with_no_session_waits_for_redis(
    person, sio, live_rate_limiter, renew_quickly
):
    """
    Out of reach at the tick, the session is not known to be absent, and the
    socket is not looked at; the tick after Redis answers takes it out.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await clear_user_session("sid-a")
    checks = AsyncMock(wraps=eviction.sign_out_sessionless_socket)
    claim = session_store.renew_socket_claim
    ticks: list[str] = []

    async def tick(sid):
        ticks.append(sid)
        return await claim(sid)

    with (
        patch.object(eviction, "sign_out_sessionless_socket", checks),
        patch.object(session_store, "renew_socket_claim", tick),
    ):
        live_rate_limiter.out_of_reach = True
        renew_quickly("sid-a")

        async def three_ticks() -> bool:
            return len(ticks) >= 3

        await _until(three_ticks)
        checks.assert_not_awaited()
        sio.leave_room.assert_not_awaited()
        sio.emit.assert_not_awaited()

        live_rate_limiter.out_of_reach = False
        await _until(lambda: _forgotten("sid-a"))

    assert _left(sio, "sid-a") == {RESOURCE_ROOM, SIGNED_IN_ROOM, f"user-{person.id}"}
    assert _told_signed_out(sio) == ["sid-a"]


@pytest.mark.asyncio
async def test_a_check_redis_cuts_off_stops_and_the_next_tick_finishes_it(
    person, sio, live_rate_limiter, renew_quickly
):
    """It never raises: the renewal carries on, and its next tick does it."""
    await _open_socket("sid-a", person, THIS_BROWSER)
    await clear_user_session("sid-a")
    read = eviction.has_session
    reads: list[str] = []

    async def has_session_cut_once(sid, *args):
        reads.append(sid)
        if len(reads) == 1:
            live_rate_limiter.out_of_reach = True
            try:
                return await read(sid, *args)
            finally:
                live_rate_limiter.out_of_reach = False
        return await read(sid, *args)

    with (
        patch.object(eviction, "has_session", has_session_cut_once),
        captured_logs(level="DEBUG") as records,
    ):
        renew_quickly("sid-a")
        await _until(lambda: _forgotten("sid-a"))
        task = session_store._renewal_tasks["sid-a"]
        await stop_session_renewal("sid-a")

    assert len(reads) >= 2
    assert task.cancelled()
    assert _left(sio, "sid-a") == {RESOURCE_ROOM, SIGNED_IN_ROOM, f"user-{person.id}"}
    assert _told_signed_out(sio) == ["sid-a"]
    assert len(_sessionless_warnings(records)) == 1
    # The cut read is a quiet warning, kept out of monitoring.
    assert not [r for r in records if r["level"].name == "ERROR"]


@pytest.mark.asyncio
async def test_a_socket_signing_in_meanwhile_keeps_its_rooms(person, sio, monkeypatch):
    """
    Sign-in clears the socket's session before it saves the new one, maybe on
    another worker; one saved before the check reads again keeps the socket.
    """
    await _open_socket("sid-a", person, THIS_BROWSER)
    await clear_user_session("sid-a")
    monkeypatch.setattr(storage_config, "sessionless_check_pause", 0.2)
    read = eviction.has_session
    waited: list[float] = []

    async def signed_in_meanwhile(sid, *args):
        # Read again only after the pause, which is what lets a sign-in land.
        waited.append(time.monotonic() - started)
        await save_user_session(sid, person, issued_at=int(THIS_BROWSER.timestamp()))
        return await read(sid, *args)

    with (
        patch.object(eviction, "has_session", signed_in_meanwhile),
        captured_logs(level="DEBUG") as records,
    ):
        started = time.monotonic()
        assert await eviction.sign_out_sessionless_socket("sid-a") is False

    assert len(waited) == 1 and waited[0] >= 0.2

    sio.leave_room.assert_not_awaited()
    sio.emit.assert_not_awaited()
    assert await room_tracker.socket_rooms("sid-a") == {
        RESOURCE_ROOM,
        SIGNED_IN_ROOM,
        f"user-{person.id}",
    }
    assert not _sessionless_warnings(records)


@pytest.mark.asyncio
async def test_a_socket_with_a_session_is_not_checked_for_one(
    person, sio, renew_quickly
):
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    checks = AsyncMock(wraps=eviction.sign_out_sessionless_socket)
    held = AsyncMock(wraps=eviction.evict_held_socket)

    with (
        patch.object(eviction, "sign_out_sessionless_socket", checks),
        patch.object(eviction, "evict_held_socket", held),
    ):
        renew_quickly("sid-a")
        await _until(_awaited(held, 3))
        await stop_session_renewal("sid-a")

    checks.assert_not_awaited()
    sio.leave_room.assert_not_awaited()
    sio.emit.assert_not_awaited()
    assert await room_tracker.socket_rooms("sid-a") == {
        RESOURCE_ROOM,
        SIGNED_IN_ROOM,
        f"user-{person.id}",
    }


# --- A maintenance script whose evictions find Redis out of reach ---


@pytest.fixture
def script_window(monkeypatch):
    """Scripts wait up to 200 retry intervals: two seconds with quick retries."""
    monkeypatch.setattr(password_change, "SCRIPT_RETRY_ROUNDS", 200)


def _settled_before(disconnect: AsyncMock) -> list[bool]:
    """Whether nothing was kept, nor tried, each time Redis was disconnected."""
    settled: list[bool] = []
    disconnect.side_effect = lambda: settled.append(
        not eviction._retries and not eviction._retrying()
    )
    return settled


def _messages(records, level: str) -> list[str]:
    return [r["message"] for r in records if r["level"].name == level]


def _miss_once(person: User, asked: list[int], before_retry=None):
    """
    The socket read, missing ``person``'s first one.

    The sweep arms every account the database holds, in the order the database
    returns them, so the person's eviction can be kept first or last.

    :param asked: Where the person's reads are counted.
    :param before_retry: Awaited before the person's read is tried again.
    """
    read = eviction.get_user_socket_sids

    async def miss_person_once(user_id):
        if user_id == person.id:
            asked.append(user_id)
            if len(asked) == 1:
                raise RedisConnectionError("Connection refused.")
            if before_retry is not None:
                await before_retry()
        return await read(user_id)

    return patch(
        "mascope_backend.socket.eviction.get_user_socket_sids", miss_person_once
    )


@pytest.mark.asyncio
async def test_the_script_waits_for_an_eviction_redis_missed(
    person, sio, script_redis, quick_retries, script_window
):
    """It used to disconnect at once, and the kept eviction died with its loop."""
    _, disconnect = script_redis
    settled = _settled_before(disconnect)
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    asked: list[int] = []
    # The retry goes through only once the script waits for it, wherever the
    # sweep's order put the person: kept still, it is what the script waits for.
    waiting = asyncio.Event()
    settle = eviction.settle_sign_out_retries

    async def settle_seen(timeout):
        waiting.set()
        return await settle(timeout)

    with (
        _miss_once(person, asked, before_retry=waiting.wait),
        patch.object(password_change, "settle_sign_out_retries", settle_seen),
        captured_logs(level="DEBUG") as records,
    ):
        await sweep_script.run_require_password_change()

    assert len(asked) == 2
    await _assert_evicted(sio, "sid-a", person)
    assert settled == [True]
    warnings = _messages(records, "WARNING")
    assert any(m.startswith("1 eviction(s) found Redis out of reach") for m in warnings)
    infos = _messages(records, "INFO")
    assert "Evictions that went through on a retry: 1 of 1" in infos
    assert "Open sessions are moved to the password screen at once." in infos
    assert not _messages(records, "ERROR")


@pytest.mark.asyncio
async def test_the_script_counts_an_eviction_retried_before_it_waits(
    person, sio, script_redis, quick_retries, script_window
):
    """
    A kept eviction is tried again as soon as Redis answers, which can be while
    the script still notifies the other accounts. It went unsaid, as nothing was
    left to wait for, when the person came first in the sweep's order.
    """
    _, disconnect = script_redis
    settled = _settled_before(disconnect)
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    asked: list[int] = []
    reload = password_change.emit_record_reload

    async def reload_once_retried(**kwargs):
        # The last call of the notifying loop, before the script waits.
        async def retried() -> bool:
            return not eviction._retries

        await _until(retried)
        return await reload(**kwargs)

    with (
        _miss_once(person, asked),
        patch.object(password_change, "emit_record_reload", reload_once_retried),
        captured_logs(level="DEBUG") as records,
    ):
        await sweep_script.run_require_password_change()

    assert len(asked) == 2
    await _assert_evicted(sio, "sid-a", person)
    assert settled == [True]
    warnings = _messages(records, "WARNING")
    assert not [m for m in warnings if "waiting up to" in m]
    infos = _messages(records, "INFO")
    assert "Evictions that went through on a retry: 1 of 1" in infos
    assert "Open sessions are moved to the password screen at once." in infos
    assert not _messages(records, "ERROR")


@pytest.mark.parametrize("script", ["require", "clear"])
@pytest.mark.asyncio
async def test_the_script_says_what_it_drops(
    script,
    person,
    sio,
    script_redis,
    live_rate_limiter,
    async_session_factory,
    quick_retries,
):
    """
    Redis answered the script's connect, then went: the operator is told the
    sockets keep their rooms, not that the open sessions moved at once.
    """
    _, disconnect = script_redis
    settled = _settled_before(disconnect)
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    if script == "clear":
        await _hold(async_session_factory, person)
    run = (
        sweep_script.run_require_password_change
        if script == "require"
        else clear_script.run_clear
    )

    live_rate_limiter.out_of_reach = True
    kept: list[tuple] = []
    settle = eviction.settle_sign_out_retries

    async def settle_seen(timeout):
        kept.extend(eviction._retries)
        return await settle(timeout)

    with (
        patch.object(password_change, "settle_sign_out_retries", settle_seen),
        captured_logs(level="DEBUG") as records,
    ):
        await run()

    sio.leave_room.assert_not_awaited()
    assert settled == [True]
    # The sweep arms every account the database holds, each one kept.
    eviction_keys = [k for k in kept if k[0] == "evict"]
    dropped = len(eviction_keys)
    assert ("evict", person.id) in eviction_keys
    errors = _messages(records, "ERROR")
    assert any(m.startswith(f"Dropped {dropped} eviction(s)") for m in errors)
    warnings = _messages(records, "WARNING")
    # The monitoring line a worker's shutdown writes, too.
    assert any(m.startswith(f"Dropped {dropped} sign-out(s)") for m in warnings)
    assert any(m.startswith("Redis could not be reached for every") for m in warnings)
    assert not [m for m in _messages(records, "INFO") if "at once" in m]


@pytest.mark.asyncio
async def test_notifying_from_a_script_reports_a_dropped_eviction(
    person, sio, script_redis, live_rate_limiter, quick_retries
):
    live_rate_limiter.out_of_reach = True

    assert not await password_change.notify_password_change_from_script(
        [person.id], required=True
    )
    assert eviction._retries == {}


@pytest.mark.asyncio
async def test_notifying_from_a_script_reports_a_retried_eviction_as_done(
    person, sio, script_redis, quick_retries, script_window
):
    sids = AsyncMock(side_effect=[RedisConnectionError("Connection refused."), set()])

    with patch("mascope_backend.socket.eviction.get_user_socket_sids", sids):
        assert await password_change.notify_password_change_from_script(
            [person.id], required=True
        )
    assert sids.await_count == 2


# --- The signed-in room the room-less broadcasts go to ---


def _entered(sio, sid: str) -> set[str]:
    """The rooms ``sid`` was put in."""
    return {args[1] for args, _ in sio.enter_room.await_args_list if args[0] == sid}


async def _hold(async_session_factory, user: User) -> None:
    """Arm the forced password change on ``user``, as the sweep does."""
    async with async_session_factory() as session:
        stored = await session.get(User, user.id)
        stored.must_change_password = True
        await session.commit()


async def _login(sid: str, user: User) -> None:
    """Sign in through the login route, as the SPA does, naming its socket."""
    async with AsyncClient(
        transport=ASGITransport(app=fast), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/api/auth/login",
            data={"username": user.email, "password": ORIGINAL_PASSWORD},
            headers={"X-SID": sid},
        )
    assert resp.status_code in (200, 204), resp.text
    assert (await get_session_user(sid))["user_id"] == user.id


@pytest.mark.asyncio
async def test_a_socket_that_has_not_signed_in_hears_no_broadcast(sio):
    """The SPA connects before its login form; that socket is in no room."""
    assert await connect("sid-anon", {})
    assert await connect(
        "sid-bad", {"HTTP_COOKIE": f"{auth_settings.COOKIE_NAME}=not.a.token"}
    )

    sio.enter_room.assert_not_awaited()
    assert await room_tracker.socket_rooms("sid-anon") == set()
    assert await room_tracker.socket_rooms("sid-bad") == set()


@pytest.mark.asyncio
async def test_a_socket_connecting_with_a_session_hears_broadcasts(person, sio):
    cookie = f"{auth_settings.COOKIE_NAME}={_token(person, datetime.now(timezone.utc))}"
    assert await connect("sid-a", {"HTTP_COOKIE": cookie})

    assert _entered(sio, "sid-a") == {SIGNED_IN_ROOM}
    # On record, so eviction on any worker knows to take it away.
    assert await room_tracker.socket_rooms("sid-a") == {SIGNED_IN_ROOM}


@pytest.mark.asyncio
async def test_a_socket_signed_in_at_login_hears_broadcasts(person, sio):
    assert await connect("sid-a", {})
    sio.enter_room.assert_not_awaited()

    await _login("sid-a", person)

    assert _entered(sio, "sid-a") == {SIGNED_IN_ROOM}
    assert await room_tracker.socket_rooms("sid-a") == {SIGNED_IN_ROOM}


@pytest.mark.asyncio
async def test_a_held_account_hears_no_broadcast(person, sio, async_session_factory):
    """Held at the password screen, at connect and at sign-in alike."""
    await _hold(async_session_factory, person)
    cookie = f"{auth_settings.COOKIE_NAME}={_token(person, datetime.now(timezone.utc))}"
    assert await connect("sid-a", {"HTTP_COOKIE": cookie})
    assert await get_session_user("sid-a"), "the socket did not authenticate"
    assert await connect("sid-b", {})
    await _login("sid-b", person)

    sio.enter_room.assert_not_awaited()
    assert await room_tracker.socket_rooms("sid-a") == set()
    assert await room_tracker.socket_rooms("sid-b") == set()


@pytest.mark.asyncio
async def test_a_held_account_hears_broadcasts_once_it_changes_its_password(
    person, sio, async_session_factory, monkeypatch
):
    """
    A tab whose session outlives the change is let back in; an older one is not.

    Only a session opened within the cutoff's tolerance outlives it. That is a
    second, which a slow run can spend before the change, so it is a minute here.
    """
    monkeypatch.setattr(
        "mascope_backend.api.new.auth.sessions.SESSION_CUTOFF_TOLERANCE",
        timedelta(minutes=1),
    )
    await _hold(async_session_factory, person)
    now = datetime.now(timezone.utc)
    for sid, issued in (("sid-fresh", now), ("sid-old", now - LONG_AGO)):
        cookie = f"{auth_settings.COOKIE_NAME}={_token(person, issued)}"
        assert await connect(sid, {"HTTP_COOKIE": cookie})
    sio.enter_room.assert_not_awaited()

    async with _cookie_client(_token(person, now)) as client:
        resp = await client.patch(
            "/api/users/me/creds",
            json={
                "current_password": ORIGINAL_PASSWORD,
                "new_password": COMPLIANT_PASSWORD,
                "verify_new_password": COMPLIANT_PASSWORD,
            },
        )
    assert resp.status_code == 200, resp.text

    assert _entered(sio, "sid-fresh") == {SIGNED_IN_ROOM}
    assert await room_tracker.socket_rooms("sid-fresh") == {SIGNED_IN_ROOM}
    assert _entered(sio, "sid-old") == set()


@pytest.mark.asyncio
async def test_a_socket_failing_to_sign_in_again_stops_hearing_broadcasts(person, sio):
    """A failed attempt clears the earlier session, and the room goes with it."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc))

    with pytest.raises(SocketUnauthenticatedError):
        await authenticate_socket_connection(
            sid="sid-a", token="not.a.token", minimum_role="guest"
        )

    assert _left(sio, "sid-a") == {SIGNED_IN_ROOM}
    assert SIGNED_IN_ROOM not in await room_tracker.socket_rooms("sid-a")


# --- The index ---


@pytest.mark.asyncio
async def test_the_index_follows_connect_and_disconnect(person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _open_socket("sid-b", person, datetime.now(timezone.utc))
    assert await get_user_socket_sids(person.id) == {"sid-a", "sid-b"}

    await unsubscribe("sid-a", RESOURCE_ROOM)
    assert await room_tracker.socket_rooms("sid-a") == {
        f"user-{person.id}",
        SIGNED_IN_ROOM,
    }

    await disconnect("sid-a")
    assert await get_user_socket_sids(person.id) == {"sid-b"}
    assert await room_tracker.socket_rooms("sid-a") == set()


# --- The user's membership follows the sockets that hold the room ---


@pytest.mark.asyncio
async def test_closing_one_tab_keeps_the_rooms_another_tab_holds(person, sio):
    """
    Notification routing asks whether the user is in a room, not a socket.

    Closing one of two tabs on a workspace must not tell it the user has
    stopped listening there; the room only the closed tab held goes.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await subscribe("sid-a", OTHER_ROOM)
    await _open_socket("sid-b", person, datetime.now(timezone.utc))

    await disconnect("sid-a")

    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert await room_tracker.is_in_room(person.id, f"user-{person.id}")
    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)

    await disconnect("sid-b")

    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, f"user-{person.id}")


@pytest.mark.asyncio
async def test_leaving_a_room_in_one_tab_keeps_it_while_another_holds_it(person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _open_socket("sid-b", person, datetime.now(timezone.utc))

    await unsubscribe("sid-a", RESOURCE_ROOM)
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)

    await unsubscribe("sid-b", RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    # The tabs' other rooms are theirs still.
    assert await room_tracker.is_in_room(person.id, f"user-{person.id}")


@pytest.mark.asyncio
async def test_leaving_a_room_in_the_only_tab_keeps_its_other_rooms(person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await subscribe("sid-a", OTHER_ROOM)

    await unsubscribe("sid-a", RESOURCE_ROOM)

    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert await room_tracker.is_in_room(person.id, OTHER_ROOM)


@pytest.mark.asyncio
async def test_a_socket_gone_without_a_disconnect_holds_no_room(person, sio):
    """A worker that died ran no disconnect; its room record may outlive it."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _open_socket("sid-dead", person, datetime.now(timezone.utc))
    await subscribe("sid-dead", OTHER_ROOM)
    await stop_session_renewal("sid-dead")
    await redis_storage_client.client.delete(
        storage_config.session_key("sid-dead", "/")
    )
    await _open_socket("sid-b", person, datetime.now(timezone.utc))

    await unsubscribe("sid-a", RESOURCE_ROOM)
    await unsubscribe("sid-b", RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)

    await disconnect("sid-a")
    await disconnect("sid-b")
    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)
    assert not await room_tracker.is_in_room(person.id, f"user-{person.id}")


async def _strand(sid: str, worker: str = "a-worker-that-died") -> None:
    """
    Leave ``sid`` as an unclean worker death does: session and records intact.

    Its worker ran no disconnect, so only the worker's heartbeat is gone.
    """
    await stop_session_renewal(sid)
    await redis_storage_client.client.setex(
        storage_config.socket_worker_key(sid), storage_config.session_ttl, worker
    )


@pytest.mark.asyncio
async def test_a_socket_its_dead_worker_left_holds_no_room(person, sio):
    """
    A dead worker's sockets keep their sessions for up to a day.

    The user's last real tab closing must still clear every room, or
    notification routing keeps emitting to rooms no tab of theirs is in.
    """
    await _open_socket("sid-ghost", person, datetime.now(timezone.utc))
    await subscribe("sid-ghost", OTHER_ROOM)
    await _strand("sid-ghost")
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    assert await get_session_user("sid-ghost"), "the ghost lost its session"

    await disconnect("sid-a")

    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)
    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, f"user-{person.id}")


@pytest.mark.asyncio
async def test_leaving_a_room_a_dead_worker_s_socket_was_in_leaves_it(person, sio):
    await _open_socket("sid-ghost", person, datetime.now(timezone.utc))
    await _strand("sid-ghost")
    await _open_socket("sid-a", person, datetime.now(timezone.utc))

    await unsubscribe("sid-a", RESOURCE_ROOM)

    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_a_socket_on_another_running_worker_holds_its_rooms(person, sio):
    """Liveness is the holding worker's heartbeat, not this worker's."""
    await _open_socket("sid-b", person, datetime.now(timezone.utc))
    await subscribe("sid-b", OTHER_ROOM)
    await _strand("sid-b", worker="another-worker")
    await redis_storage_client.client.setex(
        storage_config.worker_key("another-worker"), storage_config.worker_ttl, "1"
    )
    await _open_socket("sid-a", person, datetime.now(timezone.utc))

    await disconnect("sid-a")

    assert await room_tracker.is_in_room(person.id, OTHER_ROOM)
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_a_disconnect_drops_the_socket_s_worker_record(person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    assert await socket_is_held("sid-a")

    await disconnect("sid-a")

    assert not await redis_storage_client.client.exists(
        storage_config.socket_worker_key("sid-a")
    )


@pytest.mark.asyncio
async def test_a_socket_signing_in_after_a_day_signed_out_is_held(
    person, sio, monkeypatch
):
    """
    The holding worker writes the socket's worker record again on every tick.

    A tab signed out for longer than the record's TTL loses it, and a session
    read can only refresh a key that is there. Without the re-write, signing in
    again through the login route would leave a live socket reading as a ghost.
    """
    monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
    assert await connect("sid-late", {})
    # The day passes with no session to refresh anything.
    await redis_storage_client.client.delete(
        storage_config.socket_worker_key("sid-late")
    )
    await authenticate_socket_connection(
        sid="sid-late",
        token=_token(person, datetime.now(timezone.utc)),
        minimum_role="guest",
    )

    await asyncio.sleep(0.05)

    assert await socket_is_held("sid-late")


@pytest.mark.asyncio
async def test_the_worker_heartbeat_is_renewed_and_removed_on_shutdown(
    person, sio, live_rate_limiter, monkeypatch
):
    """
    The heartbeat lives exactly as long as the worker.

    It is refreshed while the worker runs, well inside its TTL, and a clean
    shutdown removes it, so a socket whose disconnect did not run reads as
    gone at once.
    """
    monkeypatch.setattr(storage_config, "worker_renewal_interval", 0.01)
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    beats: list[str] = []
    setex = live_rate_limiter.setex

    async def recording_setex(key: str, seconds: int, value: str) -> bool:
        beats.append(key)
        return await setex(key, seconds, value)

    live_rate_limiter.setex = recording_setex
    await asyncio.sleep(0.05)

    worker_key = storage_config.worker_key(worker_store.worker_id())
    assert beats.count(worker_key) >= 2
    assert await socket_is_held("sid-a")

    await stop_worker_heartbeat()

    assert not await live_rate_limiter.exists(worker_key)
    assert not await socket_is_held("sid-a")


@pytest.mark.asyncio
async def test_the_last_tab_closing_clears_every_room_of_the_user(person, sio):
    """Including a membership no socket's room record names (a lapsed record)."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await room_tracker.join(person.id, OTHER_ROOM)

    await disconnect("sid-a")

    assert not await room_tracker.is_in_room(person.id, OTHER_ROOM)
    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


def _yield_at_every_call(redis) -> None:
    """
    Make each Redis command of the in-memory stub yield to the event loop.

    Two handlers awaited together then interleave at every command, as two
    workers sharing one Redis do.
    """
    for name in ("get", "exists", "setex", "delete", "sadd", "srem", "smembers"):
        command = getattr(redis, name)

        async def yielding(*args, _command=command, **kwargs):
            await asyncio.sleep(0)
            return await _command(*args, **kwargs)

        setattr(redis, name, yielding)


@pytest.mark.asyncio
async def test_two_tabs_closing_at_once_clear_every_room(
    person, sio, live_rate_limiter
):
    """
    Closing the browser window disconnects both tabs at the same moment.

    Neither may count the other as still holding the rooms, or the user stays
    in every room with no tab open.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _open_socket("sid-b", person, datetime.now(timezone.utc))
    _yield_at_every_call(live_rate_limiter)

    await asyncio.gather(disconnect("sid-a"), disconnect("sid-b"))

    assert not await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert not await room_tracker.is_in_room(person.id, f"user-{person.id}")


@pytest.mark.asyncio
async def test_a_tab_leaving_a_room_another_is_entering_keeps_the_user_in_it(
    person, sio
):
    """
    Subscribe records the socket's room before the user's membership.

    An unsubscribe in another tab that runs between the two writes then finds
    the entering socket's hold, or its leave comes before the membership.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _open_socket("sid-b", person, datetime.now(timezone.utc))
    await unsubscribe("sid-b", RESOURCE_ROOM)
    join_socket = room_tracker.join_socket

    async def unsubscribe_meanwhile(sid, room):
        if sid == "sid-b":
            await unsubscribe("sid-a", RESOURCE_ROOM)
        await join_socket(sid, room)

    with patch.object(room_tracker, "join_socket", unsubscribe_meanwhile):
        await subscribe("sid-b", RESOURCE_ROOM)

    assert await room_tracker.socket_rooms("sid-b") >= {RESOURCE_ROOM}
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_a_service_socket_is_not_indexed(person):
    """Service namespaces join no rooms through subscribe; nothing to evict."""
    await save_user_session("sid-svc", person, namespace="/file-converter")
    assert await get_user_socket_sids(person.id) == set()


@pytest.mark.asyncio
async def test_a_tof_agent_disconnecting_keeps_its_users_web_rooms(person, sio):
    """
    A TOF agent signed in as a user holds none of that user's rooms.

    Its disconnect, which follows every reconnect after a network blip, leaves
    the rooms the user's open tab holds, and clears only the agent's session.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await save_user_session("sid-agent", person, namespace="/tof-agent")

    await tof_agent_disconnect("sid-agent")

    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert await room_tracker.is_in_room(person.id, f"user-{person.id}")
    assert await room_tracker.socket_rooms("sid-a") >= {
        RESOURCE_ROOM,
        f"user-{person.id}",
    }
    with pytest.raises(SocketSessionError):
        await get_session_user("sid-agent", namespace="/tof-agent")
    assert await get_session_user("sid-a")


@pytest.mark.asyncio
async def test_a_socket_gone_without_a_disconnect_is_dropped_from_the_index(
    person, sio, async_session_factory
):
    """A worker that died ran no disconnect; its sockets' sessions went with it."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await redis_storage_client.client.sadd(
        storage_config.user_sockets_key(person.id), "sid-dead"
    )
    async with async_session_factory() as session:
        stored = await session.get(User, person.id)
        stored.must_change_password = True
        await session.commit()

    assert await evict_ended_sessions(person.id) == 1
    assert await get_user_socket_sids(person.id) == {"sid-a"}
    assert _left(sio, "sid-dead") == set()


@pytest.mark.asyncio
async def test_eviction_drops_a_socket_its_dead_worker_left(person, sio):
    """
    A dead worker's socket keeps a session subscribe would still admit.

    It holds no room for the user all the same: the room the evicted tab
    leaves goes from the user's membership. The ghost is evicted with it, and
    stays indexed: a worker that only stalled past its heartbeat still holds
    its socket, which the next eviction must find.
    """
    now = datetime.now(timezone.utc)
    await _open_socket("sid-ghost", person, now)
    await _strand("sid-ghost")
    await _open_socket("sid-old", person, now - LONG_AGO)

    async with _cookie_client(_token(person, now)) as client:
        resp = await client.post("/api/users/me/sign-out-everywhere")
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-old", person)
    assert _left(sio, "sid-ghost") == {RESOURCE_ROOM, SIGNED_IN_ROOM}
    assert await get_user_socket_sids(person.id) == {"sid-old", "sid-ghost"}


@pytest.mark.asyncio
async def test_a_socket_whose_session_lapsed_is_still_evicted(
    owner_client, person, sio
):
    """
    A missing session does not mean a missing socket.

    A socket whose session key is gone (lapsed, or Redis lost it) may still be
    connected and in its rooms on its worker. Nothing says it may keep them, so
    it leaves every recorded room but its own, and drops out of the index.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc) - LONG_AGO)
    await redis_storage_client.client.delete(storage_config.session_key("sid-a", "/"))

    resp = await owner_client.post(
        "/api/users/owner/require-password-change", json={"confirm": True}
    )
    assert resp.status_code == 200, resp.text

    await _assert_evicted(sio, "sid-a", person)
    assert await get_user_socket_sids(person.id) == set()


@pytest.mark.asyncio
async def test_a_socket_that_never_emits_stays_on_record(
    person, sio, live_rate_limiter, monkeypatch
):
    """
    The worker holding a socket keeps its session and records alive.

    The SPA emits nothing but subscribe/unsubscribe, so a tab that only listens
    sends no event that would refresh them. Without the connection's own
    renewal they would lapse a day after its last subscribe, and eviction would
    then miss a socket still connected and still in its rooms. The renewal
    stops with the connection.
    """
    monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    refreshed: list[str] = []
    expire = live_rate_limiter.expire

    async def recording_expire(key: str, seconds: int) -> bool:
        refreshed.append(key)
        return await expire(key, seconds)

    live_rate_limiter.expire = recording_expire
    await asyncio.sleep(0.05)

    assert storage_config.session_key("sid-a", "/") in refreshed
    assert storage_config.user_sockets_key(person.id) in refreshed
    assert storage_config.socket_rooms_key("sid-a") in refreshed

    renewal = session_store._renewal_tasks["sid-a"]
    await disconnect("sid-a")
    assert renewal.cancelled()


@pytest.mark.asyncio
async def test_a_socket_authenticated_at_sign_in_stays_on_record(
    person, sio, live_rate_limiter, monkeypatch
):
    """
    A socket that signs in after it connected is renewed too.

    The SPA connects before sign-in, so ``connect`` finds no cookie and leaves
    the socket unauthenticated; the login route then authenticates it from the
    ``X-SID`` header, on whichever worker serves the request. The renewal
    started at connect, on the worker holding the connection, keeps what it
    saved alive from then on.
    """
    monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
    assert await connect("sid-a", {})
    async with AsyncClient(
        transport=ASGITransport(app=fast), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/api/auth/login",
            data={"username": person.email, "password": ORIGINAL_PASSWORD},
            headers={"X-SID": "sid-a"},
        )
    assert resp.status_code in (200, 204), resp.text
    assert (await get_session_user("sid-a"))["user_id"] == person.id
    await subscribe("sid-a", RESOURCE_ROOM)
    refreshed: list[str] = []
    expire = live_rate_limiter.expire

    async def recording_expire(key: str, seconds: int) -> bool:
        refreshed.append(key)
        return await expire(key, seconds)

    live_rate_limiter.expire = recording_expire
    await asyncio.sleep(0.05)

    assert storage_config.session_key("sid-a", "/") in refreshed
    assert storage_config.user_sockets_key(person.id) in refreshed
    assert storage_config.socket_rooms_key("sid-a") in refreshed

    renewal = session_store._renewal_tasks["sid-a"]
    await disconnect("sid-a")
    assert renewal.cancelled()


@pytest.mark.asyncio
async def test_a_long_lived_socket_stays_on_record(person, sio, live_rate_limiter):
    """
    Every access that keeps the session alive keeps the index and rooms alive.

    Both expire like the session itself, as a safety net for a worker that dies
    without running disconnect. The session's TTL is refreshed on each read (a
    client event, or the connection's renewal); if the index and its room
    record were not, they would lapse under it and eviction would no longer
    find that socket.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    refreshed: list[str] = []
    expire = live_rate_limiter.expire

    async def recording_expire(key: str, seconds: int) -> bool:
        refreshed.append(key)
        return await expire(key, seconds)

    live_rate_limiter.expire = recording_expire
    await get_session_user("sid-a")

    assert storage_config.user_sockets_key(person.id) in refreshed
    assert storage_config.socket_rooms_key("sid-a") in refreshed
    assert storage_config.socket_worker_key("sid-a") in refreshed


# --- A session ends when its token expires ---


async def _expire_session(sid: str, expires_at: float) -> None:
    """Rewrite the token expiry ``sid``'s session recorded."""
    key = storage_config.session_key(sid, "/")
    session = json.loads(await redis_storage_client.client.get(key))
    session["expires_at"] = expires_at
    await redis_storage_client.client.setex(
        key, storage_config.session_ttl, json.dumps(session)
    )


@pytest.mark.asyncio
async def test_a_socket_s_session_keeps_its_token_s_expiry(person, sio):
    token = _token(person, datetime.now(timezone.utc))
    assert await connect(
        "sid-a", {"HTTP_COOKIE": f"{auth_settings.COOKIE_NAME}={token}"}
    )

    claims = jwt.decode(token, options={"verify_signature": False})
    session = await get_session_user("sid-a")
    assert session["issued_at"] == claims["iat"]
    assert session["expires_at"] == claims["exp"]


@pytest.mark.asyncio
async def test_a_socket_is_signed_out_when_its_token_expires(person, sio, monkeypatch):
    """
    The tab is signed out over HTTP once its token expires. Its socket used to
    keep its rooms, the signed-in room among them, for as long as it stayed
    connected, and a logout in a tab signed in again since, with a token of
    another issue time, could not reach it.
    """
    monkeypatch.setattr(storage_config, "session_renewal_interval", 0.01)
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _open_socket("sid-b", person, datetime.now(timezone.utc))

    await _expire_session("sid-a", time.time() - 1)
    await asyncio.sleep(0.05)

    await _assert_signed_out(sio, "sid-a", person)
    sio.enter_room.reset_mock()
    await subscribe("sid-a", OTHER_ROOM)
    sio.enter_room.assert_not_awaited()
    # The tab whose token has not expired carries on.
    assert _left(sio, "sid-b") == set()
    assert await get_session_user("sid-b")
    assert await get_user_socket_sids(person.id) == {"sid-b"}
    assert await room_tracker.is_in_room(person.id, RESOURCE_ROOM)
    assert await room_tracker.is_in_room(person.id, f"user-{person.id}")


@pytest.mark.asyncio
async def test_the_renewal_wakes_at_the_expiry(person, sio, monkeypatch):
    """
    The socket goes when its token does, not at the next regular tick.

    The first tick, an interval after connect, finds the token expiring before
    the second one and wakes at the expiry instead.
    """
    monkeypatch.setattr(storage_config, "session_renewal_interval", 1.0)
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _expire_session("sid-a", time.time() + 1.2)

    await asyncio.sleep(1.5)

    # Without the early wake it would still be signed in until the tick at 2 s.
    await _assert_signed_out(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_a_socket_connected_in_its_token_s_last_interval_goes_at_the_expiry(
    person, sio, monkeypatch
):
    """
    A reload or a reconnect in the token's last interval: the first tick is
    brought forward to the expiry too, not only the ones after it.
    """
    monkeypatch.setattr(storage_config, "session_renewal_interval", 5.0)
    # Whole seconds, as a token carries them; two of them leave room to connect.
    expires = int(time.time()) + 2
    cookie = (
        f"{auth_settings.COOKIE_NAME}="
        f"{_token(person, datetime.now(timezone.utc), datetime.fromtimestamp(expires, timezone.utc))}"
    )
    assert await connect("sid-a", {"HTTP_COOKIE": cookie})
    await subscribe("sid-a", RESOURCE_ROOM)
    await subscribe("sid-a", f"user-{person.id}")

    await asyncio.sleep(expires - time.time() + 0.5)

    # Without it the socket would stay signed in until the first tick at 5 s.
    await _assert_signed_out(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_a_subscribe_after_the_expiry_is_refused(person, sio):
    """Before the renewal has signed the socket out, subscribe holds it."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _expire_session("sid-a", time.time() - 1)
    sio.enter_room.reset_mock()

    await subscribe("sid-a", OTHER_ROOM)

    sio.enter_room.assert_not_awaited()


@pytest.mark.asyncio
async def test_eviction_evicts_a_socket_whose_token_has_expired(person, sio):
    await _open_socket("sid-a", person, datetime.now(timezone.utc))
    await _expire_session("sid-a", time.time() - 1)

    assert await evict_ended_sessions(person.id) == 1

    await _assert_evicted(sio, "sid-a", person)


@pytest.mark.asyncio
async def test_eviction_keeps_a_socket_whose_token_has_not_expired(person, sio):
    """The positive control for the one above."""
    await _open_socket("sid-a", person, datetime.now(timezone.utc))

    assert await evict_ended_sessions(person.id) == 0

    assert _left(sio, "sid-a") == set()


@pytest.mark.asyncio
async def test_a_socket_signed_in_again_is_not_signed_out_at_the_old_expiry(
    person, sio
):
    """
    The renewal read an expired session, and the tab signed in again with a
    newer token before the sign-out ran: the session is read again, and stays.
    """
    await _open_socket("sid-a", person, datetime.now(timezone.utc))

    assert not await sign_out_expired_socket("sid-a", person.id)

    assert _left(sio, "sid-a") == set()
    assert await get_session_user("sid-a")


@pytest.mark.asyncio
async def test_signing_out_at_the_expiry_leaves_another_accounts_socket(
    person, other_person, sio
):
    await _open_socket("sid-a", other_person, datetime.now(timezone.utc))
    await _expire_session("sid-a", time.time() - 1)

    assert not await sign_out_expired_socket("sid-a", person.id)

    assert _left(sio, "sid-a") == set()
    assert await get_session_user("sid-a")
