"""
Holding a live socket to its own room once its session may no longer read.

Subscribe refuses every room but ``user-{id}`` to a socket whose account owes a
password change or the enrolment of a second factor, is disabled, or whose web
session has been ended (the account's session cutoff has moved past the token
the socket authenticated with). That covers every *new* subscription. A socket that subscribed before
the account changed keeps its rooms, though, and record-sync events with full
record data reach it until it disconnects - so whatever changes the account
also evicts its sockets, here.

Eviction is a ``leave_room`` of every room but ``user-{id}``, not a disconnect:
the tab keeps its channel, hears on its own room that its session is over, and
the client's reconnect logic is left as it is. Under the Redis manager a
socket's rooms live in the worker holding the connection; ``leave_room`` for a
socket held elsewhere is published to the workers and applied by the one that
holds it, and the sockets and their rooms are found through the Redis records
kept beside the session (:mod:`mascope_backend.socket.storage`).

The signed-in room the room-less record-sync broadcasts go to
(:mod:`mascope_backend.socket.signed_in`) is one of the rooms an evicted socket
leaves; a socket eviction keeps is put back in it, which is how the tab of an
account released from the password screen hears those broadcasts again.

Only the sockets subscribe would now refuse are evicted - the same comparison,
:func:`socket_hold_reason` - so a session opened since the cutoff carries on.

Access to a single room is checked at subscribe too, and lost while the account
itself stays as it was: its workspace membership is removed, the workspace is
deleted, a dataset moves to a workspace it is not a member of, or its global
role is lowered. :func:`evict_lost_rooms` asks the workspace ACL again about
each room the account's sockets are in, and takes them out of those it would
now refuse. The sockets keep their other rooms.

Signing out ends one web session and moves no cutoff, so eviction, which works
by account and keeps every socket that may still read, cannot reach it.
:func:`sign_out_session` does it, first for the one socket the logout request
names: the tab is no longer signed in, so it leaves every room, its own
``user-{id}`` included, and its session goes. The session cookie is the
browser's, though, so the browser's other tabs are signed out with it, and
their sockets were authenticated with the same token: it then signs out every
socket of the account whose session recorded that token's ``iat``. The issue
time is the session's only mark, to the second, so a sign-in of the same
account in another browser within the same second goes too; that errs towards
signing out, and its tab signs in again.

A web session's token also expires, after ``JWT_EXPIRATION_SECONDS``, and from
then on the tab is signed out over HTTP. Its socket's session keeps the
token's ``exp`` beside its ``iat``: :func:`socket_hold_reason` holds a session
past it, and the renewal that keeps a connected socket's records alive
(:mod:`mascope_backend.socket.storage.sessions`) wakes at the expiry and signs
the socket out with :func:`sign_out_expired_socket`, as a logout would. Without
that, a tab left open past the token's lifetime kept its rooms, and a logout
in a tab that had signed in again since, with a token of another ``iat``,
could not reach it.

Each socket signed out, by a logout or at its token's expiry, hears
:data:`SIGNED_OUT_EVENT` on its own connection. A tab that signed out knows
already, but the browser's other tabs do not: once any tab signs in again the
cookie works for them all, so they would never meet the 401 that shows the
sign-in screen, and would show data with a socket that hears nothing. On the
event the SPA opens a new connection and reads the profile again, which shows
the sign-in screen, or signs the socket in again when the browser holds a
session once more.

An eviction or a sign-out that finds Redis out of reach is not lost: the change
it follows already stands, but the sockets keep their rooms, and once Redis is
back the record-sync events reach them again. So the worker that tried it keeps
it, asks Redis every ``sign_out_retry_interval``, and tries it once more when
Redis answers (:func:`_retry_later`). A retry reads everything again: an
eviction reads the account from the database, so an account enabled again
meanwhile keeps its sockets, and a sign-out finds the session's sockets by its
``iat`` once more. A retry that meets Redis out of reach again is kept again;
one that meets any other fault is not, as trying it again would only meet the
fault again.

What Redis cut off partway is finished, not read again, as what it already
did hides it from a fresh read. A socket's sign-out clears its session and
index entry first, so a socket cut off after that is found by neither: it is
kept by its sid, and the retry signs it out without asking for its session
(:func:`_finish_sign_out`). An eviction cut off after a socket left a room
has lost the room from the socket's record, so it keeps the rooms it left, and
the retry drops the account's membership of them as well.

What a worker keeps is in its memory: a worker that stops before Redis is back
drops it, and says so in monitoring. What is lost so is caught up on by the
renewal that keeps each connected socket alive: once an hour it reads the
account and the record of the sessions a logout ended, and evicts a socket they
no longer let read (:func:`evict_held_socket`). A socket whose sign-out Redis
had cut off partway has lost its session, so neither its token's expiry nor
that check reaches it. The renewal holds it to one rule instead: a web socket
with no session holds no rooms. It finds the socket's session absent and takes
it out of its rooms within the hour (:func:`sign_out_sessionless_socket`).
"""

