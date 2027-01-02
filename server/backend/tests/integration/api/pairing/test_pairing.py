"""
Integration tests for the agent device-pairing flow.

Exercises the full HTTP cycle (start -> approve -> poll) against the real
app with role-based clients. Redis is replaced with an in-memory fake via
the service's `_redis` hook — pairing state semantics (one-time pickup,
pending/approved/expired) are what matter here, not Redis itself.
"""

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from mascope_backend.accounts import ACCOUNT_TYPE_MACHINE
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.mfa import reauth
from mascope_backend.api.new.auth.mfa.exceptions import MFA_REAUTH_REQUIRED_CODE
from mascope_backend.api.new.auth.pairing import service as pairing_service
from mascope_backend.app.fast import fast
from mascope_backend.capabilities import SERVER_CAPABILITIES
from mascope_backend.db import AccessToken, AgentDevice, User, hash_access_token
from mascope_backend.roles import ROLE_ACCESS_LEVELS
from mascope_backend.socket.storage import redis_storage_client


class FakeRedis:
    """Minimal async stand-in for the shared Redis client (no TTL clock)."""

    def __init__(self):
        self.store = {}

    async def setex(self, key, ttl, value):
        self.store[key] = value

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    async def get(self, key):
        return self.store.get(key)

    async def delete(self, key):
        self.store.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(pairing_service, "_redis", lambda: fake)
    return fake


@pytest_asyncio.fixture
async def public_client():
    """Unauthenticated client, as the polling agent would connect."""
    async with AsyncClient(
        transport=ASGITransport(app=fast), base_url="http://test"
    ) as client:
        yield client


#: The agent services these tests pair as.
PAIRED_SERVICES = ("file-agent", "instrument-agent")


@pytest_asyncio.fixture(autouse=True)
async def clean_agent_tokens(async_session_factory):
    """Remove agent tokens, machine accounts and devices between tests."""
    yield
    async with async_session_factory() as session:
        await session.execute(
            delete(AccessToken).where(AccessToken.service_name.in_(PAIRED_SERVICES))
        )
        # Deleting a machine account cascades its tokens (the file-converter
        # tokens its uploads mint) and NULLs the device's machine_user_id.
        await session.execute(
            delete(User).where(User.account_type == ACCOUNT_TYPE_MACHINE)
        )
        await session.execute(
            delete(AgentDevice).where(AgentDevice.service_name.in_(PAIRED_SERVICES))
        )
        await session.commit()


async def _start(
    public_client, machine_name="ORBI-PC", service_name="file-agent", **reported
):
    """Start a pairing; ``reported`` carries what the agent says about itself."""
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={"service_name": service_name, "machine_name": machine_name, **reported},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _bearer_client(token: str, service: str) -> AsyncClient:
    """A client presenting an agent's credential under a service name."""
    return AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}", "X-Service-Name": service},
    )


