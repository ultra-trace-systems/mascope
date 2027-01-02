"""
Tests: the forced-password-change gate and the session cutoff on the socket
subscription path.

The REST dependencies refuse an account that owes a password change, but rooms
carry record-sync events with full record data, so the same account must not be
able to keep reading over the socket what the API has started refusing. The same
holds for a socket whose web session has since been ended (the account's
session cutoff moved past the token it authenticated with) or whose account was
disabled.

The handler is wrapped in ``socket_auth``, which swallows exceptions by design -
a bug in this harness would therefore look exactly like a refusal. Every refusal
case here is paired with a case that must join, so a harness that cannot produce
a join at all fails instead of reporting a gate it never exercised.
"""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Import order matters, and only here. Entering the graph through socket.auth
# leaves that package half-built when user_manager.service imports
# authenticate_socket_connection from it, so the handler import below fails on
# its own. Importing the auth stack first lets socket.auth complete once.
import mascope_backend.api.new.auth  # noqa: F401
from mascope_backend.socket.events.handlers.default.subscription import subscribe
from mascope_backend.socket.storage import redis_storage_client
from mascope_backend.socket.storage.config import storage_config


_HANDLER = "mascope_backend.socket.events.handlers.default.subscription"
_DECORATORS = "mascope_backend.socket.auth.decorators"
_ACL = "mascope_backend.api.new.workspaces.dependencies.user_can_subscribe_to_room"

#: Comfortably above any configured role threshold, so the decorator's role
#: check never becomes the reason a subscription is refused.
_ROLE_ID = 1000

USER_ID = 42
RESOURCE_ROOM = "some-sample-batch-id"
OWN_ROOM = f"user-{USER_ID}"


class _FakeSession:
    """Async context manager standing in for ``async_session()``."""

    def __init__(self, user):
        self._user = user

    async def __aenter__(self):
        return SimpleNamespace(get=AsyncMock(return_value=self._user))

    async def __aexit__(self, *_):
        return False


#: When the socket's token was issued, for the session-cutoff cases.
ISSUED = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
ISSUED_AT = int(ISSUED.timestamp())


async def _subscribe(
    room: str,
    *,
    must_change_password: bool,
    is_active: bool = True,
    sessions_revoked_at: datetime | None = None,
    password_changed_at: datetime | None = None,
    issued_at: int | None = ISSUED_AT,
    expires_at: int | None = None,
    session_id: str | None = "session-1",
    ended: str | None = None,
):
    """
    Drive ``subscribe`` for a user in the given credential state.

    :param room: Room the client asks to join.
    :param must_change_password: Whether the account owes a password change.
    :param is_active: Whether the account is enabled.
    :param sessions_revoked_at: The account's revocation stamp.
    :param password_changed_at: The account's last password write.
    :param issued_at: The ``iat`` the socket session recorded.
    :param expires_at: The ``exp`` the socket session recorded; a day from now
        unless given.
    :param session_id: The session id the socket session recorded; ``None`` for
        one saved before sessions kept it.
    :param ended: The id of the session a logout has ended.
    :return: The patched ``sio`` mock, for asserting on ``enter_room``.
    """
    user = SimpleNamespace(
        id=USER_ID,
        must_change_password=must_change_password,
        role_id=_ROLE_ID,
        is_active=is_active,
        sessions_revoked_at=sessions_revoked_at,
        password_changed_at=password_changed_at,
        mfa_enabled=False,
        account_type="person",
    )
    if expires_at is None:
        expires_at = int(time.time()) + 86400
    session = {
        "user_id": USER_ID,
        "role_id": _ROLE_ID,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "session_id": session_id,
    }

    async def exists(key):
        return int(ended is not None and key == storage_config.ended_session_key(ended))

    sio = MagicMock()
    sio.enter_room = AsyncMock()
    room_tracker = MagicMock()
    room_tracker.join = AsyncMock()
    room_tracker.join_socket = AsyncMock()

    with (
        patch(f"{_DECORATORS}.get_session_user", AsyncMock(return_value=session)),
        patch(f"{_HANDLER}.get_session_user", AsyncMock(return_value=session)),
        patch(f"{_HANDLER}.sio", sio),
        patch(f"{_HANDLER}.room_tracker", room_tracker),
        patch(_ACL, AsyncMock(return_value=True)),
        patch.object(redis_storage_client, "_client", SimpleNamespace(exists=exists)),
        patch(
            "mascope_backend.db.async_session",
            MagicMock(return_value=_FakeSession(user)),
        ),
    ):
        await subscribe("test-sid", room)

    return sio