import asyncio
import os
import re
import time
from collections.abc import Iterable
from functools import partial
from typing import Awaitable, Callable, Optional

from mascope_backend.redis_failures import log_socket_failure, redis_out_of_reach
from mascope_backend.runtime import runtime
from mascope_backend.socket import sio
from mascope_backend.socket.signed_in import SIGNED_IN_ROOM, admit_signed_in
from mascope_backend.socket.storage import (
    SocketSessionError,
    clear_user_session,
    forget_user_socket,
    get_session_user,
    get_user_socket_sids,
    has_session,
    peek_session_user,
    redis_storage_client,
    room_tracker,
    socket_is_held,
)
from mascope_backend.socket.storage.config import storage_config


#: The event a socket hears when its session has been signed out.
SIGNED_OUT_EVENT = "signed_out"

#: Evictions and sign-outs that found Redis out of reach, by what they sign
#: out, each with the call that tries it again. Kept by this worker until Redis
#: answers.
_retries: dict[tuple, Callable[[], Awaitable[object]]] = {}

#: How many of them this worker has kept, ever: each once, however often it is
#: kept again. One can go through before anyone looks at :data:`_retries`.
_kept_count = 0

#: The task that tries them again, while any is kept.
_retry_task: asyncio.Task | None = None


async def socket_hold_reason(
    user,
    issued_at: Optional[int],
    expires_at: Optional[int],
    session_id: Optional[str],
) -> Optional[str]:
    """
    Why a web socket of this account may hear nothing but its own room.

    Asked of the default namespace's sockets only, which a browser signs in
    with its session cookie. So the two gates REST keeps for the interactive
    session, the password change and the second factor's enrolment, hold here
    for the same sessions: a service's socket, authenticated by a token in a
    namespace of its own, is never asked about.

    Raises what Redis fails with when it cannot say whether a logout ended the
    session, so no caller takes an outage for "nothing holds it": a subscribe
    is dropped, and an eviction is tried again.

    :param user: The account the socket is signed in as, or ``None`` when the
        account no longer exists.
    :param issued_at: The ``iat`` the socket's session recorded.
    :param expires_at: The ``exp`` the socket's session recorded; ``None`` for
        a session saved before sessions kept it, which nothing expires.
    :param session_id: The session id the socket's session recorded; ``None``
        for a session saved before sessions kept it, whose token carried no id
        of its own and goes by its account and issue time.
    :return: The reason, worded to follow "user <id>", or ``None`` when the
        socket may join the rooms its access allows.
    """
    # Imported lazily: the auth package imports socket.auth, which imports the
    # socket storage this module sits beside.
    from mascope_backend.api.new.auth.mfa.policy import enrollment_required
    from mascope_backend.api.new.auth.sessions import (
        session_ended,
        session_revoked,
        web_session_id,
    )

    if user is None:
        return "has been deleted"
    if user.must_change_password:
        return "owes a password change"
    if not user.is_active or session_revoked(user, issued_at):
        return "has had its session ended"
    if expires_at is not None and expires_at <= time.time():
        return "has had its session expire"
    if enrollment_required(
        user.role_id, user.mfa_enabled, account_type=user.account_type
    ):
        return "owes a second-factor enrolment"
    if await session_ended(session_id or web_session_id(user.id, issued_at)):
        return "has signed its session out"
    return None