@pytest.mark.asyncio
async def test_full_pairing_flow(
    fake_redis, public_client, editor_client, async_session_factory
):
    started = await _start(public_client)
    assert "-" in started["user_code"]
    assert started["expires_in"] > 0
    # What this server does with what the agent reports, so the agent's setup
    # can skip the upload-prefix question an older server needed answered.
    assert started["capabilities"] == SERVER_CAPABILITIES
    assert started["capabilities"]["files_uploads_under_reported_instrument"] is True

    # Agent polls before approval: pending
    resp = await public_client.post(
        "/api/auth/pairing/poll", json={"device_code": started["device_code"]}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "pending"

    # Editor approves, entering the code lowercase and with the dash
    resp = await editor_client.post(
        "/api/auth/pairing/approve",
        json={"user_code": started["user_code"].lower()},
    )
    assert resp.status_code == 200, resp.text
    approved = resp.json()
    assert approved["service_name"] == "file-agent"
    assert approved["machine_name"] == "ORBI-PC"
    # An agent that reports no instrument leaves the field empty, not absent.
    assert approved["instrument"] is None

    # Agent polls: receives the token exactly once
    resp = await public_client.post(
        "/api/auth/pairing/poll", json={"device_code": started["device_code"]}
    )
    body = resp.json()
    assert body["status"] == "approved"
    token = body["access_token"]
    assert token

    # The token is a real DB row, stamped with service and machine, bound to a
    # device the pairing created, and owned by a machine account - not the
    # approver.
    async with async_session_factory() as session:
        row = (
            await session.execute(
                select(AccessToken).where(
                    AccessToken.token_hash == hash_access_token(token)
                )
            )
        ).scalar_one()
        assert row.service_name == "file-agent"
        assert row.description == "Paired: ORBI-PC"
        assert row.device_id is not None
        device = await session.get(AgentDevice, row.device_id)
        token_user = await session.get(User, row.user_id)
        # The device's token is the machine account's only one: its uploads
        # mint their own file-converter tokens.
        held = (
            await session.execute(
                select(AccessToken.service_name).where(
                    AccessToken.user_id == row.user_id
                )
            )
        ).scalars()
        assert list(held) == ["file-agent"]
    assert device.name == "ORBI-PC"
    assert device.service_name == "file-agent"
    assert device.sponsor_user_id is not None  # the approving editor
    assert device.revoked_at is None
    # Nothing reported, nothing recorded: older agents send neither field.
    assert device.instrument is None
    assert device.last_seen_version is None
    # The device authenticates as its own machine account, sponsored by the
    # approver but not owned by them.
    assert device.machine_user_id == token_user.id
    assert token_user.account_type == ACCOUNT_TYPE_MACHINE
    assert token_user.id != device.sponsor_user_id
    assert token_user.role_id == ROLE_ACCESS_LEVELS["editor"]

    # Second poll: the pairing is gone
    resp = await public_client.post(
        "/api/auth/pairing/poll", json={"device_code": started["device_code"]}
    )
    assert resp.json()["status"] == "expired"


@pytest.mark.asyncio
async def test_an_instrument_agent_pairs_and_is_known_by_its_own_name(
    fake_redis, public_client, editor_client, async_session_factory
):
    """The File Agent inside an instrument control program pairs as itself.

    The flow, the machine account and the device are a File Agent's; what
    differs is the name the device and its tokens carry, so a paired machine
    says which of the two it runs. The credential answers to that name only,
    and its renewal keeps it.
    """
    started = await _start(
        public_client, machine_name="CTRL-PC", service_name="instrument-agent"
    )
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["service_name"] == "instrument-agent"

    resp = await public_client.post(
        "/api/auth/pairing/poll", json={"device_code": started["device_code"]}
    )
    token = resp.json()["access_token"]

    async with async_session_factory() as session:
        row = (
            await session.execute(
                select(AccessToken).where(
                    AccessToken.token_hash == hash_access_token(token)
                )
            )
        ).scalar_one()
        device = await session.get(AgentDevice, row.device_id)
        token_user = await session.get(User, row.user_id)
    assert row.service_name == "instrument-agent"
    assert device.service_name == "instrument-agent"
    assert device.machine_user_id == token_user.id
    assert token_user.account_type == ACCOUNT_TYPE_MACHINE

    # The request the agent's setup checks its credential with.
    async with _bearer_client(token, "instrument-agent") as client:
        accepted = await client.get("/api/sample/files", params={"page": 1, "limit": 1})
        renewed = await client.post("/api/auth/devices/token")
    assert accepted.status_code == 200, accepted.text
    assert renewed.status_code == 200, renewed.text

    async with _bearer_client(token, "file-agent") as client:
        refused = await client.get("/api/sample/files", params={"page": 1, "limit": 1})
    assert refused.status_code == 401

    async with async_session_factory() as session:
        fresh = (
            await session.execute(
                select(AccessToken).where(
                    AccessToken.token_hash
                    == hash_access_token(renewed.json()["data"]["access_token"])
                )
            )
        ).scalar_one()
    assert fresh.service_name == "instrument-agent"
    assert fresh.device_id == device.device_id


@pytest.mark.asyncio
async def test_pairing_token_belongs_to_a_machine_account_not_the_approver(
    fake_redis, public_client, editor_client, async_session_factory, test_users
):
    # The approver holds a file-agent token of their own (e.g. a manual one).
    resp = await editor_client.post(
        "/api/auth/access_token/regenerate", json={"service_name": "file-agent"}
    )
    assert resp.status_code == 200, resp.text

    started = await _start(public_client, machine_name="TOF-PC")
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200, resp.text

    async with async_session_factory() as session:
        # The approver's own file-agent tokens are untouched: pairing no longer
        # mints against the approver at all.
        approver_rows = (
            (
                await session.execute(
                    select(AccessToken)
                    .where(AccessToken.user_id == test_users["editor"].id)
                    .where(AccessToken.service_name == "file-agent")
                )
            )
            .scalars()
            .all()
        )
        assert len(approver_rows) == 1

        # The pairing's token belongs to a machine account, device-bound.
        machine_rows = (
            (
                await session.execute(
                    select(AccessToken)
                    .join(User, User.id == AccessToken.user_id)
                    .where(User.account_type == ACCOUNT_TYPE_MACHINE)
                    .where(AccessToken.service_name == "file-agent")
                )
            )
            .scalars()
            .all()
        )
    assert len(machine_rows) == 1
    assert machine_rows[0].device_id is not None


@pytest.mark.asyncio
async def test_approve_requires_editor_role(fake_redis, public_client, guest_client):
    started = await _start(public_client)
    resp = await guest_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_approve_unknown_code(fake_redis, editor_client):
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": "XXX-XXX"}
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_double_approve_conflicts(fake_redis, public_client, editor_client):
    started = await _start(public_client)
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_start_rejects_non_agent_services(fake_redis, public_client):
    for service_name in ("mascope_sdk", "file-converter", "nonsense"):
        resp = await public_client.post(
            "/api/auth/pairing/start", json={"service_name": service_name}
        )
        assert resp.status_code == 422, service_name


@pytest.mark.asyncio
async def test_poll_unknown_device_code_is_expired(fake_redis, public_client):
    resp = await public_client.post(
        "/api/auth/pairing/poll", json={"device_code": "x" * 32}
    )
    assert resp.status_code == 200
    # Exactly the shape an expired code gets, so a poll cannot tell an unknown
    # code from one that lapsed, and carries nothing else.
    assert resp.json() == {"status": "expired"}


#: What the read of a pending pairing answers, and nothing else.
READ_FIELDS = {
    "service_name",
    "machine_name",
    "instrument",
    "agent_version",
    "requested_from",
    "started_at",
}


def _read_path(user_code: str) -> str:
    return f"/api/auth/pairing/{user_code}"


@pytest.mark.asyncio
async def test_read_shows_a_pending_pairing_before_it_is_approved(
    fake_redis, public_client, editor_client
):
    before = datetime.now(timezone.utc)
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={
            "service_name": "instrument-agent",
            "machine_name": "ORBI-PC",
            "instrument": "Orbi-7",
            "agent_version": "2.4.1",
        },
        headers={"X-Real-IP": "203.0.113.7"},
    )
    assert resp.status_code == 200, resp.text
    started = resp.json()
    after = datetime.now(timezone.utc)

    # Typed lowercase and without the dash, normalized as approve normalizes.
    resp = await editor_client.get(
        _read_path(started["user_code"].replace("-", "").lower())
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == READ_FIELDS
    assert body["service_name"] == "instrument-agent"
    assert body["machine_name"] == "ORBI-PC"
    assert body["instrument"] == "Orbi-7"
    assert body["agent_version"] == "2.4.1"
    # The two facts the server recorded on its own: where from, and when.
    assert body["requested_from"] == "203.0.113.7"
    started_at = datetime.fromisoformat(body["started_at"])
    assert started_at.utcoffset() is not None, body["started_at"]
    assert before <= started_at <= after

    # Neither the agent's secret nor any token rides along.
    assert started["device_code"] not in resp.text
    assert "access_token" not in resp.text

    # Reading leaves the pairing pending: it can still be approved.
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_read_of_a_pairing_started_before_the_server_kept_the_time(
    fake_redis, editor_client
):
    """A record written before started_at (and requested_from) reads as unknown."""
    fake_redis.store[pairing_service._code_key("BCDFGH")] = json.dumps(
        {
            "service_name": "file-agent",
            "machine_name": "ORBI-PC",
            "status": "pending",
            "device_code": "d" * 43,
            "access_token": None,
        }
    )

    resp = await editor_client.get(_read_path("BCD-FGH"))

    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "service_name": "file-agent",
        "machine_name": "ORBI-PC",
        "instrument": None,
        "agent_version": None,
        "requested_from": None,
        "started_at": None,
    }


