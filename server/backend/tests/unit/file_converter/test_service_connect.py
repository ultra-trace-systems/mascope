"""
Tests for the converter's startup wait (``service.wait_for_backend``).

The converter starts alongside the backend, so connection refusals during
startup are routine: they must be retried quietly (no ERROR-level records,
which the monitoring sink would forward to GlitchTip) and escalate to a
single WARNING only when the backend stays unreachable well past a normal
startup. A backend that answers but refuses the converter's service token is
not coming up: that is one fingerprinted WARNING at once, for the startup wait
and for the library's reconnects alike, and never the "unreachable" one.
"""

from unittest.mock import MagicMock, patch

import pytest
import socketio
from test_utils import captured_logs

from mascope_backend.file_converter import service
from mascope_backend.file_converter.socket.client import (
    TOKEN_REFUSED_FINGERPRINT,
    FileConverterSocketClient,
)
from mascope_runtime.logging import SENTRY_FINGERPRINT


@pytest.fixture()
def shutdown_event():
    """A SHUTDOWN_EVENT stand-in that never sleeps and is never set."""
    event = MagicMock()
    event.is_set.return_value = False
    event.wait.return_value = False
    with patch.object(service, "SHUTDOWN_EVENT", event):
        yield event


def _unreachable_client() -> MagicMock:
    """A client whose failed attempts are a backend not reached, not refused."""
    return MagicMock(token_refused=False)


@pytest.fixture()
def logger():
    # runtime.logger is a read-only property; swap the module's runtime
    # reference so the logger calls land on a plain mock.
    fake_runtime = MagicMock()
    with patch.object(service, "runtime", fake_runtime):
        yield fake_runtime.logger


def test_retries_quietly_until_connected(shutdown_event, logger):
    client = _unreachable_client()
    client.connect.side_effect = [Exception("refused"), Exception("refused"), None]

    with patch.object(service, "SOCKET_CLIENT", client):
        assert service.wait_for_backend() is True

    assert client.connect.call_count == 3
    # Startup refusals are routine: INFO only, nothing the monitoring
    # sink (WARNING+) would forward to GlitchTip.
    logger.error.assert_not_called()
    logger.exception.assert_not_called()
    logger.warning.assert_not_called()


def test_backoff_delays_double_up_to_the_cap(shutdown_event, logger):
    client = _unreachable_client()
    client.connect.side_effect = [Exception("refused")] * 8 + [None]

    with patch.object(service, "SOCKET_CLIENT", client):
        assert service.wait_for_backend() is True

    delays = [call.args[0] for call in shutdown_event.wait.call_args_list]
    assert delays == [1, 2, 4, 8, 16, 30, 30, 30]


def test_warns_once_when_the_wait_stops_looking_like_a_startup(
    shutdown_event, logger, monkeypatch
):
    monkeypatch.setattr(service, "CONNECT_WARN_AFTER_S", 3)
    client = _unreachable_client()
    client.connect.side_effect = [Exception("refused")] * 5 + [None]

    with patch.object(service, "SOCKET_CLIENT", client):
        assert service.wait_for_backend() is True

    # One WARNING (= one monitored event), not one per attempt
    assert logger.warning.call_count == 1
    logger.error.assert_not_called()


def test_returns_false_on_shutdown_without_connecting(logger):
    event = MagicMock()
    event.is_set.return_value = True
    client = MagicMock()

    with (
        patch.object(service, "SHUTDOWN_EVENT", event),
        patch.object(service, "SOCKET_CLIENT", client),
    ):
        assert service.wait_for_backend() is False

    client.connect.assert_not_called()


# What python-socketio (5.18, the lockfile's) hands the converter, read off a
# live server: a backend that refuses the namespace connect sends this as the
# reason of ``connect_error`` and ``sio.connect`` raises the second; a backend
# that cannot be reached (connection refused, name not resolved) gives the
# third as both. The library's reconnects after a drop send the same
# ``connect_error`` events and raise nothing anyone sees.
REFUSED_REASON = {"message": "Connection rejected by server"}
REFUSED_ERROR = "One or more namespaces failed to connect: /file-converter"
UNREACHABLE = "Connection error"


@pytest.fixture()
def real_client():
    """The converter's client, its handlers registered, with no socket.

    Each scripted attempt runs the client's own ``connect_error`` or
    ``connect`` handler, as python-socketio does before ``connect`` returns
    or raises.
    """
    client = FileConverterSocketClient("http://backend.invalid")
    attempts: list[str] = []

    def connect(*args, **kwargs):
        outcome = attempts.pop(0)
        if outcome == "connected":
            client.sio._trigger_event("connect", "/file-converter")
            return
        if outcome == "refused":
            client.sio._trigger_event(
                "connect_error", "/file-converter", REFUSED_REASON
            )
            raise socketio.exceptions.ConnectionError(REFUSED_ERROR)
        client.sio._trigger_event("connect_error", "/file-converter", UNREACHABLE)
        raise socketio.exceptions.ConnectionError(UNREACHABLE)

    client.sio.connect = MagicMock(side_effect=connect)
    client.attempts = attempts
    with patch.object(service, "SOCKET_CLIENT", client):
        yield client


