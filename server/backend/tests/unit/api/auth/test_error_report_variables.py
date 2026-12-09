"""Tests: what an error report carries from the auth package's own frames.

An exception that passes through a Mascope frame is reported with the frame's
variables, and sentry-sdk filters a variable by its own name only, never by
what it holds. The auth package holds credentials under names it cannot tell:
Turnstile's siteverify form as ``payload``, the address a pairing was asked
for from as ``requested_from``, the agent's pairing secret as
``device_code``, the Redis record that carries an issued token as ``raw``.
The runtime sends that package's frames without their variables
(``_SENTRY_NO_VARIABLES_MODULES`` in ``mascope_runtime.logging``).

Each test drives the real function into an exception it does not catch,
reports it to a live SDK client on the runtime's options, as the web
framework's integration reports an unhandled one, and searches what the
client would send for the values the frames held.
"""

import json
from types import SimpleNamespace

import httpx
import pytest
import sentry_sdk
from test_utils import sentry_events

from mascope_backend.api.new.auth import turnstile
from mascope_backend.api.new.auth.pairing import service as pairing_service


def _sent(events: list[dict]) -> str:
    """
    The events as JSON, less the source lines around each frame.

    Those lines are code, this module's among them, not values a frame held.
    """
    for event in events:
        for value in (event.get("exception") or {}).get("values", []):
            for frame in (value.get("stacktrace") or {}).get("frames", []):
                for context in ("pre_context", "context_line", "post_context"):
                    frame.pop(context, None)
    return json.dumps(events)


def _frame(events: list[dict], function: str) -> dict:
    """The one frame of ``function`` in the one exception event."""
    (event,) = [e for e in events if "exception" in e]
    frames = event["exception"]["values"][-1]["stacktrace"]["frames"]
    (frame,) = [f for f in frames if f["function"] == function]
    return frame


class _Unexpected(Exception):
    """An error none of the functions here catches."""


# Joined at run time: a literal is code, not a value a frame held.
ADDRESS = ".".join(("203", "0", "113", "41"))
SECRET = "-".join(("turnstile", "secret", "value"))
TOKEN = "-".join(("widget", "token", "value"))
DEVICE_CODE = "-".join(("device", "code", "value"))
ACCESS_TOKEN = "-".join(("issued", "access", "token"))


@pytest.mark.asyncio
async def test_turnstile_sends_neither_its_secret_nor_the_token_or_address(
    monkeypatch, tmp_path
):
    """
    The siteverify call catches a network error and a bad answer only; any
    other error leaves ``verify_turnstile`` with its form in ``payload``: the
    site's secret, the visitor's token and their address.
    """
    secret_file = tmp_path / "turnstile_secret_key.txt"
    secret_file.write_text(SECRET + "\n", encoding="utf-8")
    monkeypatch.setenv("MASCOPE_TURNSTILE_SITE_KEY", "a-site-key")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY_FILE", str(secret_file))

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, data=None, **kwargs):
            raise _Unexpected("siteverify broke")

    # Swap the module as turnstile sees it, not httpx.AsyncClient itself:
    # the SDK's httpx integration patches that class when a client starts.
    monkeypatch.setattr(
        turnstile,
        "httpx",
        SimpleNamespace(AsyncClient=_Client, HTTPError=httpx.HTTPError),
    )
    request = SimpleNamespace(headers={"x-real-ip": ADDRESS}, client=None)

    with sentry_events() as events:
        try:
            await turnstile.verify_turnstile(request, TOKEN)
        except _Unexpected:
            sentry_sdk.capture_exception()

    assert "vars" not in _frame(events, "verify_turnstile")
    sent = _sent(events)
    for value in (SECRET, TOKEN, ADDRESS):
        assert value not in sent


class _PairingRedis:
    """Redis for the pairing service: answers ``get`` from ``store``, and
    raises ``_Unexpected`` from the commands named in ``failing``."""

    def __init__(self, store: dict | None = None, failing: tuple[str, ...] = ()):
        self.store = dict(store or {})
        self.failing = failing

    def _check(self, command: str) -> None:
        if command in self.failing:
            raise _Unexpected(f"{command} broke")

    async def set(self, key, value, ex=None, nx=False):
        self._check("set")
        self.store[key] = value
        return True

    async def setex(self, key, ttl, value):
        self._check("setex")
        self.store[key] = value

    async def get(self, key):
        self._check("get")
        return self.store.get(key)

    async def delete(self, key):
        self._check("delete")
        self.store.pop(key, None)


@pytest.mark.asyncio
async def test_starting_a_pairing_sends_neither_the_address_nor_the_device_code(
    monkeypatch,
):
    """``start_pairing`` holds the client's address as ``requested_from``."""
    monkeypatch.setattr(
        pairing_service, "_redis", lambda: _PairingRedis(failing=("set",))
    )
    monkeypatch.setattr(
        pairing_service.secrets, "token_urlsafe", lambda nbytes=None: DEVICE_CODE
    )

    with sentry_events() as events:
        try:
            await pairing_service.start_pairing(
                "file-agent", "lab-pc", requested_from=ADDRESS
            )
        except _Unexpected:
            sentry_sdk.capture_exception()

    assert "vars" not in _frame(events, "start_pairing")
    sent = _sent(events)
    for value in (ADDRESS, DEVICE_CODE):
        assert value not in sent


@pytest.mark.asyncio
async def test_handing_out_a_token_sends_neither_it_nor_the_device_code(
    monkeypatch,
):
    """
    ``poll_pairing`` holds the approved record, issued token and all, as the
    JSON string ``raw`` and the dict ``record`` while it deletes the pairing.
    """
    user_code = "BCD234"
    record = {
        "service_name": "file-agent",
        "machine_name": "lab-pc",
        "requested_from": ADDRESS,
        "status": "approved",
        "device_code": DEVICE_CODE,
        "access_token": ACCESS_TOKEN,
    }
    redis = _PairingRedis(
        store={
            pairing_service._device_key(DEVICE_CODE): user_code,
            pairing_service._code_key(user_code): json.dumps(record),
        },
        failing=("delete",),
    )
    monkeypatch.setattr(pairing_service, "_redis", lambda: redis)

    with sentry_events() as events:
        try:
            await pairing_service.poll_pairing(DEVICE_CODE)
        except _Unexpected:
            sentry_sdk.capture_exception()

    assert "vars" not in _frame(events, "poll_pairing")
    sent = _sent(events)
    for value in (ACCESS_TOKEN, DEVICE_CODE, ADDRESS):
        assert value not in sent