@pytest.mark.asyncio
async def test_read_needs_a_session(fake_redis, public_client):
    started = await _start(public_client)
    resp = await public_client.get(_read_path(started["user_code"]))
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_read_needs_the_editor_role(fake_redis, public_client, guest_client):
    started = await _start(public_client)
    resp = await guest_client.get(_read_path(started["user_code"]))
    assert resp.status_code == 403


class _ReauthMarkers:
    """The step-up check's store: ``hget`` on the marker key. The session's own
    check asks the same store with ``exists``, and no session was signed out."""

    def __init__(self):
        self.present = False

    async def exists(self, key):
        return 0

    async def hget(self, key, field):
        marked = self.present and key.startswith("mascope:mfa:reauth-sessions:")
        return str(time.time() + 60) if marked else None


@pytest_asyncio.fixture
async def enrolled_editor_client(async_session_factory, roles, create_jwt_auth_token):
    """A session of an editor holding a second factor, and its marker store.

    Only ``mfa_enabled`` matters to the step-up check; the account is removed
    afterwards, so the session-wide editor stays unenrolled for the rest.
    """
    async with async_session_factory() as session:
        user = User(
            email="pairing-mfa-editor@test.com",
            username="pairing_mfa_editor",
            hashed_password="123456",
            is_active=True,
            is_verified=True,
            mfa_enabled=True,
            role_id=roles["editor"].role_id,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
    async with AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: create_jwt_auth_token(user)},
    ) as client:
        yield client
    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.id == user.id))
        await session.commit()