def _refusal_warnings(records):
    return [
        r
        for r in records
        if r["level"].name == "WARNING"
        and r["extra"].get(SENTRY_FINGERPRINT) == [TOKEN_REFUSED_FINGERPRINT]
    ]


def test_a_refused_token_warns_once_at_once_however_long_it_lasts(
    shutdown_event, logger, real_client
):
    # Far past CONNECT_WARN_AFTER_S: 1+2+4+8+16+30*10 s of refusals
    real_client.attempts.extend(["refused"] * 15 + ["connected"])

    with captured_logs("DEBUG") as records:
        assert service.wait_for_backend() is True

    warnings = _refusal_warnings(records)
    assert len(warnings) == 1
    assert "refused the file converter's service token" in warnings[0]["message"]
    assert "jwt_secret_key" in warnings[0]["message"]
    assert "restart the file converter" in warnings[0]["message"]
    # Every record of the client's at WARNING or above is that one
    assert [r for r in records if r["level"].no >= 30] == warnings
    # The repeats are at DEBUG
    repeats = [r for r in records if "again" in r["message"]]
    assert len(repeats) == 14
    assert {r["level"].name for r in repeats} == {"DEBUG"}
    # The wait neither warns that the backend is unreachable nor logs the
    # refusals as a backend not ready yet
    logger.warning.assert_not_called()
    assert not any("not ready" in c.args[0] for c in logger.info.call_args_list)
    # It kept retrying with the usual backoff
    delays = [call.args[0] for call in shutdown_event.wait.call_args_list]
    assert delays == [1, 2, 4, 8, 16] + [30] * 10


def test_the_warning_is_logged_at_the_first_refusal(
    shutdown_event, logger, real_client
):
    real_client.attempts.extend(["refused", "connected"])

    with captured_logs("WARNING") as records:
        assert service.wait_for_backend() is True

    assert len(_refusal_warnings(records)) == 1


def test_an_unreachable_backend_logs_as_before(
    shutdown_event, logger, monkeypatch, real_client
):
    monkeypatch.setattr(service, "CONNECT_WARN_AFTER_S", 3)
    real_client.attempts.extend(["unreachable"] * 5 + ["connected"])

    with captured_logs("DEBUG") as records:
        assert service.wait_for_backend() is True

    assert _refusal_warnings(records) == []
    assert not any("refused" in r["message"] for r in records)
    not_ready = [c for c in logger.info.call_args_list if "not ready" in c.args[0]]
    assert len(not_ready) == 5
    assert logger.warning.call_count == 1
    assert "still unreachable" in logger.warning.call_args.args[0]


def test_a_refusal_that_turns_into_a_connect_logs_connected_once(
    shutdown_event, logger, real_client
):
    real_client.attempts.extend(["refused", "refused", "connected"])

    with captured_logs("INFO") as records:
        assert service.wait_for_backend() is True

    connected = [c for c in logger.info.call_args_list if "Connected" in c.args[0]]
    assert len(connected) == 1
    assert len(_refusal_warnings(records)) == 1
    assert real_client.token_refused is False


def test_a_new_stretch_of_refusals_warns_again(shutdown_event, logger, real_client):
    # Accepted, then refused after a drop: a new secret on one side only
    real_client.attempts.extend(["refused", "connected"])
    with captured_logs("WARNING") as records:
        assert service.wait_for_backend() is True
        real_client.sio.connected = False
        real_client.attempts.extend(["refused", "connected"])
        assert service.wait_for_backend() is True

    assert len(_refusal_warnings(records)) == 2


def test_an_unreachable_spell_ends_a_stretch_of_refusals(real_client):
    # A backend restarted in between is a new stretch: whether the restart
    # took the new secret is worth saying again when it still refuses
    with captured_logs("WARNING") as records:
        for outcome in ["refused", "unreachable", "refused"]:
            real_client.attempts.append(outcome)
            with pytest.raises(socketio.exceptions.ConnectionError):
                real_client.connect()

    assert len(_refusal_warnings(records)) == 2


def test_a_reconnect_after_a_drop_is_read_the_same_way(real_client):
    """The library's own reconnects go through the same ``connect_error``
    handler and raise nothing the wait sees: the refusal is reported there."""
    with captured_logs("DEBUG") as records:
        for _ in range(3):
            real_client.sio._trigger_event(
                "connect_error", "/file-converter", REFUSED_REASON
            )
        assert real_client.token_refused is True
        real_client.sio._trigger_event("connect", "/file-converter")

    assert len(_refusal_warnings(records)) == 1
    assert real_client.token_refused is False


def test_the_reconnects_of_an_unreachable_backend_say_nothing_new(real_client):
    with captured_logs("DEBUG") as records:
        real_client.sio._trigger_event("connect_error", "/file-converter", UNREACHABLE)

    assert records == []
    assert real_client.token_refused is False