async def evict_ended_sessions(
    user_id: int, user=None, *, left_before: frozenset[str] = frozenset()
) -> int:
    """
    Make every socket of an account that may no longer read leave its rooms.

    Called by everything that moves the account's session cutoff or holds it at
    the password or the enrolment screen - the forced-password-change sweep
    (the owner's route and the maintenance script), a password change, an
    account disable, a role change, a second-factor reset,
    sign-out-everywhere, an account deletion - after the change is committed.
    Called too when an enrolment lands, to let the held sockets back into the
    signed-in room.
    An account the database no longer has may read nothing, so every one of
    its sockets is evicted.
    Never raises: the change it follows already stands. When Redis is out of
    reach it is tried again once Redis answers (see the module's docstring).

    :param user_id: The account.
    :param user: The account as just committed, if the caller has it; read
        from the database otherwise. A deleted account's caller passes none.
    :param left_before: For its retry: the rooms an attempt Redis cut off made
        sockets leave. The sockets' records no longer name them, so the
        account's membership of them is dropped here, where no socket that may
        read holds them.
    :return: How many sockets were evicted.
    """
    worker_pid = os.getpid()
    left: set[str] = set(left_before)
    try:
        sids = await get_user_socket_sids(user_id)
        if not sids:
            # No socket of the account's is on record, so none holds a room.
            # A last disconnect has dropped the account's rooms already
            # (room_tracker.release_socket), but an attempt Redis cut off may
            # have taken its last socket out of the index itself (one whose
            # session was lost): the rooms it carries are dropped here.
            for room in left:
                await room_tracker.leave(user_id, room)
            return 0
        if user is None:
            user = await _read_account(user_id)

        own_room = f"user-{user_id}"
        kept: set[str] = set()
        evicted = 0
        for sid in sids:
            rooms = await room_tracker.socket_rooms(sid)
            # A socket its dead worker left may keep its session for up to a
            # day, but no room: it is evicted as one without a session. While
            # the session lasts it stays indexed, as a worker that only
            # stalled past its heartbeat still holds it and the next eviction
            # must find it. Asked first, so reading the session does not
            # refresh a ghost's records.
            session = None
            try:
                if await socket_is_held(sid):
                    session = await get_session_user(sid)
                elif not await has_session(sid):
                    raise SocketSessionError("No session found")
            except SocketSessionError:
                # Gone without a disconnect (a worker died), or alive with its
                # session lost: either way nothing says it may keep its rooms.
                # A leave_room for a socket nobody holds is a harmless publish.
                session = None
                await forget_user_socket(user_id, sid)
            if (
                session is not None
                and await socket_hold_reason(
                    user,
                    session.get("issued_at"),
                    session.get("expires_at"),
                    session.get("session_id"),
                )
                is None
            ):
                kept |= rooms
                # A socket that may read hears the room-less broadcasts again:
                # the held tab of an account released from the password screen
                # left the room, or never entered it, at sign-in.
                if SIGNED_IN_ROOM not in rooms:
                    await admit_signed_in(
                        sid,
                        user,
                        session.get("issued_at"),
                        session.get("expires_at"),
                        session.get("session_id"),
                    )
                continue
            for room in rooms - {own_room}:
                await sio.leave_room(sid, room)
                await room_tracker.leave_socket(sid, room)
                left.add(room)
            if session is not None or rooms - {own_room}:
                evicted += 1

        # The per-user membership answers "is this user in the room" for
        # notification routing; a room another of the user's sockets still
        # holds stays.
        for room in left - kept:
            await room_tracker.leave(user_id, room)

        if evicted:
            runtime.logger.info(
                f"Evicted {evicted} socket(s) of user {user_id} from "
                f"{len(left)} room(s) [Worker {worker_pid}]"
            )
        return evicted
    except Exception as e:
        log_socket_failure(
            f"Failed to evict the sockets of user {user_id} [Worker {worker_pid}]",
            e,
        )
        if redis_out_of_reach(e):
            # Tried again with the account as the database then has it.
            _keep_eviction(user_id, left)
        return 0


def _keep_eviction(user_id: int, left: set[str]) -> None:
    """
    Keep an eviction that found Redis out of reach, with the rooms it left.

    One kept already for the account is replaced, so the rooms it carries are
    carried on too.
    """
    key = ("evict", user_id)
    earlier = _retries.get(key)
    if isinstance(earlier, partial):
        left = left | earlier.keywords.get("left_before", frozenset())
    _retry_later(
        key, partial(evict_ended_sessions, user_id, left_before=frozenset(left))
    )


