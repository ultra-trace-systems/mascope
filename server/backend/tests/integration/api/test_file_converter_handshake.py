"""Tests: the ``/file-converter`` connect gate holds through a real handshake.

The namespace carries payloads meant for the converter alone, users' access
tokens among them, so its connect handler admits a socket only when it names
itself the converter and presents the deployment's service secret
(:mod:`mascope_backend.socket.events.handlers.file_converter.connection`).
:mod:`tests.unit.socket.test_file_converter_connect_auth` pins that decision by
calling the coroutine directly. What it cannot see is how python-socketio
reaches the coroutine: it calls a connect handler with ``(sid, environ, auth)``
and, on a ``TypeError`` with no auth sent, again with ``(sid, environ)``. A
change to the handler's signature or to how it is registered could take the
gate out of that path while every direct call stays green.

So these drive real Engine.IO handshakes and namespace connects, over the
polling transport, through the application's own ASGI app and its own ``sio``
server, with the handler registered by the application's own import of it, as
:mod:`tests.integration.api.test_socket_origin` drives the origin check. Only
what reaches Redis is stood in for: the server's client manager, for an
in-memory one that keeps rooms the same way without publishing them, and the
presence key the handler writes once it has admitted a socket.
"""

import asyncio
import inspect
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import pytest
import socketio
from httpx import ASGITransport, AsyncClient

from mascope_backend.app.socket_app import sio_app
from mascope_backend.service_token import FILE_CONVERTER_SERVICE_TOKEN
from mascope_backend.socket import sio
from mascope_backend.socket.events.emitters.file_converter import FILE_CONVERTER_ROOM


NAMESPACE = "/file-converter"
ENDPOINT = "/socket.io/?EIO=4&transport=polling"
CONVERTER = {"X-Service-Name": "file-converter"}
_HANDLER_MODULE = "mascope_backend.socket.events.handlers.file_converter.connection"

#: Engine.IO separates the packets of one polling payload with this.
_RECORD_SEPARATOR = "\x1e"
#: The longest a poll may wait for the server's answer. The server's own poll
#: timeout is minutes, so a gate that never answers would otherwise hang the run.
_ANSWER_TIMEOUT_SECONDS = 10
#: What python-socketio answers when the connect handler returns False, as
#: against "Unable to connect" for a namespace it does not serve at all.
_HANDLER_REFUSAL = {"message": "Connection rejected by server"}


@pytest.fixture
def presence(monkeypatch):
    """Stand in for the handler's Redis presence calls; yield the stubs."""
    stubs = {
        "register_service": AsyncMock(return_value=True),
        "start_presence_renewal": MagicMock(),
        "stop_presence_renewal": AsyncMock(),
        "unregister_service": AsyncMock(),
    }
    for name, stub in stubs.items():
        monkeypatch.setattr(f"{_HANDLER_MODULE}.{name}", stub)
    return stubs


@pytest.fixture
def in_memory_rooms(monkeypatch):
    """Give the app's ``sio`` a client manager that keeps rooms in memory.

    The application's manager is Redis-backed: on the first connection it
    starts a listener on the deployment's channel, and it publishes what it
    cannot settle locally. The plain manager keeps rooms exactly as the Redis
    one does for a socket this process holds, which is every socket here. The
    Engine.IO service task is left unstarted, since it would outlive the test's
    event loop.
    """
    manager = socketio.AsyncManager()
    manager.set_server(sio)
    monkeypatch.setattr(sio, "manager", manager)
    monkeypatch.setattr(sio, "manager_initialized", False)
    monkeypatch.setattr(sio.eio, "start_service_task", False)
    return manager


