"""
Integration tests: creating and editing accounts asks for a recent code.

An owner or administrator who holds a second factor is asked for a current code
before creating an account, changing one or resetting its password, and the code
counts for the session it was entered in. What ends access does not ask.
"""

from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.mfa.exceptions import MFA_REAUTH_REQUIRED_CODE
from mascope_backend.api.new.auth.mfa.reauth import mark_recently_verified
from mascope_backend.api.new.auth.strategies import get_jwt_strategy
from mascope_backend.app.fast import fast
from mascope_backend.db import User


NEW_EMAIL = "step-up-created@test.com"


@pytest_asyncio.fixture(params=["owner", "admin"])
async def caller(request, async_session_factory, roles):
    """An account holding a second factor, and a guest for it to act on.

    Accounts of the test's own: the session-wide ones stay unenrolled, and a
    test changes the guest's role and password.
    """
    role = request.param
    async with async_session_factory() as session:
        user = User(
            email=f"step-up-{role}@test.com",
            username=f"step_up_{role}",
            hashed_password="123456",
            is_active=True,
            is_verified=True,
            is_superuser=role == "owner",
            mfa_enabled=True,
            role_id=roles[role].role_id,
        )
        target = User(
            email="step-up-target@test.com",
            username="step_up_target",
            hashed_password="123456",
            is_active=True,
            is_verified=True,
            role_id=roles["guest"].role_id,
        )
        session.add_all([user, target])
        await session.commit()
        await session.refresh(user)
        await session.refresh(target)
    yield SimpleNamespace(user=user, role=role, target=target)
    async with async_session_factory() as session:
        await session.execute(
            delete(User).where(
                User.id.in_([user.id, target.id]) | (User.email == NEW_EMAIL)
            )
        )
        await session.commit()


async def _new_session(user: User) -> AsyncClient:
    """A client signed in as the account, in a session of its own."""
    return AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: await get_jwt_strategy().write_token(user)},
    )


def _register(caller, roles):
    return (
        "POST",
        f"/api/users/{caller.role}/register",
        {
            "email": NEW_EMAIL,
            "username": "step_up_created",
            "role_id": roles["guest"].role_id,
        },
    )


def _change_role(caller, roles):
    return (
        "PATCH",
        f"/api/users/{caller.role}/{caller.target.id}",
        {"role_id": roles["editor"].role_id},
    )


def _reset_password(caller, _roles):
    return (
        "POST",
        f"/api/users/{caller.role}/{caller.target.id}/reset-password",
        None,
    )


@pytest.mark.parametrize("action", [_register, _change_role, _reset_password])
@pytest.mark.asyncio
async def test_the_action_waits_for_a_code_in_this_session(
    action, caller, roles, async_session_factory
):
    method, path, body = action(caller, roles)

    async def stored():
        async with async_session_factory() as session:
            target = await session.get(User, caller.target.id)
            created = await session.scalar(select(User.id).filter_by(email=NEW_EMAIL))
            return target.role_id, target.hashed_password, created

    before = await stored()
    async with (
        await _new_session(caller.user) as client,
        await _new_session(caller.user) as verified,
    ):
        # A code in another session of the same account does not count here.
        claims = get_jwt_strategy().decode(verified.cookies[auth_settings.COOKIE_NAME])
        await mark_recently_verified(caller.user.id, claims.session_id)

        refused = await client.request(method, path, json=body)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"]["code"] == MFA_REAUTH_REQUIRED_CODE
        assert await stored() == before

        done = await verified.request(method, path, json=body)
        assert done.status_code in (200, 201), done.text
        assert await stored() != before


@pytest.mark.parametrize("path", ["/access-tokens", ""])
@pytest.mark.asyncio
async def test_ending_access_asks_for_no_code(path, caller):
    async with await _new_session(caller.user) as client:
        resp = await client.delete(f"/api/users/{caller.role}/{caller.target.id}{path}")
    assert resp.status_code == 200, resp.text