async def evict_lost_rooms(user_ids: Iterable[int]) -> int:
    """
    Make the sockets of these accounts leave the rooms they may no longer join.

    Called by everything that can take an account's access to a room away
    while the account itself stays as it was - a workspace member removed or
    given another role, a workspace deleted, a dataset moved to another
    workspace, a global role changed - after the change is committed. Every
    room of every socket is put to the check subscribe makes
    (``user_can_subscribe_to_room``), so a room the account still reaches
    another way stays.
    Never raises: the change it follows already stands. An account whose
    sockets Redis was out of reach for is tried again once Redis answers (see
    the module's docstring).

    :param user_ids: The accounts whose access may have changed.
    :return: How many sockets left a room.
    """
    return sum([await _evict_lost_rooms_of(user_id) for user_id in set(user_ids)])


async def _evict_lost_rooms_of(user_id: int) -> int:
    """:func:`evict_lost_rooms` for one account."""
    # Imported lazily, as in subscribe: the workspace ACL pulls in the auth
    # stack, which imports socket.auth.
    from mascope_backend.api.new.workspaces.dependencies import (
        user_can_subscribe_to_room,
    )

    worker_pid = os.getpid()
    # Not the ACL's to grant: what the account's own state says of these two
    # is evict_ended_sessions' question.
    exempt = {f"user-{user_id}", SIGNED_IN_ROOM}
    try:
        rooms_by_sid = {
            sid: await room_tracker.socket_rooms(sid) - exempt
            for sid in await get_user_socket_sids(user_id)
        }
        rooms = set().union(*rooms_by_sid.values())
        if not rooms:
            return 0
        user = await _read_account(user_id)
        lost = {
            room
            for room in rooms
            if user is None or not await user_can_subscribe_to_room(room, user)
        }
        evicted = 0
        for sid, held in rooms_by_sid.items():
            for room in held & lost:
                # The socket's record last: an attempt Redis cuts off before
                # it still finds the room on the retry.
                await sio.leave_room(sid, room)
                await room_tracker.leave(user_id, room)
                await room_tracker.leave_socket(sid, room)
            evicted += bool(held & lost)
        if evicted:
            runtime.logger.info(
                f"Took {evicted} socket(s) of user {user_id} out of {len(lost)} "
                f"room(s) it may no longer join [Worker {worker_pid}]"
            )
        return evicted
    except Exception as e:
        log_socket_failure(
            f"Failed to take the sockets of user {user_id} out of the rooms it "
            f"may no longer join [Worker {worker_pid}]",
            e,
        )
        if redis_out_of_reach(e):
            _retry_later(("rooms", user_id), partial(_evict_lost_rooms_of, user_id))
        return 0


async def _read_account(user_id: int):
    """The account as the database has it, or ``None`` if it has none."""
    from mascope_backend.db import User, async_session

    async with async_session() as db:
        return await db.get(User, user_id)


async def _named_session(sid: str, user_id: int) -> Optional[dict]:
    """
    The session of the tab that has just signed out, if it is the account's.

    The logout route names the socket from the request's ``X-SID``, which the
    client supplies, so the socket is touched only when its stored session is
    the account signing out: a header naming another account's socket changes
    nothing. It then goes as :func:`_sign_out` describes: the session is
    cleared first, so a subscribe arriving meanwhile is refused; then the
    socket leaves every room it is on record in, the signed-in room and
    ``user-{id}`` with the others. The user's membership of a room goes only
    where no other socket of theirs holds it, as on a disconnect: signing out
    of one tab leaves the others as they are.

    The connection itself stays open: the tab carries on as one that has not
    signed in, as the SPA's socket is before its login form. Raises what
    reading the session fails with but its absence;
    :func:`sign_out_session` logs it and keeps a retry.

    :param sid: The socket the signing-out request names, on the default
        namespace.
    :param user_id: The account signing out.
    :return: The socket's session, or ``None`` when it is not to be signed
        out.
    """
    try:
        session = await get_session_user(sid)
    except SocketSessionError as e:
        if redis_out_of_reach(e):
            # Not read, so not known to be signed out.
            raise
        # Never authenticated, or already gone: nothing is signed in.
        return None
    if session.get("user_id") != user_id:
        runtime.logger.warning(
            f"Sign-out of user {user_id} named socket {sid} of another "
            f"account; left it as it is [Worker {os.getpid()}]"
        )
        return None
    return session


