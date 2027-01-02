"""Tests: a request's web session is checked before it takes a database permit.

The check waits for Redis, for seconds when Redis hangs, and a worker has few
permits. A request with an access token needs one and no Redis, so web requests
waiting with theirs in hand would keep it waiting too.

Driven through the sign-in dependencies and routes themselves, with one permit
and no database, so ``locked()`` while Redis is asked says what the request
holds.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from redis.exceptions import TimeoutError as RedisTimeoutError
from test_utils import captured_logs

from mascope_backend import db as db_module
from mascope_backend.api.lib.exceptions.api_exceptions import process_exception
from mascope_backend.api.new.auth import login as login_module
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.dependencies import _authenticated_active_user
from mascope_backend.api.new.auth.exceptions import SessionCheckUnavailableException
from mascope_backend.api.new.auth.strategies import get_jwt_strategy
from mascope_backend.api.new.users.user_manager.service import UserManager


USER = SimpleNamespace(
    id=7, is_active=True, password_changed_at=None, sessions_revoked_at=None
)


class _NoDatabase:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def permit(monkeypatch) -> asyncio.Semaphore:
    only = asyncio.Semaphore(1)
    monkeypatch.setattr(db_module, "db_semaphore", only)
    monkeypatch.setattr(db_module, "ASYNC_SESSION_MAKER", _NoDatabase)
    return only


@pytest.fixture
def asked(monkeypatch, ended_sessions, permit) -> list[tuple[str, bool]]:
    """Each command Redis was sent, and whether the permit was held then."""
    commands: list[tuple[str, bool]] = []
    for name in ("exists", "set"):

        def watched(*args, _name=name, _command=getattr(ended_sessions, name), **kw):
            commands.append((_name, permit.locked()))
            return _command(*args, **kw)

        monkeypatch.setattr(ended_sessions, name, watched)
    return commands


@pytest.fixture
def account_reads(monkeypatch, permit) -> list[bool]:
    """Each read of the account, and whether the permit was held for it."""
    reads: list[bool] = []

    async def get(self, user_id):  # noqa: ARG001
        reads.append(permit.locked())
        return USER

    monkeypatch.setattr(UserManager, "get", get)
    return reads


@pytest.fixture
def app(monkeypatch) -> FastAPI:
    async def no_sockets(*args):
        return None

    monkeypatch.setattr(login_module, "sign_out_session", no_sockets)
    app = FastAPI()
    app.include_router(login_module.login_router)

    @app.get("/me")
    async def me(user=Depends(_authenticated_active_user)):
        return user.id

    return app


async def _send(app: FastAPI, method: str, path: str, token: str | None):
    cookies = {auth_settings.COOKIE_NAME: token} if token else {}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", cookies=cookies
    ) as client:
        return await asyncio.wait_for(client.request(method, path), timeout=5)


@pytest.mark.asyncio
async def test_the_record_is_asked_once_and_without_a_permit(app, asked, account_reads):
    token = await get_jwt_strategy().write_token(USER)
    response = await _send(app, "GET", "/me", token)
    assert (response.status_code, response.json()) == (200, 7)
    assert asked == [("exists", False)]
    assert account_reads == [True]


@pytest.mark.asyncio
async def test_a_signed_out_session_is_refused_without_reading_the_account(
    app, asked, account_reads
):
    strategy = get_jwt_strategy()
    token = await strategy.write_token(USER)
    await strategy.destroy_token(token, USER)
    response = await _send(app, "GET", "/me", token)
    # The answer fastapi-users gives for any other token it refuses.
    assert (response.status_code, response.json()) == (401, {"detail": "Unauthorized"})
    assert account_reads == []


@pytest.mark.asyncio
async def test_a_request_answers_503_without_a_permit_when_redis_times_out(
    app, asked, account_reads, ended_sessions
):
    token = await get_jwt_strategy().write_token(USER)
    ended_sessions.error = RedisTimeoutError("Timeout reading")
    response = await _send(app, "GET", "/me", token)
    assert response.status_code == 503
    assert asked == [("exists", False)]
    assert account_reads == []


@pytest.mark.parametrize("token", [None, "not.a.token"])
@pytest.mark.asyncio
async def test_a_request_without_a_session_asks_redis_nothing(app, asked, token):
    assert (await _send(app, "GET", "/me", token)).status_code == 401
    assert asked == []


@pytest.mark.asyncio
async def test_a_logout_records_its_end_without_a_permit(app, asked, account_reads):
    token = await get_jwt_strategy().write_token(USER)
    assert (await _send(app, "POST", "/logout", token)).status_code == 204
    assert asked == [("exists", False), ("set", False)]
    assert (await _send(app, "GET", "/me", token)).status_code == 401


@pytest.mark.asyncio
async def test_a_check_made_for_another_session_does_not_count(asked, account_reads):
    strategy = get_jwt_strategy()
    token = await strategy.write_token(USER)
    await strategy.destroy_token(token, USER)
    manager = UserManager(None)
    manager.open_session_id = "another"
    assert await strategy.read_token(token, manager) is None


def test_the_503_is_not_a_second_error_with_a_traceback():
    # The failed check is the error. Rendering a traceback for every request
    # refused during an outage blocks the worker for everyone else.
    with captured_logs(level="INFO") as records:
        answer = process_exception(SessionCheckUnavailableException(), "Request failed")
    assert answer.status_code == 503
    assert "cannot be checked right now" in answer.user_message
    assert [(r["level"].name, r["exception"]) for r in records] == [("INFO", None)]