@pytest.mark.asyncio
async def test_read_needs_a_recent_second_factor(
    fake_redis, public_client, enrolled_editor_client, monkeypatch
):
    markers = _ReauthMarkers()
    monkeypatch.setattr(reauth.redis_storage_client, "_client", markers)
    started = await _start(public_client)

    resp = await enrolled_editor_client.get(_read_path(started["user_code"]))
    assert resp.status_code == 403
    assert MFA_REAUTH_REQUIRED_CODE in resp.text

    # Once a code was presented, the same session reads the pairing.
    markers.present = True
    resp = await enrolled_editor_client.get(_read_path(started["user_code"]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["machine_name"] == "ORBI-PC"


async def _read_and_approve(editor_client, user_code):
    """The read's answer and approve's, for the same code."""
    read = await editor_client.get(_read_path(user_code))
    approve = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": user_code}
    )
    return read, approve


def _same_refusal(read, approve) -> bool:
    """Whether two error answers say the same, but for each one's own error id."""

    def without_id(resp):
        body = resp.json()
        detail = body.get("detail")
        if isinstance(detail, dict):
            body["detail"] = {k: v for k, v in detail.items() if k != "error_id"}
        return body

    return without_id(read) == without_id(approve)


@pytest.mark.asyncio
async def test_read_answers_an_unknown_code_as_approve_does(fake_redis, editor_client):
    read, approve = await _read_and_approve(editor_client, "XXX-XXX")
    assert read.status_code == approve.status_code == 404
    assert _same_refusal(read, approve), (read.text, approve.text)


@pytest.mark.asyncio
async def test_read_refuses_an_over_long_code_as_approve_does(
    fake_redis, editor_client
):
    read, approve = await _read_and_approve(editor_client, "B" * 17)
    assert read.status_code == approve.status_code == 422


@pytest.mark.asyncio
async def test_read_answers_a_lapsed_code_as_approve_does(
    fake_redis, public_client, editor_client
):
    started = await _start(public_client)
    # What Redis does when the code's time runs out.
    del fake_redis.store[
        pairing_service._code_key(started["user_code"].replace("-", ""))
    ]

    read, approve = await _read_and_approve(editor_client, started["user_code"])
    assert read.status_code == approve.status_code == 404
    assert _same_refusal(read, approve), (read.text, approve.text)


@pytest.mark.asyncio
async def test_read_answers_an_approved_code_as_approve_does(
    fake_redis, public_client, editor_client
):
    started = await _start(public_client)
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200, resp.text

    read, approve = await _read_and_approve(editor_client, started["user_code"])
    assert read.status_code == approve.status_code == 409
    assert _same_refusal(read, approve), (read.text, approve.text)
    # The approved record holds the agent's token until pickup; none of it leaks.
    stored = json.loads(
        fake_redis.store[
            pairing_service._code_key(started["user_code"].replace("-", ""))
        ]
    )
    assert stored["access_token"] not in read.text
    assert started["device_code"] not in read.text


@pytest.mark.asyncio
async def test_pairing_keeps_the_reported_instrument_and_version(
    fake_redis, public_client, editor_client, async_session_factory
):
    # What the agent said about itself when it asked to pair lands on the
    # device row at approval, and the instrument is echoed to the approver.
    started = await _start(
        public_client,
        machine_name="LAB-PC",
        instrument="Orbi-Lab2",
        agent_version="v2.0.0",
    )
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["instrument"] == "Orbi-Lab2"

    async with async_session_factory() as session:
        device = (
            await session.execute(
                select(AgentDevice).where(AgentDevice.name == "LAB-PC")
            )
        ).scalar_one()
    assert device.instrument == "Orbi-Lab2"
    assert device.last_seen_version == "v2.0.0"


@pytest.mark.asyncio
async def test_pairing_refuses_an_instrument_the_server_cannot_file(
    fake_redis, public_client
):
    # The same rule as the instrument segment of a file name: letters, digits
    # and hyphens. Anything else is refused at the door rather than stored and
    # rejected the day routing starts reading it.
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={"service_name": "file-agent", "instrument": "orbi lab"},
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_blank_reported_fields_are_stored_as_nothing(
    fake_redis, public_client, editor_client, async_session_factory
):
    started = await _start(
        public_client, machine_name="BLANK-PC", instrument="  ", agent_version=" "
    )
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["instrument"] is None
    async with async_session_factory() as session:
        device = (
            await session.execute(
                select(AgentDevice).where(AgentDevice.name == "BLANK-PC")
            )
        ).scalar_one()
    assert device.instrument is None
    assert device.last_seen_version is None


@pytest.mark.asyncio
async def test_machine_name_is_sanitized(fake_redis, public_client, editor_client):
    started = await _start(public_client, machine_name="EVIL\r\nNAME\x00 ")
    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200
    assert resp.json()["machine_name"] == "EVILNAME"
    # Stored record agrees (control characters never reach Redis either)
    stored = [json.loads(v) for k, v in fake_redis.store.items() if "code:" in k]
    assert all("\r" not in (rec.get("machine_name") or "") for rec in stored)


@pytest.mark.asyncio
async def test_a_long_agent_version_is_cut_rather_than_refused(
    fake_redis, public_client, editor_client
):
    # `git describe` off a date-style release tag runs past the column's
    # width. Pairing is the only route a machine has to a credential, so a
    # label it reports about itself must never be able to fail it - unlike
    # the instrument beside it, which is what uploads get filed under and is
    # worth refusing when it is wrong.
    long_version = "v2026.09.01-9b9e54d-394-g7e674438e"
    assert len(long_version) > 32

    started = (
        await public_client.post(
            "/api/auth/pairing/start",
            json={
                "service_name": "file-agent",
                "machine_name": "LONG-PC",
                "agent_version": long_version,
            },
        )
    ).json()
    approve = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert approve.status_code == 200, approve.text

    devices = (await editor_client.get("/api/auth/devices")).json()["data"]
    row = next(d for d in devices if d["name"] == "LONG-PC")
    assert row["last_seen_version"] == long_version[:32]


@pytest.mark.asyncio
async def test_pairing_refuses_an_over_long_instrument(fake_redis, public_client):
    # Length is part of the name rule, so an over-long one is refused the
    # same way a badly spelled one is - not silently truncated into a name
    # that would file uploads somewhere nobody asked for.
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={"service_name": "file-agent", "instrument": "A" * 65},
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_a_reported_value_cannot_forge_a_field_in_the_list(
    fake_redis, public_client, editor_client
):
    # Paired machines joins these fields with a middle dot, so a value that
    # carries one would render as several - a machine could describe itself
    # as watching an instrument it does not, in the list a sponsor reads to
    # decide what to revoke.
    started = (
        await public_client.post(
            "/api/auth/pairing/start",
            json={
                "service_name": "file-agent",
                "machine_name": "FORGE-PC",
                "agent_version": "1.0 \u00b7 watching Orbi-Lab2",
            },
        )
    ).json()
    approve = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert approve.status_code == 200, approve.text

    devices = (await editor_client.get("/api/auth/devices")).json()["data"]
    row = next(d for d in devices if d["name"] == "FORGE-PC")
    assert "\u00b7" not in row["last_seen_version"]


@pytest.fixture
def pairing_log(monkeypatch):
    """The pairing service's log calls, as the messages it wrote."""
    logger = MagicMock()
    monkeypatch.setattr(pairing_service, "runtime", SimpleNamespace(logger=logger))
    return lambda: [call.args[0] for call in logger.info.call_args_list]


@pytest.mark.asyncio
async def test_start_and_approval_are_logged_for_audit_without_the_code(
    fake_redis,
    public_client,
    editor_client,
    test_users,
    pairing_log,
    async_session_factory,
):
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={"service_name": "file-agent", "machine_name": "ORBI-PC"},
        headers={"X-Real-IP": "203.0.113.7"},
    )
    assert resp.status_code == 200, resp.text
    started = resp.json()
    raw_code = started["user_code"].replace("-", "")

    (start_line,) = pairing_log()
    assert "file-agent" in start_line and "ORBI-PC" in start_line
    assert "203.0.113.7" in start_line

    resp = await editor_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 200, resp.text
    approve_line = pairing_log()[1]
    editor = test_users["editor"]
    assert editor.username in approve_line and f"user {editor.id}" in approve_line
    assert "file-agent" in approve_line and "ORBI-PC" in approve_line
    # The device the approval created, and where the pairing was asked for.
    async with async_session_factory() as session:
        device = (
            await session.execute(
                select(AgentDevice).where(AgentDevice.name == "ORBI-PC")
            )
        ).scalar_one()
    assert f"device {device.device_id}" in approve_line
    assert f"machine account {device.machine_user_id}" in approve_line
    assert "203.0.113.7" in approve_line

    for line in pairing_log():
        assert raw_code not in line and started["user_code"] not in line
        assert started["device_code"] not in line