async def sign_out_session(
    user_id: int, issued_at: Optional[int], sid: Optional[str] = None
) -> int:
    """
    Sign out every socket a web session that has just ended authenticated.

    The logout request's own socket, named by ``sid``, goes first: it leaves
    every room, its own ``user-{id}`` included, and its session goes. Then
    every other socket of the account whose session recorded ``issued_at``
    goes the same way: the browser's other tabs, whose cookie the logout has
    just cleared. A socket of the account authenticated with another token, in
    another browser, keeps its session and rooms.

    Never raises: the session the cookie carried has ended either way. When
    Redis was out of reach for any of it, the sign-out is tried again once
    Redis answers (see the module's docstring); the named socket only if it was
    the one not reached, as a tab signed out already may have signed in again
    by then. A socket whose own sign-out Redis cut off partway is kept to be
    finished by itself (:func:`_sign_out_or_finish_later`).

    :param user_id: The account signing out.
    :param issued_at: The ``iat`` of the ending session's token; ``None`` for a
        token minted before tokens carried one, which matches the sockets
        authenticated with such a token.
    :param sid: The socket the signing-out request names, if any.
    :return: How many sockets were signed out.
    """
    signed_out = 0
    retry_sid: Optional[str] = None
    out_of_reach = False
    if sid:
        try:
            named = await _named_session(sid, user_id)
        except Exception as e:
            log_socket_failure(
                f"Failed to sign socket {sid} of user {user_id} out "
                f"[Worker {os.getpid()}]",
                e,
            )
            named = None
            if redis_out_of_reach(e):
                retry_sid = sid
                out_of_reach = True
        if named is not None and await _sign_out_or_finish_later(
            sid, user_id, named.get("issued_at")
        ):
            signed_out += 1
    try:
        others = await get_user_socket_sids(user_id)
    except Exception as e:
        log_socket_failure(
            f"Failed to list the sockets of user {user_id} to sign out "
            f"[Worker {os.getpid()}]",
            e,
        )
        others = set()
        out_of_reach = out_of_reach or redis_out_of_reach(e)
    for other in others:
        try:
            # Looked at without a refresh, so a socket its dead worker left
            # keeps no longer for having been read.
            session = await peek_session_user(other)
        except Exception as e:
            log_socket_failure(
                f"Failed to sign socket {other} of user {user_id} out "
                f"[Worker {os.getpid()}]",
                e,
            )
            out_of_reach = out_of_reach or redis_out_of_reach(e)
            continue
        if (
            session is None
            or session.get("user_id") != user_id
            or session.get("issued_at") != issued_at
        ):
            continue
        if await _sign_out_or_finish_later(other, user_id, issued_at):
            signed_out += 1
    if out_of_reach:
        _retry_later(
            ("sign-out", user_id, issued_at, retry_sid),
            partial(sign_out_session, user_id, issued_at, retry_sid),
        )
    return signed_out


async def sign_out_expired_socket(sid: str, user_id: int) -> bool:
    """
    Sign out a socket whose session token has expired.

    Called by the renewal of the worker holding the connection when the
    session's ``exp`` passes. The socket goes as a logout signs it out: the tab
    is no longer signed in over HTTP either. Its session is read again first,
    so a socket that signed in again meanwhile, with a newer token, stays.
    Never raises: the renewal that calls it must carry on. One whose sign-out
    Redis cuts off partway is kept to be finished, as a logout's is; one whose
    session cannot be read is left to the renewal's next tick.

    :param sid: The socket, on the default namespace.
    :param user_id: The account its expired session was signed in as.
    :return: Whether the socket was signed out.
    """
    try:
        session = await peek_session_user(sid)
    except Exception as e:
        log_socket_failure(
            f"Failed to sign socket {sid} of user {user_id} out at its session's "
            f"expiry [Worker {os.getpid()}]",
            e,
        )
        return False
    if (
        session is None
        or session.get("user_id") != user_id
        or (expires_at := session.get("expires_at")) is None
        or expires_at > time.time()
    ):
        return False
    return await _sign_out_or_finish_later(sid, user_id, session.get("issued_at"))


#: The account's own room, as subscribe names it.
_OWN_ROOM = re.compile(r"user-(\d+)")


