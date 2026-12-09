"""
python-socketio's Redis retry lines file no monitoring event.

The runtime turns on sentry-sdk's stdlib logging integration, which files
every stdlib ERROR record as an event whatever the logger's handlers do with
it. The Redis manager python-socketio runs logs "Cannot receive from
redis... retrying in N secs" at ERROR on each reconnect attempt, so every
Redis restart filed one monitoring issue per retry delay, even though
``SocketLoggingHandler`` clamps such a line to INFO. Its other ERROR lines
mean cross-worker events were lost, and must still be filed.

python-engineio logs "Invalid session <id> (further occurrences ...)" at ERROR
the first time a worker meets a request for a session it does not hold. The
integration filed each id as a monitoring issue of its own. The line is logged
at WARNING without its id instead, and files one issue through the runtime's
monitoring sink, while engineio's other ERROR lines are still filed.

These run a real SDK client, on the options the runtime starts it with, with a
transport that records what it would send, so they check the integration
itself, not a stand-in for it.
"""

import logging

import engineio
import pytest
import sentry_sdk
from sentry_sdk.transport import Transport
from test_utils import captured_logs

from mascope_backend.runtime import runtime
from mascope_backend.socket.logging import (
    ENGINEIO_LOGGER_NAME,
    EngineioBadSessionFilter,
    get_socket_logger,
)
from mascope_backend.socket.server import create_socket_server
from mascope_runtime import logging as runtime_logging


class _RecordingTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.events: list[dict] = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            if (event := item.get_event()) is not None:
                self.events.append(event)


@pytest.fixture
def sent_events():
    """A live SDK client on the runtime's options; the events it sends."""
    previous = sentry_sdk.get_client()
    transport = _RecordingTransport()
    sentry_sdk.init(
        dsn="http://key@localhost:9/1",
        transport=transport,
        **runtime_logging._sentry_options("test", None),
    )
    try:
        yield transport.events
    finally:
        sentry_sdk.flush()
        sentry_sdk.get_global_scope().set_client(previous)


def _messages(events: list[dict]) -> list[str]:
    return [(event.get("logentry") or {}).get("message", "") for event in events]


@pytest.mark.parametrize(
    "message",
    [
        "Cannot receive from redis... retrying in 1 secs",
        "Cannot receive from redis... retrying in 8 secs",
        "Cannot publish to redis... retrying",
    ],
)
def test_a_redis_retry_line_files_no_event(sent_events, message):
    logger = get_socket_logger()

    with captured_logs(level="DEBUG") as records:
        logger.error(message, extra={"redis_exception": "Connection closed by server."})
    sentry_sdk.flush()

    assert message not in _messages(sent_events)
    # Still in the logs, at INFO.
    assert [r["level"].name for r in records if r["message"] == message] == ["INFO"]


@pytest.mark.parametrize(
    "message",
    [
        "pubsub listen() exited unexpectedly",
        "Cannot publish to redis... giving up",
    ],
)
def test_a_socketio_line_that_lost_events_is_still_reported(sent_events, message):
    """Only the retry lines are downgraded, not the socket logger at large."""
    logger = get_socket_logger()

    logger.error(message, extra={"redis_exception": "Connection closed by server."})
    sentry_sdk.flush()

    assert message in _messages(sent_events)


# --- python-engineio's "Invalid session" lines ------------------------------


@pytest.fixture
def sent_by_sink(sent_events):
    """The live client's events, with the runtime's monitoring sink installed too."""
    sink_id = runtime.logger.add(
        runtime_logging._sentry_sink, level="WARNING", enqueue=False, catch=False
    )
    try:
        yield sent_events
    finally:
        runtime.logger.remove(sink_id)


def _engineio_log_error_once(message: str, key: str) -> None:
    """Log as a fresh engineio server does the first time it meets ``key``."""
    engineio.AsyncServer(logger=False, async_mode="asgi")._log_error_once(message, key)


def _from_integration(events: list[dict]) -> list[dict]:
    return [e for e in events if e.get("logger") == ENGINEIO_LOGGER_NAME]


def _from_sink(events: list[dict]) -> list[dict]:
    return [e for e in events if "log_level" in (e.get("tags") or {})]


@pytest.mark.parametrize(
    "what", ["Invalid session", "'Session not found'", "'Session is disconnected'"]
)
def test_an_invalid_session_line_is_one_warning_without_its_id(sent_by_sink, what):
    with captured_logs(level="DEBUG") as records:
        _engineio_log_error_once(f"{what} abc", "bad-sid")
        _engineio_log_error_once(f"{what} xyz", "bad-sid")
    sentry_sdk.flush()

    # Nothing through the SDK's logging integration, where each id was an issue.
    assert _from_integration(sent_by_sink) == []
    # In the logs at WARNING, the id left out.
    logged = [r for r in records if r["message"].startswith(what)]
    assert [r["level"].name for r in logged] == ["WARNING", "WARNING"]
    assert {r["message"] for r in logged} == {
        f"{what} <sid> (further occurrences of this error will be logged "
        "with level INFO)"
    }
    # Through the sink: one issue for both ids.
    filed = _from_sink(sent_by_sink)
    assert [e["level"] for e in filed] == ["warning", "warning"]
    assert len({tuple(e["fingerprint"]) for e in filed}) == 1
    texts = _messages(sent_by_sink) + [e.get("message", "") for e in sent_by_sink]
    assert not any("abc" in t or "xyz" in t for t in texts)


def test_a_post_with_no_session_keeps_its_none(sent_by_sink):
    """engineio writes "Invalid session None" for a POST that names no session."""
    with captured_logs(level="DEBUG") as records:
        _engineio_log_error_once("Invalid session None", "bad-sid")

    assert [r["message"] for r in records if r["level"].name == "WARNING"] == [
        "Invalid session None (further occurrences of this error will be "
        "logged with level INFO)"
    ]


def test_an_info_line_passes_unchanged():
    """engineio's INFO repeats are not raised to WARNING."""
    record = logging.LogRecord(
        ENGINEIO_LOGGER_NAME, logging.INFO, __file__, 1, "Invalid session abc", (), None
    )

    assert EngineioBadSessionFilter().filter(record) is True
    assert (record.levelno, record.getMessage()) == (
        logging.INFO,
        "Invalid session abc",
    )


@pytest.mark.parametrize(
    ("message", "key"),
    [
        ("Invalid websocket upgrade", "bad-upgrade"),
        ("Socket for session abc is not connected", "not-connected"),
    ],
)
def test_engineios_other_errors_are_still_filed(sent_by_sink, message, key):
    _engineio_log_error_once(message, key)
    sentry_sdk.flush()

    assert [e["level"] for e in _from_integration(sent_by_sink)] == ["error"]
    assert _messages(_from_integration(sent_by_sink))[0].startswith(message)


def test_the_socket_server_attaches_the_filter():
    engineio_logger = logging.getLogger(ENGINEIO_LOGGER_NAME)
    for existing in [
        f for f in engineio_logger.filters if isinstance(f, EngineioBadSessionFilter)
    ]:
        engineio_logger.removeFilter(existing)

    create_socket_server()

    assert any(isinstance(f, EngineioBadSessionFilter) for f in engineio_logger.filters)