@pytest.mark.asyncio
async def test_a_forged_address_header_is_not_logged_as_the_origin(
    fake_redis, public_client, pairing_log
):
    # Reached without nginx, X-Real-IP is whatever the client sends; the audit
    # log records the peer address instead of a string that is not one.
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={"service_name": "file-agent", "machine_name": "ORBI-PC"},
        headers={"X-Real-IP": "approved by admin"},
    )
    assert resp.status_code == 200, resp.text

    (start_line,) = pairing_log()
    assert "approved by admin" not in start_line
    assert start_line.endswith(" from 127.0.0.1")


@pytest.mark.asyncio
async def test_start_never_writes_over_a_code_another_pairing_holds(
    fake_redis, public_client, monkeypatch
):
    """Every draw colliding refuses the start rather than taking the code over.

    Overwriting an approved record would strand its agent's credential, and
    overwriting a pending one would hand its approval to whoever started last.
    """
    held = json.dumps({"status": "approved", "access_token": "theirs"})
    fake_redis.store[pairing_service._code_key("BBBBBB")] = held
    monkeypatch.setattr(pairing_service.secrets, "choice", lambda alphabet: "B")

    resp = await public_client.post(
        "/api/auth/pairing/start", json={"service_name": "file-agent"}
    )

    assert resp.status_code == 503
    assert fake_redis.store == {pairing_service._code_key("BBBBBB"): held}


