"""Tests: the step-up check in front of the credential routes.

The second factor is only worth anything on those routes if it cannot be
skipped, so these cover the ways it could be: an account that never presented a
code getting through, a code of one session or account counting for another,
one that is no longer recent, and the check quietly passing when its store is
unreachable. Which routes ask is pinned in
``unit/api/routes/test_step_up_coverage.py``.
"""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.mfa import reauth
from mascope_backend.api.new.auth.mfa.exceptions import MfaReauthRequiredException


WINDOW = auth_settings.mfa.REAUTH_WINDOW_SECONDS


class _FakeRedis:
    """Minimal stand-in for the shared client, with an optional failure mode."""

    def __init__(self, broken: bool = False):
        self.broken = broken
        self.hashes: dict[str, dict[str, str]] = {}
        self.expiries: dict[str, int] = {}
        self.asked: list[tuple] = []

    def _reach(self):
        if self.broken:
            raise ConnectionError("redis is down")

    async def hget(self, key, field):
        self._reach()
        self.asked.append((key, field))
        return self.hashes.get(key, {}).get(field)

    async def hset(self, key, field, value):
        self._reach()
        self.hashes.setdefault(key, {})[field] = value

    async def expire(self, key, seconds):
        self._reach()
        self.expiries[key] = seconds

    async def delete(self, key):
        self._reach()
        self.hashes.pop(key, None)


class _User:
    def __init__(self, mfa_enabled: bool, user_id: int = 7):
        self.id = user_id
        self.mfa_enabled = mfa_enabled


@pytest.fixture
def fake_redis(monkeypatch):
    """Swap the shared Redis client for one this test controls.

    Patches the backing attribute rather than ``client``: that name is a
    property which raises when nothing is connected, so monkeypatch cannot read
    its current value to restore later.
    """

    def _install(**kwargs):
        client = _FakeRedis(**kwargs)
        monkeypatch.setattr(reauth.redis_storage_client, "_client", client)
        return client

    return _install


@pytest.fixture
def clock(monkeypatch):
    """The time the module reads, moved by hand."""
    now = SimpleNamespace(value=1_000_000.0)
    monkeypatch.setattr(reauth, "time", SimpleNamespace(time=lambda: now.value))
    return now


async def _refused(user, session_id) -> bool:
    try:
        await reauth.require_recent_mfa(user, session_id)
    except MfaReauthRequiredException:
        return True
    return False


@pytest.mark.asyncio
async def test_account_without_a_factor_passes(fake_redis):
    # Nothing to present. Refusing here would disable token minting for every
    # account on a deployment that does not use MFA.
    fake_redis()
    assert not await _refused(_User(mfa_enabled=False), "session-1")


@pytest.mark.asyncio
async def test_enrolled_account_is_refused_without_a_recent_code(fake_redis):
    fake_redis()
    assert await _refused(_User(mfa_enabled=True), "session-1")


@pytest.mark.asyncio
async def test_enrolled_account_passes_after_presenting_a_code(fake_redis):
    fake_redis()
    await reauth.mark_recently_verified(7, "session-1")
    assert not await _refused(_User(mfa_enabled=True), "session-1")


@pytest.mark.asyncio
async def test_a_code_counts_for_its_own_session_alone(fake_redis):
    fake_redis()
    await reauth.mark_recently_verified(7, "session-1")
    assert await _refused(_User(mfa_enabled=True), "session-2")

    # And a code in the second leaves the first one's in place.
    await reauth.mark_recently_verified(7, "session-2")
    assert not await _refused(_User(mfa_enabled=True), "session-1")
    assert not await _refused(_User(mfa_enabled=True), "session-2")


@pytest.mark.asyncio
async def test_markers_do_not_leak_between_accounts(fake_redis):
    fake_redis()
    await reauth.mark_recently_verified(7, "session-1")
    assert await _refused(_User(mfa_enabled=True, user_id=8), "session-1")


@pytest.mark.asyncio
async def test_a_caller_without_a_session_is_refused_and_marks_nothing(fake_redis):
    # No session to have presented a code in. A marker under "no session" would
    # be one that every such caller shared.
    client = fake_redis()
    await reauth.mark_recently_verified(7, None)
    assert client.hashes == {}
    assert await _refused(_User(mfa_enabled=True), None)
    # Redis takes no such field: asked, it would report a failed control.
    assert client.asked == []


@pytest.mark.asyncio
async def test_a_code_counts_for_the_configured_window(fake_redis, clock):
    client = fake_redis()
    await reauth.mark_recently_verified(7, "session-1")
    assert client.expiries == {reauth._key(7): WINDOW}

    clock.value += WINDOW - 1
    assert not await _refused(_User(mfa_enabled=True), "session-1")
    clock.value += 1
    assert await _refused(_User(mfa_enabled=True), "session-1")


@pytest.mark.asyncio
async def test_a_code_in_another_session_does_not_extend_the_window(fake_redis, clock):
    # The markers share one key, whose own expiry every code moves on.
    fake_redis()
    await reauth.mark_recently_verified(7, "session-1")
    clock.value += WINDOW - 1
    await reauth.mark_recently_verified(7, "session-2")
    clock.value += 1
    assert await _refused(_User(mfa_enabled=True), "session-1")
    assert not await _refused(_User(mfa_enabled=True), "session-2")


@pytest.mark.asyncio
async def test_check_fails_closed_when_the_store_is_unreachable(fake_redis):
    # Deliberately unlike the rate limiters, which fail open: this one decides
    # whether to hand out a year-long credential, so a Redis outage must not
    # become the bypass it exists to close.
    fake_redis(broken=True)
    assert await _refused(_User(mfa_enabled=True), "session-1")


@pytest.mark.asyncio
async def test_unenrolled_account_passes_even_when_the_store_is_unreachable(fake_redis):
    # Failing closed must not take down deployments that never enrolled anyone:
    # the check returns before it ever reaches the store.
    fake_redis(broken=True)
    assert not await _refused(_User(mfa_enabled=False), "session-1")


@pytest.mark.asyncio
async def test_marking_is_best_effort(fake_redis):
    # A failure to record leaves the user to enter a code, which is the safe
    # direction; it must not turn the action that recorded it into an error.
    fake_redis(broken=True)
    await reauth.mark_recently_verified(7, "session-1")


@pytest.mark.asyncio
async def test_clearing_removes_the_markers_of_every_session(fake_redis):
    fake_redis()
    await reauth.mark_recently_verified(7, "session-1")
    await reauth.mark_recently_verified(7, "session-2")
    await reauth.clear_recent_verification(7)
    assert await _refused(_User(mfa_enabled=True), "session-1")
    assert await _refused(_User(mfa_enabled=True), "session-2")
