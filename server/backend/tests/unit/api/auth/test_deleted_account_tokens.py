"""Tests: a token whose account is gone reads as no session.

Both strategies look the account up with the project's ``UserManager.get``,
which raises ``NotFoundException`` (a 404) for a missing account rather than
fastapi-users' ``UserNotExists``. A token of a deleted account must still read
as ``None``, so fastapi-users answers 401 and the web app signs the browser
out; a 404 escaping the strategy would reach the browser on every request.

The user manager here is the real one over a user table that holds nothing:
a stub manager raising ``UserNotExists`` would pass whatever the strategies
catch, which is how the 404 went unseen.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi_users.jwt import generate_jwt

from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.strategies.database import HashedDatabaseStrategy
from mascope_backend.api.new.auth.strategies.jwt import get_jwt_strategy
from mascope_backend.api.new.users.user_manager.service import UserManager


class _EmptyUserTable:
    """A user adapter with no rows: every account has been deleted."""

    async def get(self, user_id):
        return None


class _TokenTable:
    """An access-token adapter holding one live row of a deleted account.

    The row cascades with its account in the database, so a request cannot
    present one; ``read_token`` is still the strategy every bearer runs
    through, and a row read just before the delete commits meets this branch.
    """

    async def get_by_token(self, token, max_age=None):
        return SimpleNamespace(
            user_id=7,
            service_name="mascope_sdk",
            created_at=datetime.now(timezone.utc),
        )


def _session_token() -> str:
    return generate_jwt(
        {"sub": "7", "aud": auth_settings.JWT_AUDIENCE, "iat": 0},
        auth_settings.JWT_SECRET_KEY,
        auth_settings.JWT_EXPIRATION_SECONDS,
        algorithm=auth_settings.JWT_ALGORITHM,
    )


@pytest.mark.asyncio
async def test_the_user_manager_raises_a_404_for_a_missing_account():
    # Pinned: the routes that read an id from the URL answer this 404, and the
    # strategies below must catch exactly what it raises.
    with pytest.raises(NotFoundException):
        await UserManager(_EmptyUserTable()).get(7)


@pytest.mark.asyncio
async def test_a_session_token_of_a_deleted_account_reads_as_no_session(
    ended_sessions,
):
    strategy = get_jwt_strategy()
    manager = UserManager(_EmptyUserTable())
    assert await strategy.read_session(_session_token(), manager) is None
    assert await strategy.read_token(_session_token(), manager) is None


@pytest.mark.asyncio
async def test_a_bearer_token_of_a_deleted_account_reads_as_no_user():
    strategy = HashedDatabaseStrategy(_TokenTable())
    assert await strategy.read_token("any", UserManager(_EmptyUserTable())) is None