@pytest.mark.asyncio
async def test_start_and_poll_cannot_complete_a_pairing(fake_redis, public_client):
    """Only the authenticated approve step moves a pairing past pending.

    A start that names a status or a token of its own is still pending, and
    an anonymous approve is refused.
    """
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={
            "service_name": "file-agent",
            "status": "approved",
            "access_token": "forged",
        },
    )
    assert resp.status_code == 200, resp.text
    started = resp.json()

    resp = await public_client.post(
        "/api/auth/pairing/approve", json={"user_code": started["user_code"]}
    )
    assert resp.status_code == 401

    resp = await public_client.post(
        "/api/auth/pairing/poll", json={"device_code": started["device_code"]}
    )
    assert resp.json() == {
        "status": "pending",
        "interval": pairing_service.pairing_settings.POLL_INTERVAL_SECONDS,
    }


class _CountingRedis:
    """The fixed-window commands of the rate limiter, counting for real."""

    def __init__(self):
        self.counts = {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, seconds, nx=False):
        return True

    async def exists(self, *keys):
        # Asked of every cookie: none of these sessions was signed out.
        return 0

    async def ttl(self, key):
        return 60


def _assert_retry_after(resp, *, window: int) -> None:
    """A 429 says when to retry: whole seconds, within the limiter's window."""
    value = resp.headers.get("Retry-After")
    assert value is not None and value.isdigit(), resp.headers
    assert 1 <= int(value) <= window


