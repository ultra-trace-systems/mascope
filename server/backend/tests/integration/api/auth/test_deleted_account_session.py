"""Tests: the session cookie of an account that has been deleted.

A browser keeps its cookie after an administrator deletes the account. The
cookie is no session any more: every request with it answers 401, as an absent
or forged cookie does, so the web app's 401 handling takes the browser to the
sign-in page. It used to answer 404 ("User with ID ... not found") on every
request, which the web app shows as an error and never signs out on.

An account created again with the same e-mail is a new account with a new id,
and the old cookie names the old id: it does not open the new account.
"""

import pytest
import pytest_asyncio
from fastapi_users.password import PasswordHelper
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.app.fast import fast
from mascope_backend.db import User
from mascope_backend.db.id import gen_id


PASSWORD = "seven barrels of brine"


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=fast), base_url="http://test")


@pytest_asyncio.fixture
async def doomed(async_session_factory, roles):
    """A throwaway guest account, and every account later made with its e-mail."""
    email = f"deleted-{gen_id()[:8]}@test.com"
    async with async_session_factory() as session:
        user = User(
            email=email,
            username=f"deleted_{gen_id()[:8]}",
            hashed_password=PasswordHelper().hash(PASSWORD),
            is_active=True,
            is_verified=True,
            role_id=roles["guest"].role_id,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

    yield user

    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.email == email))
        await session.commit()


async def _sign_in(user: User) -> str:
    """Sign in through the login route and return the session cookie."""
    async with _client() as client:
        resp = await client.post(
            "/api/auth/login", data={"username": user.email, "password": PASSWORD}
        )
    assert resp.status_code in (200, 204), resp.text
    cookie = resp.cookies.get(auth_settings.COOKIE_NAME)
    assert cookie
    return cookie


async def _me(cookie: str) -> int:
    async with _client() as client:
        client.cookies.set(auth_settings.COOKIE_NAME, cookie)
        return (await client.get("/api/users/me")).status_code


async def _delete(admin_client, user: User) -> None:
    resp = await admin_client.delete(f"/api/users/admin/{user.id}")
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_a_deleted_account_s_cookie_answers_401(doomed, admin_client):
    cookie = await _sign_in(doomed)
    assert await _me(cookie) == 200

    await _delete(admin_client, doomed)

    assert await _me(cookie) == 401


@pytest.mark.asyncio
async def test_the_old_cookie_does_not_open_an_account_made_again(
    doomed, admin_client, async_session_factory
):
    cookie = await _sign_in(doomed)
    await _delete(admin_client, doomed)

    resp = await admin_client.post(
        "/api/users/admin/register",
        json={
            "email": doomed.email,
            "username": doomed.username,
            "role_id": doomed.role_id,
        },
    )
    assert resp.status_code == 201, resp.text
    async with async_session_factory() as session:
        again = (
            await session.execute(select(User).where(User.email == doomed.email))
        ).scalar_one()
    assert again.id != doomed.id

    assert await _me(cookie) == 401