async def sign_out_sessionless_socket(sid: str) -> bool:
    """
    Take a connected web socket that has no session out of its rooms.

    Called by the renewal of the worker holding the connection when Redis
    answered its read of the socket's session and had none (or one it could
    not read, which the second read below finds present). A web socket enters a room only
    with a session (subscribe reads it first, and sign-in admits the socket
    to the signed-in room after saving it), so a socket with no session is
    normally a tab on the sign-in screen, in no room but its own sid's. One
    that holds a room besides was signed out partway: a sign-out Redis cut off
    after it cleared the session, whose kept retry was lost when its worker
    stopped before Redis answered (see the module's docstring), or a sign-in
    again that failed. Its session is gone, so its token's expiry and the
    account check of :func:`evict_held_socket` no longer reach it, and it
    would keep its rooms until it reconnects. Here it leaves them, its room
    record goes, it hears :data:`SIGNED_OUT_EVENT`, and a warning says so in
    monitoring.

    The rooms are those its record in Redis names and those this worker's
    Socket.IO server holds it in. The second reading needs no Redis and is
    sound for a socket this worker holds: the server's rooms are kept for
    the connections it holds, a ``leave_room`` from another worker is applied
    by this one, and they are what delivers events to the socket.

    The account is not known without the session. When the record names the
    socket's own ``user-{id}`` room, the account's membership of its rooms is
    dropped as a disconnect drops it (``room_tracker.release_socket``). When it
    does not, that membership is left to its TTL: it only routes
    notifications, and no socket of this one's hears them any more.

    A socket that is signing in is kept. Sign-in clears the socket's session
    before it saves the new one, and the login route may run it on another
    worker, so a socket with rooms is read again after
    ``sessionless_check_pause`` and taken out only if it has no session then
    either, as at the renewal's read.
    What is left is a sign-in whose session is saved just after that second
    read, or one slower than the pause: its tab hears that it was signed out,
    opens a new connection and signs it in again by itself.

    Never raises: the renewal that calls it must carry on. When Redis goes out
    of reach partway it stops, quietly; the next tick does it again, and what
    it did already is safe to repeat.

    :param sid: The socket, on the default namespace.
    :return: Whether the socket was taken out of its rooms.
    """
    try:
        recorded = await room_tracker.socket_rooms(sid)
        rooms = (recorded | set(sio.rooms(sid, namespace="/"))) - {sid}
        if not rooms:
            # Not signed in, as a tab on the sign-in screen is.
            return False
        await asyncio.sleep(storage_config.sessionless_check_pause)
        if await has_session(sid):
            # Signing in: the new session was saved meanwhile.
            return False
        runtime.logger.warning(
            f"Socket {sid} held {len(rooms)} room(s) with no session; signing it "
            f"out of them at its renewal [Worker {os.getpid()}]"
        )
        owners = {int(m[1]) for room in recorded if (m := _OWN_ROOM.fullmatch(room))}
        if len(owners) == 1:
            await room_tracker.release_socket(owners.pop(), sid)
        for room in rooms:
            await sio.leave_room(sid, room)
        await room_tracker.forget_socket(sid)
        await sio.emit(SIGNED_OUT_EVENT, {}, room=sid, namespace="/")
        return True
    except Exception as e:
        log_socket_failure(
            f"Failed to sign socket {sid} with no session out of its rooms at its "
            f"renewal [Worker {os.getpid()}]",
            e,
        )
        return False