@pytest.fixture
def live_rate_limiter(monkeypatch):
    """Point the limiter at a counting stub; the ASGI tests otherwise fail open."""
    monkeypatch.setattr(redis_storage_client, "_client", _CountingRedis())


@pytest.mark.asyncio
async def test_start_is_limited_per_address_refused_starts_included(
    fake_redis, live_rate_limiter, public_client
):
    """Ten starts a minute from one address; refused starts count too.

    The security suite trips this limit with starts the server refuses, so
    that a probe creates no pending pairing; that relies on the limiter
    counting a request before its body is validated.
    """
    for _ in range(10):
        resp = await public_client.post(
            "/api/auth/pairing/start", json={"service_name": "mascope_sdk"}
        )
        assert resp.status_code == 422
    resp = await public_client.post(
        "/api/auth/pairing/start", json={"service_name": "file-agent"}
    )
    assert resp.status_code == 429
    _assert_retry_after(resp, window=60)

    # Another address has a budget of its own.
    resp = await public_client.post(
        "/api/auth/pairing/start",
        json={"service_name": "file-agent"},
        headers={"X-Real-IP": "203.0.113.8"},
    )
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_poll_is_limited_per_address(
    fake_redis, live_rate_limiter, public_client
):
    for _ in range(30):
        resp = await public_client.post(
            "/api/auth/pairing/poll", json={"device_code": "x" * 43}
        )
        assert resp.status_code == 200
    resp = await public_client.post(
        "/api/auth/pairing/poll", json={"device_code": "x" * 43}
    )
    assert resp.status_code == 429
    _assert_retry_after(resp, window=60)