class _Polling:
    """One Engine.IO session over the polling transport, through the app."""

    def __init__(self, client: AsyncClient):
        self._client = client
        self.eio_sid: str | None = None

    async def open(self, headers: dict) -> None:
        resp = await self._client.get(ENDPOINT, headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.text.startswith("0"), resp.text
        self.eio_sid = json.loads(resp.text[1:])["sid"]

    async def send(self, payload: str) -> None:
        resp = await self._client.post(
            f"{ENDPOINT}&sid={self.eio_sid}", content=payload.encode()
        )
        assert resp.status_code == 200, resp.text

    async def receive(self) -> list[str]:
        resp = await asyncio.wait_for(
            self._client.get(f"{ENDPOINT}&sid={self.eio_sid}"),
            _ANSWER_TIMEOUT_SECONDS,
        )
        assert resp.status_code == 200, resp.text
        return resp.text.split(_RECORD_SEPARATOR)


@asynccontextmanager
async def _namespace_connect(headers: dict, auth: dict | None):
    """Handshake, ask to join the namespace, and yield the server's answer.

    The Engine.IO session is closed on the way out, from the client's side as
    a converter going away closes it: a close from the server's side waits for
    the client to poll its close packet, which nothing here would.

    :param headers: What the Engine.IO handshake carries.
    :param auth: The namespace connect's auth payload, or ``None`` to send a
        connect packet with none at all.
    :return: An :class:`_Answer`.
    """
    async with AsyncClient(
        transport=ASGITransport(app=sio_app), base_url="http://backend"
    ) as client:
        session = _Polling(client)
        await session.open(headers)
        try:
            body = "" if auth is None else json.dumps(auth)
            # "4" is an Engine.IO message, "0" a Socket.IO CONNECT.
            await session.send(f"40{NAMESPACE},{body}")
            yield _Answer.read(session.eio_sid, await session.receive())
        finally:
            # "1" is an Engine.IO CLOSE: the server runs the disconnect
            # handlers before it answers. The closed socket would otherwise
            # wait in the server's table for the service task left unstarted.
            await session.send("1")
            sio.eio.sockets.pop(session.eio_sid, None)


@dataclass(frozen=True)
class _Answer:
    """The server's answer to one namespace connect."""

    eio_sid: str
    #: ``"connect"`` or ``"connect_error"``.
    kind: str
    #: The packet's JSON: ``{"sid": ...}``, or the refusal's reason.
    data: dict

    @classmethod
    def read(cls, eio_sid: str, packets: list[str]) -> "_Answer":
        for packet in packets:
            for prefix, kind in (("40", "connect"), ("44", "connect_error")):
                if packet.startswith(f"{prefix}{NAMESPACE},"):
                    data = json.loads(packet[len(prefix) + len(NAMESPACE) + 1 :])
                    return cls(eio_sid, kind, data)
        raise AssertionError(f"no answer to the namespace connect in {packets}")


def _rooms_holding(eio_sid: str) -> list[str]:
    """The namespace's rooms that hold any socket of this Engine.IO session."""
    return [
        room
        for room, members in sio.manager.rooms.get(NAMESPACE, {}).items()
        if eio_sid in members.values()
    ]


@pytest.mark.asyncio
async def test_the_converter_with_the_secret_joins_the_delivery_room(
    in_memory_rooms, presence
):
    """The genuine converter is admitted and put where the emitters deliver."""
    async with _namespace_connect(
        CONVERTER, {"service_token": FILE_CONVERTER_SERVICE_TOKEN}
    ) as answer:
        assert answer.kind == "connect", answer.data
        sid = answer.data["sid"]
        assert FILE_CONVERTER_ROOM in sio.rooms(sid, namespace=NAMESPACE)
        presence["register_service"].assert_awaited_once_with("file-converter", sid)
        presence["start_presence_renewal"].assert_called_once_with(
            "file-converter", sid
        )
        presence["unregister_service"].assert_not_awaited()

    # Going away ran the real disconnect handler, and the room let it go.
    presence["stop_presence_renewal"].assert_awaited_once_with("file-converter", sid)
    presence["unregister_service"].assert_awaited_once_with("file-converter", sid)
    assert _rooms_holding(answer.eio_sid) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("headers", "auth"),
    [
        pytest.param(CONVERTER, None, id="no-auth-payload"),
        pytest.param(CONVERTER, {"service_token": "not-the-secret"}, id="wrong-token"),
        pytest.param(
            {"X-Service-Name": "tof-agent"},
            {"service_token": FILE_CONVERTER_SERVICE_TOKEN},
            id="secret-under-another-name",
        ),
    ],
)
async def test_a_socket_without_both_is_refused_and_joins_nothing(
    in_memory_rooms, presence, headers, auth
):
    """Each is answered with the handler's connect error and holds no room.

    The refusal is the handler's own: python-socketio answers "Unable to
    connect" for a namespace it does not serve, and "Connection rejected by
    server" only when a connect handler returned False.
    """
    async with _namespace_connect(headers, auth) as answer:
        assert answer.kind == "connect_error", answer.data
        assert answer.data == _HANDLER_REFUSAL
        assert _rooms_holding(answer.eio_sid) == []
        presence["register_service"].assert_not_awaited()


def test_the_registered_connect_handler_takes_the_auth_argument():
    """The handler the server dispatches to must be one that can read ``auth``.

    python-socketio calls a connect handler as ``(sid, environ, auth)`` and,
    when no auth payload came and that call raises ``TypeError``, again as
    ``(sid, environ)``. A handler that took only two arguments could never see
    the secret: the server would answer every converter that sends one with an
    error, and the two-argument retry would be the only call that could admit a
    socket. Read off the server's own registry, so a second registration or a
    wrapping decorator shows here as well as an edit of the signature. A
    default for ``auth`` is fine: the retry then never happens.
    """
    handler = sio.handlers[NAMESPACE]["connect"]

    try:
        inspect.signature(handler).bind("sid", {}, {"service_token": "x"})
    except TypeError as exc:
        pytest.fail(
            f"the {NAMESPACE} connect handler takes no auth argument ({exc}), "
            "so it can never read the service secret"
        )