async def evict_held_socket(sid: str, session: dict) -> bool:
    """
    Evict a connected socket whose account may no longer read, if eviction
    missed it.

    Called once an hour by the renewal of the worker holding the connection,
    with the session it has just read. An eviction that found Redis out of
    reach is kept only in the memory of the worker that tried it, and is
    dropped if that worker stops before Redis answers; the socket may be held
    by another worker that runs on. This reads the account and evicts as
    :func:`evict_ended_sessions` does when :func:`socket_hold_reason` says the
    socket may no longer read and it still holds a room but its own. So a
    disabled, deleted or revoked account, one held at the password or the
    enrolment screen, or a session a logout ended, loses its rooms within the
    hour whatever was lost on the way, at one account read per socket per hour.
    Never raises: the renewal that calls it must carry on.

    :param sid: The socket, on the default namespace.
    :param session: Its session, as the renewal read it.
    :return: Whether the account's sockets were evicted.
    """
    if (user_id := session.get("user_id")) is None:
        return False
    try:
        user = await _read_account(user_id)
        if (
            await socket_hold_reason(
                user,
                session.get("issued_at"),
                session.get("expires_at"),
                session.get("session_id"),
            )
            is None
        ):
            return False
        if not await room_tracker.socket_rooms(sid) - {f"user-{user_id}"}:
            # Evicted already, or held since it signed in.
            return False
    except Exception as e:
        log_socket_failure(
            f"Failed to check the account of socket {sid}, user {user_id}, "
            f"at its renewal [Worker {os.getpid()}]",
            e,
        )
        return False
    runtime.logger.warning(
        f"Socket {sid} of user {user_id} held rooms its session may no longer "
        f"read; evicting them at its renewal [Worker {os.getpid()}]"
    )
    # The account's every socket, as the eviction that missed them would have.
    await evict_ended_sessions(user_id, user)
    return True


async def _sign_out_or_finish_later(
    sid: str, user_id: int, issued_at: Optional[int]
) -> bool:
    """
    Sign a socket out; when Redis cuts that off, keep it to be finished.

    :func:`_sign_out` clears the session and its index entry before it reads
    the socket's rooms, so a socket it leaves halfway is no longer found by
    either, and a retry that reads them again would leave it in its rooms. It
    is kept by its sid instead (see :func:`_finish_sign_out`).

    Never raises.

    :param sid: The socket, on the default namespace.
    :param user_id: The account it is signed in as.
    :param issued_at: The ``iat`` its session recorded: how the retry tells
        the session it was signing out from one the socket signed in with
        since.
    :return: Whether the socket was signed out.
    """
    try:
        await _sign_out(sid, user_id)
        return True
    except Exception as e:
        log_socket_failure(
            f"Failed to sign socket {sid} of user {user_id} out [Worker {os.getpid()}]",
            e,
        )
        if redis_out_of_reach(e):
            _retry_later(
                ("finish-sign-out", user_id, sid),
                partial(_finish_sign_out, sid, user_id, issued_at),
            )
        return False


async def _finish_sign_out(sid: str, user_id: int, issued_at: Optional[int]) -> bool:
    """
    Finish a socket's sign-out that Redis cut off partway.

    The socket is not looked for by its session or the account's index, which
    the first attempt may have cleared already: it is signed out by its sid,
    its rooms read from its own record, as :func:`_sign_out` does. A session
    of the socket's left uncleared is cleared with them. Only one the socket
    signed in with since, of another account or token, keeps it as it is.

    Never raises, and keeps itself again if Redis is still out of reach.

    :param sid: The socket, on the default namespace.
    :param user_id: The account it was signed in as.
    :param issued_at: The ``iat`` of the session being signed out.
    :return: Whether the socket was signed out.
    """
    try:
        session = await peek_session_user(sid)
    except Exception as e:
        log_socket_failure(
            f"Failed to sign socket {sid} of user {user_id} out [Worker {os.getpid()}]",
            e,
        )
        if redis_out_of_reach(e):
            _retry_later(
                ("finish-sign-out", user_id, sid),
                partial(_finish_sign_out, sid, user_id, issued_at),
            )
        return False
    if session is not None and (
        session.get("user_id") != user_id or session.get("issued_at") != issued_at
    ):
        # Signed in again since: what it holds now is the new session's.
        return False
    return await _sign_out_or_finish_later(sid, user_id, issued_at)


def _retry_later(key: tuple, retry: Callable[[], Awaitable[object]]) -> None:
    """
    Keep an eviction or a sign-out that found Redis out of reach, to be tried
    again once Redis answers.

    :param key: What it signs out; one kept already under the same key is
        replaced, so a retry kept again, or a second logout of one session,
        is tried once.
    :param retry: The call that tries it again. It never raises, and keeps
        itself again if Redis is still out of reach.
    """
    global _retry_task, _kept_count
    if key not in _retries:
        if len(_retries) >= storage_config.sign_out_retry_limit:
            runtime.logger.error(
                f"Dropped a sign-out that found Redis out of reach ({key[0]}, user "
                f"{key[1]}): {len(_retries)} are kept already [Worker {os.getpid()}]"
            )
            return
        _kept_count += 1
    _retries[key] = retry
    if not _retrying():
        _retry_task = asyncio.create_task(_retry_kept())


