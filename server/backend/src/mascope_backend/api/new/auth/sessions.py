"""
Ending web sessions before they expire.

A web session is a signed token the server keeps no record of, so it cannot be
deleted the way a bearer token row can. It is ended in one of two ways.

**All of an account's sessions**, by a cutoff. The token carries the moment it
was issued (``iat``), and the user row a cutoff: a session issued before the
cutoff is refused. The cutoff is the later of two stamps:

- ``password_changed_at``, written by every password write, and
- ``sessions_revoked_at``, written by an account disable, the forced-password-
  change sweep and the sign-out-everywhere action (:func:`revoke_user_sessions`).

**One session**, by its id, at logout. Clearing the cookie ends nothing by
itself: a copy of the token taken before would work until it expired. So logout
records the session's id in Redis until then (:func:`end_session`), and a
session on record is refused (:func:`session_ended`). When Redis cannot be read
the session is refused as well: answering "allow" would make a Redis outage the
way around a logout.

Both checks live here, in one place, because two boundaries make them: the
cookie strategy on every request and the socket on every subscribe. Bearer
tokens never come here - they are database rows and revoked by deleting them,
so they keep working while Redis is down.
"""

import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import update

from mascope_backend.api.new.auth.exceptions import SessionCheckUnavailableException
from mascope_backend.db import User, async_session
from mascope_backend.redis_failures import log_control_failure
from mascope_backend.socket.storage import redis_storage_client
from mascope_backend.socket.storage.config import storage_config


#: How far before the cutoff a session may have been issued and still be kept.
#: One second, because ``iat`` is a whole second, rounded down, and the cutoff
#: is not: a sign-in straight after a password change, in the same second,
#: carries an ``iat`` up to a second before the cutoff it follows. Nothing else
#: needs slack: the workers that stamp the two share one host's clock. The cost
#: is that a session issued in the second before a revocation may survive it.
SESSION_CUTOFF_TOLERANCE = timedelta(seconds=1)


def session_cutoff(user: User) -> Optional[datetime]:
    """
    The moment before which this account's web sessions are refused.

    :param user: The account.
    :return: The later of the password change and the revocation stamp, or
        ``None`` when neither has happened.
    """
    stamps = [
        stamp
        for stamp in (user.password_changed_at, user.sessions_revoked_at)
        if stamp is not None
    ]
    return max(stamps) if stamps else None


def session_revoked(user: User, issued_at: Optional[int]) -> bool:
    """
    Whether a web session issued at ``issued_at`` has been ended.

    A session without an issue time - minted before tokens carried one - cannot
    show that it postdates the cutoff, so it is refused as soon as the account
    has one. That signs such sessions out once rather than leaving them
    unrevocable for the rest of their lifetime.

    :param user: The account the session belongs to.
    :param issued_at: The session's ``iat`` claim, seconds since the epoch.
    :return: True when the session must be refused.
    """
    cutoff = session_cutoff(user)
    if cutoff is None:
        return False
    if issued_at is None:
        return True
    issued = datetime.fromtimestamp(issued_at, tz=timezone.utc)
    return issued < cutoff - SESSION_CUTOFF_TOLERANCE


def web_session_id(
    user_id: int | str, issued_at: Optional[int], jti: Optional[str] = None
) -> str:
    """
    What names one web session in the record of the ended ones.

    :param user_id: The account, the token's ``sub``.
    :param issued_at: The token's ``iat``.
    :param jti: The token's own id.
    :return: The ``jti``; for a token minted before tokens carried one, its
        account and issue time, which every session the account opened in that
        second shares.
    """
    return jti or f"{user_id}:{issued_at}"


async def end_session(session_id: str, expires_at: Optional[int]) -> None:
    """
    Refuse one web session from now on.

    :param session_id: The session, as :func:`web_session_id` names it.
    :param expires_at: The token's ``exp``. The record goes when it passes, as
        the token is refused from then on anyway; a token without one is
        refused for good.
    :raises SessionCheckUnavailableException: When Redis did not take the
        record, so the session has not ended and the caller must not say so.
    """
    key = storage_config.ended_session_key(session_id)
    lifetime = None if expires_at is None else max(1, expires_at - int(time.time()))
    try:
        await redis_storage_client.client.set(key, "1", ex=lifetime)
    except Exception as e:
        log_control_failure(
            "Failed to end a web session at sign-out; refused the sign-out", e
        )
        raise SessionCheckUnavailableException() from None


async def session_ended(session_id: str) -> bool:
    """
    Whether one web session has been ended by a logout.

    Raises what Redis failed with. The caller decides what that means, and it
    never means "no": :func:`session_is_open` refuses the request, and
    the socket's checks drop the subscribe or try the eviction again.

    :param session_id: The session, as :func:`web_session_id` names it.
    :return: True when the session must be refused.
    """
    key = storage_config.ended_session_key(session_id)
    return await redis_storage_client.client.exists(key) > 0


async def session_is_open(session_id: str) -> bool:
    """
    Whether a request's web session is still open, failing **closed**.

    As ``require_recent_mfa`` (``mfa/reauth.py``) does and for its reason: an
    "allow" when the record cannot be read would make a Redis outage the way
    around the control.

    :param session_id: The session, as :func:`web_session_id` names it.
    :raises SessionCheckUnavailableException: 503 when Redis cannot be read.
        Not 401: the session may well be good, and a 401 would send the browser
        to a sign-in screen that cannot help.
    :return: False when the session has been ended.
    """
    try:
        return not await session_ended(session_id)
    except Exception as e:
        log_control_failure(
            "Web session check failed; failed closed, refusing the request", e
        )
        raise SessionCheckUnavailableException() from None


async def revoke_user_sessions(user_id: int) -> Optional[datetime]:
    """
    End every web session of an account that exists now.

    Moves the account's cutoff to the present. Sessions issued from here on are
    unaffected, so the account can sign in again straight away - this ends
    sessions, it does not lock anyone out.

    :param user_id: The account.
    :return: The new cutoff, or ``None`` when no such account exists.
    """
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        result = await session.execute(
            update(User)
            .where(User.id == user_id)
            .values(sessions_revoked_at=now)
            .returning(User.id)
            .execution_options(synchronize_session=False)
        )
        revoked = result.scalar_one_or_none()
        await session.commit()
    return now if revoked is not None else None
