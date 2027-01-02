"""Tests: a socket connect with a cookie that opens no session.

The socket reads the cookie through the same ``read_session`` as the REST API.
An account that is gone is a routine refusal, as an invalid token is: the
connect is refused as unauthenticated, and nothing is logged as an unexpected
failure (``logger.exception`` is kept for those). The same holds while Redis
cannot say whether the session was signed out.
"""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from fastapi_users.jwt import generate_jwt
from redis.exceptions import ConnectionError as RedisConnectionError

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.users.user_manager import util as user_manager_util
from mascope_backend.api.new.users.user_manager.service import UserManager
from mascope_backend.socket.auth import token as socket_token
from mascope_backend.socket.auth.exceptions import SocketUnauthenticatedError
from mascope_backend.socket.storage import redis_storage_client


class _EmptyUserTable:
    async def get(self, user_id):
        return None


@asynccontextmanager
async def _manager_of_no_accounts(session=None):
    yield UserManager(_EmptyUserTable())


def _cookie() -> str:
    return generate_jwt(
        {"sub": "7", "aud": auth_settings.JWT_AUDIENCE, "iat": 0},
        auth_settings.JWT_SECRET_KEY,
        auth_settings.JWT_EXPIRATION_SECONDS,
        algorithm=auth_settings.JWT_ALGORITHM,
    )


@pytest.mark.asyncio
async def test_a_deleted_account_s_cookie_is_refused_without_a_traceback(monkeypatch):
    monkeypatch.setattr(
        redis_storage_client, "_client", AsyncMock(exists=AsyncMock(return_value=0))
    )
    with (
        patch.object(
            user_manager_util, "get_user_manager_context", _manager_of_no_accounts
        ),
        patch.object(socket_token.runtime.logger, "exception") as logged,
    ):
        with pytest.raises(SocketUnauthenticatedError, match="user not found"):
            await socket_token.validate_jwt_token(_cookie())
    logged.assert_not_called()


@pytest.mark.asyncio
async def test_a_cookie_is_refused_without_a_traceback_while_redis_is_down(monkeypatch):
    down = AsyncMock(exists=AsyncMock(side_effect=RedisConnectionError("refused")))
    monkeypatch.setattr(redis_storage_client, "_client", down)
    with (
        patch.object(
            user_manager_util, "get_user_manager_context", _manager_of_no_accounts
        ),
        patch.object(socket_token.runtime.logger, "exception") as logged,
    ):
        with pytest.raises(SocketUnauthenticatedError, match="could not be checked"):
            await socket_token.validate_jwt_token(_cookie())
    logged.assert_not_called()