def _retrying() -> bool:
    return (
        _retry_task is not None
        and not _retry_task.done()
        and _retry_task.get_loop() is asyncio.get_running_loop()
    )


async def _retry_kept() -> None:
    """Try the kept sign-outs again whenever Redis answers, until none is kept."""
    while _retries:
        await asyncio.sleep(storage_config.sign_out_retry_interval)
        try:
            await redis_storage_client.client.ping()
        except Exception as e:
            # Each storage call logs the outage already; the heartbeat reports
            # one that lasts.
            runtime.logger.debug(f"Sign-out retry: Redis does not answer yet: {e}")
            continue
        runtime.logger.info(
            f"Trying again {len(_retries)} sign-out(s) that found Redis out of "
            f"reach [Worker {os.getpid()}]"
        )
        for key in list(_retries):
            if (retry := _retries.get(key)) is not None:
                await retry()
                # Kept until it has run, so one cancelled halfway is counted
                # as dropped; one that kept itself again is a new call.
                if _retries.get(key) is retry:
                    del _retries[key]


def sign_out_retries_kept() -> int:
    """How many evictions and sign-outs this process keeps to try again."""
    return len(_retries)


def sign_out_retries_ever_kept() -> int:
    """
    How many evictions and sign-outs this process has kept to try again since
    it started, each once however often it was kept again.

    A kept one is tried again as soon as Redis answers, so by the time a caller
    asks what :func:`sign_out_retries_kept` still keeps, some may have gone
    through already; the difference of two readings of this counts them too.
    """
    return _kept_count


async def settle_sign_out_retries(timeout: float) -> int:
    """
    Give the kept sign-outs up to ``timeout`` seconds to go through, then stop
    trying them, as a process that is about to end must.

    A worker's kept sign-outs run for as long as it does. A maintenance script
    ends as soon as it is done, and its event loop with it, so what it kept
    would be cancelled with the loop and never said: it waits here instead,
    while Redis is still connected, and what is left is dropped and said by
    :func:`stop_sign_out_retries`.

    :param timeout: How long to wait for Redis to answer and the retries to
        run, in seconds.
    :return: How many were dropped; 0 when every kept one went through.
    """
    task = _retry_task
    if _retries and task is not None and _retrying():
        await asyncio.wait({task}, timeout=timeout)
    dropped = len(_retries)
    await stop_sign_out_retries()
    return dropped


async def stop_sign_out_retries() -> None:
    """
    Stop trying the kept sign-outs again (called on shutdown).

    What is still kept is dropped, and said in monitoring, as it is the one
    record left of sockets that keep their rooms.
    """
    global _retry_task
    task, _retry_task = _retry_task, None
    if task is not None and task.get_loop() is asyncio.get_running_loop():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            # Expected: the task was cancelled just above.
            pass
    if _retries:
        runtime.logger.warning(
            f"Dropped {len(_retries)} sign-out(s) that found Redis out of reach "
            f"at shutdown: their sockets keep their rooms until they reconnect "
            f"or their token expires [Worker {os.getpid()}]"
        )
        _retries.clear()


async def _sign_out(sid: str, user_id: int) -> None:
    """
    Clear a socket's session, take it out of every room it is on record in,
    and tell it so.

    :param sid: The socket, on the default namespace, signed in as ``user_id``.
    :param user_id: The account it is signed in as.
    """
    await clear_user_session(sid)
    # Out of the user's socket index (cleared above) before the others are
    # read, so a room only this socket held goes and one another tab holds
    # stays the user's.
    await room_tracker.release_socket(user_id, sid)
    rooms = await room_tracker.socket_rooms(sid)
    for room in rooms:
        await sio.leave_room(sid, room)
    await room_tracker.forget_socket(sid)
    # Last, so a tab acting on it finds the socket already signed out. The
    # socket's own sid is a room every connection is in, rooms left or not.
    await sio.emit(SIGNED_OUT_EVENT, {}, room=sid, namespace="/")

    runtime.logger.info(
        f"Signed socket {sid} of user {user_id} out of {len(rooms)} room(s) "
        f"[Worker {os.getpid()}]"
    )
