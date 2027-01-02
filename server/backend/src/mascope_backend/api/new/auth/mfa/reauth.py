"""
Step-up verification for actions a session alone should not authorize.

The second factor gates sign-in, but some routes hand out credentials that
outlive the session that requested them - an access token is valid for 360 days
and is not tied to the browser it was minted in. Without a check here, one
stolen session buys a permanent credential and the second factor is a formality
after that.

So those routes ask that a code was presented recently, not merely that a
session exists, and presented *in this session*: a code entered in another
browser says nothing about who holds this one. Completing a sign-in counts,
which is what keeps the common path free of a second prompt: a user who just
signed in with a code can mint a token without entering another.

A route asks by binding one of the ``*_stepped_up`` dependencies of
:mod:`mascope_backend.api.new.auth.dependencies`.

Accounts with no second factor are unaffected. There is nothing to present, and
refusing them would disable token minting for every account on a deployment that
does not use MFA.
"""

import time
from typing import Optional

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.mfa.exceptions import MfaReauthRequiredException
from mascope_backend.db import User
from mascope_backend.redis_failures import log_control_failure
from mascope_backend.socket.storage import redis_storage_client


def _key(user_id: int) -> str:
    """
    The account's markers: a hash of session id to when its window ends.

    One key for the account, so that clearing its factor drops the marker of
    every session at once without having to know their ids.
    """
    return f"mascope:mfa:reauth-sessions:{user_id}"


async def mark_recently_verified(user_id: int, session_id: Optional[str]) -> None:
    """
    Record that a code was just presented in one session of this account.

    Best-effort: on a Redis error the marker is simply absent, and the user is
    asked for a code when they reach a route that needs one. That is the safe
    direction to fail.

    :param user_id: The account that presented the code.
    :param session_id: The web session it was presented in, as
        ``sessions.web_session_id`` names it. ``None``, a caller without one,
        records nothing.
    """
    if session_id is None:
        return
    window = auth_settings.mfa.REAUTH_WINDOW_SECONDS
    try:
        await redis_storage_client.client.hset(
            _key(user_id), session_id, str(time.time() + window)
        )
        # Only housekeeping: each marker carries its own end, as the key's
        # expiry moves with every code the account enters in any session.
        await redis_storage_client.client.expire(_key(user_id), window)
    except Exception as e:
        log_control_failure("Failed to record MFA step-up verification", e)


async def require_recent_mfa(user: User, session_id: Optional[str]) -> None:
    """
    Refuse unless a code was presented in this session within the step-up window.

    Fails **closed** on a Redis error, unlike the rate limiters in
    ``api/lib/rate_limit.py``. Those blunt abuse and are safe to skip when the
    store is unreachable; this one decides whether to hand out a long-lived
    credential, and answering "allow" when the record cannot be read would make
    a Redis outage into the bypass this exists to close. The cost of failing
    closed is that token minting is unavailable during such an outage, which the
    application does not survive anyway.

    :param user: The authenticated account.
    :param session_id: The web session of the request. ``None``, a caller
        without one, has no marker and is refused.
    :raises MfaReauthRequiredException: When a fresh code is owed.
    """
    if not user.mfa_enabled:
        return
    if session_id is None:
        raise MfaReauthRequiredException()

    try:
        window_ends = await redis_storage_client.client.hget(_key(user.id), session_id)
    except Exception as e:
        log_control_failure(
            "MFA step-up check failed; failed closed, refusing the action", e
        )
        raise MfaReauthRequiredException() from None

    if window_ends is None or float(window_ends) <= time.time():
        raise MfaReauthRequiredException()


async def clear_recent_verification(user_id: int) -> None:
    """
    Drop the markers of all the account's sessions, so the next sensitive
    action asks again.

    :param user_id: The account whose markers are being cleared.
    """
    try:
        await redis_storage_client.client.delete(_key(user_id))
    except Exception as e:
        log_control_failure("Failed to clear MFA step-up verification", e)