# ============= Positive controls: the harness can produce a join =============


@pytest.mark.asyncio
async def test_unflagged_user_joins_a_resource_room():
    """Without this, every assertion below would hold against a dead handler."""
    sio = await _subscribe(RESOURCE_ROOM, must_change_password=False)
    sio.enter_room.assert_awaited_once_with("test-sid", RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_flagged_user_still_joins_its_own_channel():
    """The single exemption: the gated tab hears it is gated, and released."""
    sio = await _subscribe(OWN_ROOM, must_change_password=True)
    sio.enter_room.assert_awaited_once_with("test-sid", OWN_ROOM)


# ============= The gate =============


@pytest.mark.asyncio
async def test_flagged_user_is_refused_a_resource_room():
    sio = await _subscribe(RESOURCE_ROOM, must_change_password=True)
    sio.enter_room.assert_not_awaited()


@pytest.mark.asyncio
async def test_flagged_user_is_refused_another_users_channel():
    """The exemption is this user's own room, not the shape ``user-*``."""
    sio = await _subscribe(f"user-{USER_ID + 1}", must_change_password=True)
    sio.enter_room.assert_not_awaited()


# ============= The session cutoff =============


@pytest.mark.asyncio
async def test_a_session_issued_before_a_revocation_is_refused_a_resource_room():
    sio = await _subscribe(
        RESOURCE_ROOM,
        must_change_password=False,
        sessions_revoked_at=ISSUED + timedelta(minutes=5),
    )
    sio.enter_room.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_session_issued_before_a_password_change_is_refused_a_resource_room():
    sio = await _subscribe(
        RESOURCE_ROOM,
        must_change_password=False,
        password_changed_at=ISSUED + timedelta(minutes=5),
    )
    sio.enter_room.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_session_issued_after_the_cutoff_joins():
    """The positive control for the two above: a cutoff alone refuses nothing."""
    sio = await _subscribe(
        RESOURCE_ROOM,
        must_change_password=False,
        sessions_revoked_at=ISSUED - timedelta(minutes=5),
    )
    sio.enter_room.assert_awaited_once_with("test-sid", RESOURCE_ROOM)


@pytest.mark.asyncio
async def test_a_revoked_session_still_joins_its_own_channel():
    """Where the tab hears that its session is over."""
    sio = await _subscribe(
        OWN_ROOM,
        must_change_password=False,
        sessions_revoked_at=ISSUED + timedelta(minutes=5),
    )
    sio.enter_room.assert_awaited_once_with("test-sid", OWN_ROOM)


@pytest.mark.asyncio
async def test_a_disabled_account_is_refused_a_resource_room():
    sio = await _subscribe(RESOURCE_ROOM, must_change_password=False, is_active=False)
    sio.enter_room.assert_not_awaited()


# ============= The token's expiry =============


@pytest.mark.asyncio
async def test_a_session_whose_token_has_expired_is_refused_a_resource_room():
    """
    The tab is signed out over HTTP once its token expires; its socket's
    session used to subscribe on regardless.
    """
    sio = await _subscribe(
        RESOURCE_ROOM, must_change_password=False, expires_at=int(time.time()) - 1
    )
    sio.enter_room.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_expired_session_still_joins_its_own_channel():
    sio = await _subscribe(
        OWN_ROOM, must_change_password=False, expires_at=int(time.time()) - 1
    )
    sio.enter_room.assert_awaited_once_with("test-sid", OWN_ROOM)


# ============= A session ended by its logout =============


@pytest.mark.parametrize(
    "session_id, ended",
    [
        pytest.param("session-1", "session-1", id="by-its-id"),
        # Saved before sessions kept an id: its account and issue time name it.
        pytest.param(None, f"{USER_ID}:{ISSUED_AT}", id="by-its-issue-time"),
    ],
)
@pytest.mark.asyncio
async def test_a_signed_out_session_is_refused_a_resource_room(session_id, ended):
    sio = await _subscribe(
        RESOURCE_ROOM, must_change_password=False, session_id=session_id, ended=ended
    )
    sio.enter_room.assert_not_awaited()


@pytest.mark.asyncio
async def test_another_session_of_a_signed_out_account_joins():
    sio = await _subscribe(RESOURCE_ROOM, must_change_password=False, ended="session-2")
    sio.enter_room.assert_awaited_once_with("test-sid", RESOURCE_ROOM)
