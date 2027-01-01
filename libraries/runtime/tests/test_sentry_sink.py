"""
Tests for the optional GlitchTip/Sentry error sink (`mascope_runtime.logging`).

The sink is entirely gated on ``MASCOPE_SENTRY_DSN`` and forwards WARNING+ loguru
records to GlitchTip via ``sentry-sdk``. These tests inject a fake ``sentry_sdk``
into ``sys.modules`` so they run without the optional ``sentry`` extra installed,
and cover: the default-OFF gate, init wiring/idempotency, the WARNING+ capture
paths (message vs exception), how each is grouped (call-site fingerprint, bound
override, log entry beside an exception), the SDK-loop guard, the bound
opt-out, never-raise
behavior, and the CLI and ad-hoc script exclusions in ``RuntimeLogging.configure``.
One test drives a real loguru logger end to end.

The last sections start the real SDK on the options ``_init_sentry`` passes it,
where it is installed: sentry-sdk refuses an option it does not know, and what
it collects around an event is set by those options, so only the real client
can tell that the options hold and that a request's cookies, credentials and
client address stay out of the event, and that what Mascope's own frames hold
is filtered inside them.
"""

import dataclasses
import json
import logging as std_logging
import sys
import time
import types

import pytest

import mascope_runtime.logging as rl
from mascope_runtime.config import RuntimeConfigLoader


# --- fake sentry_sdk -------------------------------------------------------


class _FakeScope:
    def __init__(self):
        self.level = None
        self.tags = {}
        self.extras = {}
        self.fingerprint = None
        self.event_processors = []

    def set_level(self, value):
        self.level = value

    def set_tag(self, key, value):
        self.tags[key] = value

    def set_extra(self, key, value):
        self.extras[key] = value

    def add_event_processor(self, func):
        self.event_processors.append(func)

    def process(self, event):
        """Run the scope's processors over an event, as the SDK would."""
        for func in self.event_processors:
            event = func(event, {})
        return event

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


#: The SDK's integration modules ``_sentry_options`` imports, by class name.
_FAKE_INTEGRATIONS = {
    "fastapi": "FastApiIntegration",
    "logging": "LoggingIntegration",
    "starlette": "StarletteIntegration",
    "unraisablehook": "UnraisablehookIntegration",
}


def _install_fake_sentry(monkeypatch):
    """
    Build a fake sentry_sdk (+ integration submodules) and register it.

    Through ``monkeypatch``, so the real SDK's modules, where installed, are
    back in ``sys.modules`` after the test: a second copy of the SDK imported
    later in the run would not be the one the backend tests configure.
    """
    mod = types.ModuleType("sentry_sdk")
    mod.init_calls = []
    mod.captured = []
    mod.last_scope = None

    def init(**kwargs):
        mod.init_calls.append(kwargs)

    def new_scope():
        mod.last_scope = _FakeScope()
        return mod.last_scope

    def capture_exception(error=None, **kwargs):
        mod.captured.append(("exc", error))

    def capture_message(message, level=None, **kwargs):
        mod.captured.append(("msg", message, level))

    mod.init = init
    mod.new_scope = new_scope
    mod.capture_exception = capture_exception
    mod.capture_message = capture_message

    monkeypatch.setitem(sys.modules, "sentry_sdk", mod)
    monkeypatch.setitem(
        sys.modules,
        "sentry_sdk.integrations",
        types.ModuleType("sentry_sdk.integrations"),
    )
    for sub, cls in _FAKE_INTEGRATIONS.items():
        submod = types.ModuleType(f"sentry_sdk.integrations.{sub}")
        setattr(submod, cls, type(cls, (), {"__init__": lambda self, *a, **k: None}))
        monkeypatch.setitem(sys.modules, f"sentry_sdk.integrations.{sub}", submod)
    return mod


@pytest.fixture
def fake_sentry(monkeypatch):
    """Inject a fake sentry_sdk and reset the one-time init guard."""
    monkeypatch.setattr(rl, "_sentry_ready", False)
    return _install_fake_sentry(monkeypatch)


# --- fake loguru record ----------------------------------------------------


class _Level:
    def __init__(self, name):
        self.name = name


class _Exc:
    def __init__(self, type_, value, traceback):
        self.type = type_
        self.value = value
        self.traceback = traceback


class _Message:
    def __init__(self, record):
        self.record = record


def _msg(
    name="app.module",
    level="ERROR",
    message="boom",
    exc=None,
    function="work",
    line=42,
    extra=None,
):
    return _Message(
        {
            "name": name,
            "level": _Level(level),
            "message": message,
            "exception": exc,
            "function": function,
            "line": line,
            "extra": extra or {},
        }
    )


# --- _init_sentry ----------------------------------------------------------


def test_init_off_by_default(monkeypatch):
    monkeypatch.delenv("MASCOPE_SENTRY_DSN", raising=False)
    monkeypatch.setattr(rl, "_sentry_ready", False)
    assert rl._init_sentry("prod", "v1.0.0") is False


def test_init_enables_with_dsn(monkeypatch, fake_sentry):
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    assert rl._init_sentry("prod", "v1.2.3") is True

    assert len(fake_sentry.init_calls) == 1
    call = fake_sentry.init_calls[0]
    assert call["dsn"] == "http://key@host:8000/1"
    assert call["environment"] == "prod"
    assert call["release"] == "v1.2.3"
    assert call["traces_sample_rate"] is None
    assert call["auto_session_tracking"] is False
    assert call["attach_stacktrace"] is False
    assert call["data_collection"]["user_info"] is False
    assert call["data_collection"]["cookies"] == {"mode": "off"}
    assert call["data_collection"]["http_bodies"] == []
    # No Redis or SQL argument values, no queue message bodies.
    assert call["data_collection"]["database_query_data"] is False
    assert call["data_collection"]["queues"] is False


def test_init_is_idempotent(monkeypatch, fake_sentry):
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    assert rl._init_sentry("prod", None) is True
    assert rl._init_sentry("prod", None) is True
    assert len(fake_sentry.init_calls) == 1  # not re-initialized


def test_init_missing_sdk_returns_false(monkeypatch):
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    monkeypatch.setattr(rl, "_sentry_ready", False)
    # sys.modules[name] = None makes `import name` raise ImportError.
    monkeypatch.setitem(sys.modules, "sentry_sdk", None)
    assert rl._init_sentry("prod", None) is False


def test_init_server_name_from_env(monkeypatch, fake_sentry):
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    monkeypatch.setenv("MASCOPE_ENV", "site1")
    assert rl._init_sentry("prod", None) is True
    assert fake_sentry.init_calls[0]["server_name"] == "site1"


def test_init_traces_off_by_default(monkeypatch, fake_sentry):
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    monkeypatch.delenv("MASCOPE_SENTRY_TRACES_RATE", raising=False)
    assert rl._init_sentry("prod", None) is True
    # None, not 0.0: sentry-sdk 3 counts a rate of 0 as tracing on.
    assert fake_sentry.init_calls[0]["traces_sample_rate"] is None


def test_init_traces_rate_zero_is_off(monkeypatch, fake_sentry):
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    monkeypatch.setenv("MASCOPE_SENTRY_TRACES_RATE", "0")
    assert rl._init_sentry("prod", None) is True
    assert fake_sentry.init_calls[0]["traces_sample_rate"] is None


def test_init_traces_rate_from_env(monkeypatch, fake_sentry):
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    monkeypatch.setenv("MASCOPE_SENTRY_TRACES_RATE", "0.1")
    assert rl._init_sentry("prod", None) is True
    assert fake_sentry.init_calls[0]["traces_sample_rate"] == 0.1


@pytest.mark.parametrize("raw", ["banana", "1.5", "-0.1", "nan", ""])
def test_traces_rate_rejects_bad_values(monkeypatch, raw):
    """Anything but a number in [0, 1] keeps tracing off (and must not raise)."""
    monkeypatch.setenv("MASCOPE_SENTRY_TRACES_RATE", raw)
    assert rl._traces_sample_rate() is None


def test_init_server_name_falls_back_to_hostname(monkeypatch, fake_sentry):
    # No MASCOPE_ENV -> pass None so the SDK falls back to the hostname.
    monkeypatch.setenv("MASCOPE_SENTRY_DSN", "http://key@host:8000/1")
    monkeypatch.delenv("MASCOPE_ENV", raising=False)
    assert rl._init_sentry("prod", None) is True
    assert fake_sentry.init_calls[0]["server_name"] is None


# --- _sentry_sink ----------------------------------------------------------


def test_sink_captures_exception(fake_sentry):
    err = ValueError("nope")
    rl._sentry_sink(_msg(level="ERROR", exc=_Exc(ValueError, err, None)))

    assert fake_sentry.captured == [("exc", (ValueError, err, None))]
    assert fake_sentry.last_scope.level == "error"
    assert fake_sentry.last_scope.tags["log_level"] == "ERROR"
    assert fake_sentry.last_scope.tags["logger"] == "app.module"


def test_sink_keeps_the_log_line_beside_the_exception(fake_sentry):
    """The line names what failed - a file, a batch - and the exception alone
    rarely does; dropping it left raw file failures unattributable."""
    err = OSError(22, "Invalid argument")
    rl._sentry_sink(
        _msg(
            level="ERROR",
            message="Failed to process file run_042.raw (1048576 bytes)",
            exc=_Exc(OSError, err, None),
        )
    )

    assert fake_sentry.captured == [("exc", (OSError, err, None))]
    # As the event's log entry, which monitoring shows beside the exception
    # without letting it change the issue's title or grouping.
    event = fake_sentry.last_scope.process({"exception": {"values": []}})
    assert event["logentry"] == {
        "formatted": "Failed to process file run_042.raw (1048576 bytes)"
    }
    assert event["exception"] == {"values": []}


def test_sink_leaves_exception_grouping_to_the_exception(fake_sentry):
    """Exceptions already group by their own title - type and first message
    line - and location; a call-site fingerprint would merge every exception
    one handler catches into one issue."""
    err = ValueError("nope")
    rl._sentry_sink(_msg(level="ERROR", exc=_Exc(ValueError, err, None)))
    assert fake_sentry.last_scope.fingerprint is None


def test_sink_captures_message_without_exception(fake_sentry):
    rl._sentry_sink(_msg(level="WARNING", message="disk almost full", exc=None))

    assert fake_sentry.captured == [("msg", "disk almost full", None)]
    assert fake_sentry.last_scope.level == "warning"


def test_sink_groups_messages_by_call_site(fake_sentry):
    """Warnings that embed a path or id group into one issue per logging call,
    not one per entity they name."""
    for path in ("/streams/a.raw", "/streams/b.raw"):
        rl._sentry_sink(
            _msg(
                name="mascope_backend.file_converter.base_processor",
                level="WARNING",
                message=f"worker died holding {path}",
                function="requeue_inflight",
                line=118,
            )
        )
        assert fake_sentry.last_scope.fingerprint == [
            "mascope_backend.file_converter.base_processor:requeue_inflight:118"
        ]

    assert [c[1] for c in fake_sentry.captured] == [
        "worker died holding /streams/a.raw",
        "worker died holding /streams/b.raw",
    ]


def test_sink_separates_call_sites_in_one_function(fake_sentry):
    rl._sentry_sink(_msg(level="WARNING", function="work", line=10))
    first = fake_sentry.last_scope.fingerprint
    rl._sentry_sink(_msg(level="WARNING", function="work", line=20))
    assert fake_sentry.last_scope.fingerprint != first


def test_sink_honours_a_bound_fingerprint(fake_sentry):
    """A call site grouped per entity on purpose keeps its own key."""
    rl._sentry_sink(
        _msg(
            level="WARNING",
            message="drift on instrument X",
            extra={rl.SENTRY_FINGERPRINT: ["drift:X"]},
        )
    )
    assert fake_sentry.last_scope.fingerprint == ["drift:X"]


def test_sink_bound_default_restores_text_grouping(fake_sentry):
    rl._sentry_sink(
        _msg(level="WARNING", extra={rl.SENTRY_FINGERPRINT: ["{{ default }}"]})
    )
    assert fake_sentry.last_scope.fingerprint == ["{{ default }}"]


@pytest.mark.parametrize(
    "bound, expected",
    [
        ("drift:X", ["drift:X"]),  # one part, not one per character
        (("drift", 7), ["drift", "7"]),
        (7, ["7"]),
    ],
)
def test_sink_normalizes_a_bound_fingerprint(fake_sentry, bound, expected):
    rl._sentry_sink(_msg(level="WARNING", extra={rl.SENTRY_FINGERPRINT: bound}))
    assert fake_sentry.last_scope.fingerprint == expected


def test_sink_bound_fingerprint_applies_to_exceptions(fake_sentry):
    err = ValueError("nope")
    rl._sentry_sink(
        _msg(
            level="ERROR",
            exc=_Exc(ValueError, err, None),
            extra={rl.SENTRY_FINGERPRINT: ["per-batch:7"]},
        )
    )
    assert fake_sentry.captured == [("exc", (ValueError, err, None))]
    assert fake_sentry.last_scope.fingerprint == ["per-batch:7"]


def test_sink_maps_critical_to_fatal(fake_sentry):
    rl._sentry_sink(_msg(level="CRITICAL", exc=None))
    assert fake_sentry.last_scope.level == "fatal"


@pytest.mark.parametrize("name", ["sentry_sdk.errors", "urllib3.connectionpool"])
def test_sink_loop_guard_skips_sdk_records(fake_sentry, name):
    rl._sentry_sink(
        _msg(name=name, level="ERROR", exc=_Exc(ValueError, ValueError(), None))
    )
    assert fake_sentry.captured == []


@pytest.mark.parametrize("level", ["WARNING", "ERROR"])
def test_sink_skips_a_record_bound_to_stay_out(fake_sentry, level):
    """A record bound with SENTRY_SKIP reaches the logs but never monitoring."""
    rl._sentry_sink(_msg(level=level, extra={rl.SENTRY_SKIP: True}))
    rl._sentry_sink(
        _msg(
            level=level,
            exc=_Exc(ValueError, ValueError(), None),
            extra={rl.SENTRY_SKIP: True},
        )
    )
    assert fake_sentry.captured == []


def test_sink_reports_a_record_bound_false(fake_sentry):
    rl._sentry_sink(_msg(level="WARNING", extra={rl.SENTRY_SKIP: False}))
    assert [c[0] for c in fake_sentry.captured] == ["msg"]


def test_sink_never_raises(fake_sentry):
    def _boom(*a, **k):
        raise RuntimeError("transport down")

    fake_sentry.capture_message = _boom
    fake_sentry.capture_exception = _boom
    # Must swallow the transport error rather than propagate out of the sink.
    rl._sentry_sink(_msg(level="ERROR", message="x", exc=None))


# --- configure() gating -----------------------------------------------------
# The sink handler is appended for server modules only. The CLI is excluded:
# its WARNING+ records are user-facing terminal output, and a DSN exported in
# the shell env must not turn them into GlitchTip events. So is a script read
# from stdin or a prompt, which inherits the server's DSN in its container.


class _FakeModuleConfig:
    def __init__(self, log_path):
        self.log_path = log_path
        self.log_level = "info"


class _FakeModule:
    def __init__(self, name, log_path):
        self.name = name
        self.config = _FakeModuleConfig(log_path)


class _FakeEnv:
    def __init__(self, base):
        self._base = base

    def path(self):
        return self._base


class _FakeRuntimeConfig:
    color = "blue"


class _FakeRuntime:
    """Just enough Runtime for RuntimeLogging.configure() and its formatter."""

    def __init__(self, name, base):
        self._base = base
        self.module = _FakeModule(name, base)
        self.mode = "dev"
        self.version = "0.0.0"
        self.config = _FakeRuntimeConfig()
        self.env = _FakeEnv(base)

    def path(self, *args):
        return self._base


@pytest.fixture
def sink_events(monkeypatch):
    """Route the sentry sink to a recorder and force _init_sentry to succeed."""
    events = []
    monkeypatch.setattr(rl, "_init_sentry", lambda **kwargs: True)
    monkeypatch.setattr(rl, "_sentry_sink", lambda message: events.append(message))
    root = std_logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    yield events
    rl.logger.remove()
    # configure() replaces the stdlib root handlers (InterceptHandler);
    # restore them so later tests see an unmodified logging setup
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)


def test_configure_skips_sentry_for_cli(tmp_path, monkeypatch, sink_events):
    init_calls = []
    monkeypatch.setattr(
        rl, "_init_sentry", lambda **kwargs: init_calls.append(kwargs) or True
    )

    logger = rl.RuntimeLogging(_FakeRuntime("cli", str(tmp_path))).configure()
    logger.warning("routine CLI warning")

    assert init_calls == []  # the SDK is never even initialized for the CLI
    assert sink_events == []


def test_configure_adds_sentry_sink_for_server_modules(tmp_path, sink_events):
    logger = rl.RuntimeLogging(_FakeRuntime("backend", str(tmp_path))).configure()
    logger.warning("server warning")
    logger.info("below threshold")

    assert [m.record["message"] for m in sink_events] == ["server warning"]


@pytest.mark.parametrize("argv0", ["-", ""], ids=["stdin", "prompt"])
def test_configure_skips_sentry_for_ad_hoc_scripts(
    tmp_path, monkeypatch, sink_events, argv0
):
    """A script piped to `python -` in a server's container reports nothing."""
    init_calls = []
    monkeypatch.setattr(
        rl, "_init_sentry", lambda **kwargs: init_calls.append(kwargs) or True
    )
    monkeypatch.setattr(sys, "argv", [argv0])

    logger = rl.RuntimeLogging(_FakeRuntime("backend", str(tmp_path))).configure()
    logger.warning("a warning from an operator's script")

    assert init_calls == []  # no SDK, so no excepthook either
    assert sink_events == []


@pytest.mark.parametrize(
    "argv",
    [["/opt/mascope/bin/api-server"], ["-c", "--multiprocessing-fork"], []],
    ids=["program", "spawned-child", "empty-argv"],
)
def test_configure_reports_for_programs(tmp_path, monkeypatch, sink_events, argv):
    """A program, a multiprocessing child (`-c`) and an emptied argv report."""
    monkeypatch.setattr(sys, "argv", argv)

    logger = rl.RuntimeLogging(_FakeRuntime("backend", str(tmp_path))).configure()
    logger.warning("server warning")

    assert [m.record["message"] for m in sink_events] == ["server warning"]


def test_configure_bridges_stdlib_logging(tmp_path, sink_events):
    """WARNING+ records from logging.getLogger must reach the sink too."""
    rl.RuntimeLogging(_FakeRuntime("backend", str(tmp_path))).configure()

    stdlib_logger = std_logging.getLogger("some.thirdparty")
    stdlib_logger.warning("stdlib warning")
    stdlib_logger.info("stdlib info below threshold")

    assert [m.record["message"] for m in sink_events] == ["stdlib warning"]


# --- end-to-end through a real loguru logger -------------------------------


def test_sink_via_real_loguru(fake_sentry):
    from loguru import logger

    sink_id = logger.add(rl._sentry_sink, level="WARNING", enqueue=False, catch=False)
    try:
        try:
            raise ValueError("boom")
        except ValueError:
            logger.exception("work failed")  # -> capture_exception (has traceback)
        logger.warning("plain warning")  # -> capture_message
        logger.info("ignored below threshold")  # -> nothing (INFO < WARNING)
        logger.bind(**{rl.SENTRY_SKIP: True}).warning("kept out")  # -> nothing
    finally:
        logger.remove(sink_id)

    kinds = [c[0] for c in fake_sentry.captured]
    assert kinds == ["exc", "msg"]


def test_sink_via_real_loguru_reads_call_site_and_binding(fake_sentry):
    """The record keys the sink reads exist on real loguru records."""
    import inspect

    from loguru import logger

    scopes = []
    new_scope = fake_sentry.new_scope

    def _recording_new_scope():
        scopes.append(new_scope())
        return scopes[-1]

    fake_sentry.new_scope = _recording_new_scope
    sink_id = logger.add(rl._sentry_sink, level="WARNING", enqueue=False, catch=False)
    try:
        line = inspect.currentframe().f_lineno + 1
        logger.warning("unbound")
        logger.bind(**{rl.SENTRY_FINGERPRINT: ["entity:1"]}).warning("bound")
    finally:
        logger.remove(sink_id)

    function = "test_sink_via_real_loguru_reads_call_site_and_binding"
    assert scopes[0].fingerprint == [f"{__name__}:{function}:{line}"]
    assert scopes[1].fingerprint == ["entity:1"]


# --- the real SDK, on the runtime's options ---------------------------------


@pytest.fixture
def real_client(monkeypatch):
    """
    A real SDK client on ``_sentry_options``, and what it would send.

    Yields the transport: ``events`` holds the events, ``item_types`` the type
    of every envelope item, events and anything else alike.
    """
    sentry_sdk = pytest.importorskip("sentry_sdk")
    from sentry_sdk.transport import Transport

    class _RecordingTransport(Transport):
        def __init__(self, options=None):
            super().__init__(options)
            self.events: list[dict] = []
            self.item_types: list[str] = []

        def capture_envelope(self, envelope):
            for item in envelope.items:
                self.item_types.append(item.type)
                if (event := item.get_event()) is not None:
                    self.events.append(event)

    monkeypatch.delenv("MASCOPE_SENTRY_TRACES_RATE", raising=False)
    previous = sentry_sdk.get_client()
    transport = _RecordingTransport()
    sentry_sdk.init(
        dsn="http://key@localhost:9/1",
        transport=transport,
        **rl._sentry_options("prod", "v0.0.0"),
    )
    try:
        yield transport
    finally:
        sentry_sdk.flush()
        sentry_sdk.get_global_scope().set_client(previous)


def test_the_sdk_takes_the_options(real_client):
    """sentry-sdk refuses an option it does not know; it took every one."""
    import sentry_sdk

    client = sentry_sdk.get_client()

    assert client.is_active()
    # Nothing GlitchTip 6 drops: no spans, sessions or profiles.
    assert client.options["traces_sample_rate"] is None
    assert client.options["auto_session_tracking"] is False
    assert client.options["profile_session_sample_rate"] is None
    # stdlib logging files events; loguru reaches monitoring by the sink alone.
    assert "logging" in client.integrations
    assert "loguru" not in client.integrations
    assert "unraisablehook" not in client.integrations


def test_a_stdlib_record_sends_no_sentry_log(real_client):
    """An INFO+ stdlib record is no Sentry log; an ERROR one is still an event."""
    import sentry_sdk

    library = std_logging.getLogger("some.library")
    library.warning("a library warning")
    library.error("a library error")
    sentry_sdk.flush()

    assert "log" not in real_client.item_types
    assert [(e["level"], e["logentry"]["message"]) for e in real_client.events] == [
        ("error", "a library error")
    ]
    # No stack of the logging call attached to a message event.
    assert "threads" not in real_client.events[0]


def test_a_failing_request_sends_no_cookie_credential_or_client_address(
    real_client, monkeypatch
):
    """No cookie, credential, body or client address of a request is sent."""
    import json

    import sentry_sdk

    pytest.importorskip("fastapi")
    # The route below stands in for one of Mascope's own.
    monkeypatch.setattr(rl, "_SENTRY_OWN_MODULES", ("mascope", __name__))
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    app = FastAPI()
    # Joined at run time: the event carries the source lines around the
    # raise, and a literal there is code, not a value the frame held. Read
    # through the request, not a closure: a free variable is a frame variable
    # too, and only a variable's own name is filtered, not keys inside it.
    frame_values = {
        "password": "-".join(("frame", "password", "value")),
        "client_host": ".".join(("192", "0", "2", "44")),
        "client_addr": ".".join(("192", "0", "2", "45")),
    }
    app.state.frame_values = frame_values

    @app.post("/batches/{batch_id}")
    async def fail(batch_id: int, request: Request):
        password = request.app.state.frame_values["password"]
        client_host = request.app.state.frame_values["client_host"]
        # The rate limiter's name for the client's address.
        client_addr = request.app.state.frame_values["client_addr"]
        # The ASGI scope, as a Mascope frame holds it: its headers whole.
        scope = request.scope
        peak_count = 1234
        if password and client_host and client_addr and scope and peak_count:
            raise RuntimeError(f"batch {batch_id} failed")

    with TestClient(app, raise_server_exceptions=False) as client:
        client.post(
            "/batches/7?token=query-token-value&page=2",
            json={"note": "body-value"},
            headers={
                "Authorization": "Bearer header-token-value",
                "Cookie": "session=cookie-value",
                "X-Forwarded-For": "198.51.100.9",
                "X-Real-IP": "198.51.100.9",
                "Via": "1.1 via-proxy-value",
                "User-Agent": "mascope-test",
            },
        )
    sentry_sdk.flush()

    event = next(e for e in real_client.events if "exception" in e)
    request = event["request"]
    filtered = ("authorization", "cookie", "x-forwarded-for", "x-real-ip", "via")
    assert {name: request["headers"][name] for name in filtered} == dict.fromkeys(
        filtered, "[Filtered]"
    )
    assert request["headers"]["user-agent"] == "mascope-test"
    assert "page=2" in request["query_string"]
    # No cookies, no body, no client address, no user.
    assert not {"cookies", "data", "env"} & request.keys()
    assert "user" not in event
    frames = event["exception"]["values"][-1]["stacktrace"]["frames"]
    # The route's own variables, as their repr, filtered by name.
    assert frames[-1]["function"] == "fail"
    assert frames[-1]["vars"] == {
        "batch_id": "7",
        "request": "'[Filtered]'",
        "password": "'[Filtered]'",
        "client_host": "'[Filtered]'",
        "client_addr": "'[Filtered]'",
        "scope": "'[Filtered]'",
        "peak_count": "1234",
    }
    # Starlette's and FastAPI's frames held the request whole: no variables.
    library = [f for f in frames if not f["module"].startswith(("mascope", __name__))]
    assert library and not [f["module"] for f in library if "vars" in f]
    # The source lines around each frame are code, this test's literals among
    # them, not request data: leave them out of the search.
    for e in real_client.events:
        for values in (e.get("exception") or {}).get("values", []):
            for f in (values.get("stacktrace") or {}).get("frames", []):
                for context in ("pre_context", "context_line", "post_context"):
                    f.pop(context, None)
    sent = json.dumps(real_client.events)
    for value in (
        *frame_values.values(),
        "198.51.100.9",
        "via-proxy-value",
        "query-token-value",
        "header-token-value",
        "cookie-value",
        "body-value",
    ):
        assert value not in sent


def test_a_rate_limit_key_sends_no_client_address(real_client):
    """The backend's rate limits key Redis on the client's address."""
    import sentry_sdk

    for address in ("203.0.113.7", "2001:db8::/64"):
        sentry_sdk.add_breadcrumb(
            category="redis",
            message=f"INCRBY 'mascope:ratelimit:auth-login:{address}' [Filtered]",
            data={"redis.key": f"mascope:ratelimit:auth-login:{address}"},
        )
    sentry_sdk.add_breadcrumb(
        category="redis",
        message="GET 'mascope:socket:abc'",
        data={"redis.key": "mascope:socket:abc"},
    )
    sentry_sdk.capture_message("after a rate-limit check")
    sentry_sdk.flush()

    crumbs = real_client.events[-1]["breadcrumbs"]["values"][-3:]
    assert [c["message"] for c in crumbs] == [
        "INCRBY 'mascope:ratelimit:auth-login:[Filtered]' [Filtered]",
        "INCRBY 'mascope:ratelimit:auth-login:[Filtered]' [Filtered]",
        "GET 'mascope:socket:abc'",
    ]
    assert [c["data"]["redis.key"] for c in crumbs] == [
        "mascope:ratelimit:auth-login:[Filtered]",
        "mascope:ratelimit:auth-login:[Filtered]",
        "mascope:socket:abc",
    ]


# --- what Mascope's own frames hold -----------------------------------------


def _sent(events: list[dict]) -> str:
    """
    The events as JSON, less the source lines around each frame.

    Those lines are code, this module's literals among them, not values a
    frame held, so a search of the events for a value leaves them out.
    """
    for event in events:
        for part in ("exception", "threads"):
            for value in (event.get(part) or {}).get("values", []):
                for frame in (value.get("stacktrace") or {}).get("frames", []):
                    for context in ("pre_context", "context_line", "post_context"):
                        frame.pop(context, None)
    return json.dumps(events)


@dataclasses.dataclass
class _SignInForm:
    """A model whose repr names its fields, as a pydantic model's does."""

    email: str
    password: str


#: What ``_handle`` reads, set by the test. A module global, not a frame
#: variable of any frame the event carries.
_HELD: dict[str, str] = {}


def _handle(peak_count: int) -> None:
    """Hold secrets and addresses under plain names, then fail."""
    payload = {
        "secret": _HELD["siteverify_secret"],
        "remoteip": _HELD["remoteip"],
        "note": "kept-note",
        # Counted by client address, as the rate limits count.
        "hits": {_HELD["keyed_address"]: 3},
        # Filtered for their keys alone: a client's host and a request's
        # headers, under the frame terms.
        "peer": {"client_host": _HELD["peer_host"], "headers": {"x": "y"}},
    }
    records = [{"access_token": _HELD["access_token"], "peak_count": peak_count}]
    record_json = json.dumps(
        {
            "requested_from": _HELD["requested_from"],
            "refresh_token": _HELD["refresh_token"],
            "status": "pending",
        }
    )
    form = _SignInForm(email="someone@example.test", password=_HELD["password"])
    dsn = f"postgresql://mascope:{_HELD['database_password']}@db:5432/mascope"
    message = f"pairing asked for from {_HELD['message_address']}"
    counter = f"mascope:ratelimit:pairing-start:{_HELD['counter_address']}"
    # Deeper than the SDK walks: it sends the innermost dicts as their repr.
    deep = {"a": {"b": {"c": {"d": {"e": {"password": _HELD["deep_password"]}}}}}}
    file_name = "run_7.raw"
    if payload and records and record_json and form and dsn and message and counter:
        raise RuntimeError(f"handling {file_name} failed at depth {len(deep)}")


@pytest.fixture
def held_values(monkeypatch):
    """Fill ``_HELD`` with values joined at run time, as above."""
    values = {
        "siteverify_secret": "-".join(("siteverify", "secret", "value")),
        "access_token": "-".join(("access", "token", "value")),
        "refresh_token": "-".join(("refresh", "token", "value")),
        "password": "-".join(("form", "password", "value")),
        "database_password": "-".join(("database", "password", "value")),
        "deep_password": "-".join(("deep", "password", "value")),
        "remoteip": ".".join(("192", "0", "2", "61")),
        "requested_from": ":".join(("2001", "db8", "", "62")),
        "message_address": ".".join(("192", "0", "2", "63")),
        "counter_address": ":".join(("2001", "db8", "", "64")),
        "keyed_address": ".".join(("192", "0", "2", "65")),
        "peer_host": "-".join(("lab", "pc")),
    }
    for name, value in values.items():
        monkeypatch.setitem(_HELD, name, value)
    return values


def test_a_mascope_frame_sends_nothing_secret_it_holds(
    real_client, monkeypatch, held_values
):
    """
    The SDK filters a frame variable by its own name and sends what it holds
    as it is. What a Mascope frame holds under a plain name - a dict, a list
    of them, a JSON string, a model, a URL, a message, a Redis key - is
    filtered inside: by the keys it names, the URL's password, and every IP
    address.
    """
    import sentry_sdk

    # This module's frames stand in for Mascope's own.
    monkeypatch.setattr(rl, "_SENTRY_OWN_MODULES", ("mascope", __name__))
    try:
        _handle(1234)
    except RuntimeError:
        sentry_sdk.capture_exception()
    sentry_sdk.flush()

    (event,) = real_client.events
    frames = event["exception"]["values"][-1]["stacktrace"]["frames"]
    (frame,) = [f for f in frames if f["function"] == "_handle"]
    held = frame["vars"]
    assert held["payload"] == {
        "secret": "'[Filtered]'",
        "remoteip": "'[Filtered]'",
        "note": "'kept-note'",
        "hits": {"[Filtered]": "3"},
        "peer": {"client_host": "'[Filtered]'", "headers": "'[Filtered]'"},
    }
    assert held["records"] == [{"access_token": "'[Filtered]'", "peak_count": "1234"}]
    assert held["record_json"] == (
        """'{"requested_from": "[Filtered]", "refresh_token": "[Filtered]", """
        """"status": "pending"}'"""
    )
    assert held["form"] == (
        "_SignInForm(email='someone@example.test', password='[Filtered]')"
    )
    assert held["dsn"] == "'postgresql://mascope:[Filtered]@db:5432/mascope'"
    assert held["message"] == "'pairing asked for from [Filtered]'"
    assert held["counter"] == "'mascope:ratelimit:pairing-start:[Filtered]'"
    assert held["deep"]["a"]["b"]["c"]["d"] == "{'e': {'password': '[Filtered]'}}"
    # What says what failed is kept.
    assert held["peak_count"] == "1234"
    assert held["file_name"] == "'run_7.raw'"
    sent = _sent(real_client.events)
    for value in held_values.values():
        assert value not in sent


def test_the_auth_package_sends_no_frame_variables(real_client):
    """
    The auth package's frames hold credentials under names no list keeps up
    with, Turnstile's form among them: they are sent without variables. A
    package that only starts with the same letters keeps them.
    """
    import sentry_sdk

    source = (
        "def verify(form):\n"
        "    payload = dict(form)\n"
        "    raise RuntimeError('siteverify failed')\n"
    )
    token = "-".join(("widget", "token", "value"))
    for module in (
        "mascope_backend.api.new.auth.turnstile",
        "mascope_backend.api.new.authoring",
    ):
        namespace = {"__name__": module}
        exec(compile(source, f"<{module}>", "exec"), namespace)
        try:
            namespace["verify"]({"response": token})
        except RuntimeError:
            sentry_sdk.capture_exception()
    sentry_sdk.flush()

    auth, other = (
        next(
            f
            for f in event["exception"]["values"][-1]["stacktrace"]["frames"]
            if f["function"] == "verify"
        )
        for event in real_client.events
    )
    assert auth["module"] == "mascope_backend.api.new.auth.turnstile"
    assert "vars" not in auth
    # A key named as no credential: kept, where the package keeps variables.
    assert other["vars"]["payload"] == {"response": repr(token)}


def test_the_config_loader_sends_no_frame_variables(real_client):
    """
    The config loader walks the settings as ``key`` and ``value``, so on an
    agent's access token the token is the bare string ``value``, which no
    filter by name can tell: its frames are sent without variables.
    """
    import sentry_sdk

    def realpath(path):
        raise RuntimeError("no such path")

    loader = object.__new__(RuntimeConfigLoader)
    loader._runtime = types.SimpleNamespace(
        env=types.SimpleNamespace(realpath=realpath)
    )
    # Written as a relative path, the one kind of string the loop hands on to
    # code that can raise while ``value`` holds it.
    token = "./" + "-".join(("agent", "token", "value"))
    try:
        loader._resolve_paths({"file_agent": {"access_token": token}})
    except RuntimeError:
        sentry_sdk.capture_exception()
    sentry_sdk.flush()

    (event,) = real_client.events
    frames = [
        f
        for f in event["exception"]["values"][-1]["stacktrace"]["frames"]
        if f["function"] == "_resolve_paths"
    ]
    # The root of the config and the agent's section under it.
    assert [f["module"] for f in frames] == ["mascope_runtime.config"] * 2
    assert all("vars" not in f for f in frames)
    assert token not in _sent(real_client.events)


def test_the_secret_terms_are_the_sdks():
    """The keys inside a variable are filtered by the SDK's own terms too."""
    data_collection = pytest.importorskip("sentry_sdk.data_collection")

    assert rl._SENTRY_SECRET_TERMS == data_collection._SENSITIVE_DENYLIST


@pytest.mark.parametrize(
    ("text", "filtered"),
    [
        pytest.param(
            "{'secret': 's', 'response': 'r', 'n': 3}",
            "{'secret': '[Filtered]', 'response': 'r', 'n': 3}",
            id="dict-repr",
        ),
        pytest.param(
            """'{"access_token": "t", "status": "approved"}'""",
            """'{"access_token": "[Filtered]", "status": "approved"}'""",
            id="json",
        ),
        pytest.param(
            "Form(email='e', password='p', remember=True)",
            "Form(email='e', password='[Filtered]', remember=True)",
            id="model-repr",
        ),
        pytest.param(
            "{'credentials': {'user': 'u', 'password': 'p'}, 'n': 3}",
            "{'credentials': [Filtered], 'n': 3}",
            id="nested-dict",
        ),
        pytest.param(
            "{'api_keys': ['a', 'b'], 'n': 3}",
            "{'api_keys': [Filtered], 'n': 3}",
            id="list",
        ),
        pytest.param(
            "{'session': {'meta': {'x': 1}, 'value': 'v'}, 'n': 3}",
            "{'session': [Filtered], 'n': 3}",
            id="dict-nested-twice",
        ),
        pytest.param(
            "{'session': {'a': [1, (2, {'b': 'v'})]}, 'n': 3}",
            "{'session': [Filtered], 'n': 3}",
            id="brackets-nested-deep",
        ),
        pytest.param(
            "{'auth': ('user', 'v'), 'n': 3}",
            "{'auth': [Filtered], 'n': 3}",
            id="tuple",
        ),
        pytest.param(
            "{'auth': ('x)', 'v'), 'n': 3}",
            "{'auth': [Filtered], 'n': 3}",
            id="bracket-in-a-string",
        ),
        pytest.param(
            "{'key': b'v', 'n': 3}",
            "{'key': b'[Filtered]', 'n': 3}",
            id="bytes",
        ),
        pytest.param(
            "{'credentials': Credentials(user=User(name='a'), pin='9'), 'n': 3}",
            "{'credentials': [Filtered], 'n': 3}",
            id="call-nested",
        ),
        pytest.param(
            "{'session': {'a': 'unclosed, 'v'",
            "{'session': [Filtered]",
            id="unclosed",
        ),
        pytest.param(
            # Past its last bracket too: an unclosed one runs to the end.
            "{'session': [1, 2, v",
            "{'session': [Filtered]",
            id="unclosed-bracket",
        ),
        pytest.param(
            # A string that holds both quotes: its repr escapes every ' in it.
            repr(str({"secret": "s", "note": "it's"})),
            repr(str({"secret": "[Filtered]", "note": "it's"})),
            id="escaped-quotes",
        ),
        pytest.param(
            # The value's own quote, escaped once more, does not close it.
            repr(str({"secret": 'it\'s "s"', "note": "it's"})),
            repr(str({"secret": "[Filtered]", "note": "it's"})),
            id="escaped-quote-inside-the-value",
        ),
        pytest.param(
            repr(json.dumps({"data": json.dumps({"secret": "s", "n": 1})})),
            repr(json.dumps({"data": json.dumps({"secret": "[Filtered]", "n": 1})})),
            id="json-in-json",
        ),
        pytest.param(
            "'https://x.test/cb?token=abc&page=2'",
            "'https://x.test/cb?token=[Filtered]&page=2'",
            id="query",
        ),
        pytest.param(
            "'postgresql://mascope:pw@db:5432/mascope'",
            "'postgresql://mascope:[Filtered]@db:5432/mascope'",
            id="url-password",
        ),
        pytest.param(
            "'postgresql+asyncpg://mascope:p@ss:w@db:5432/mascope?ssl=off'",
            "'postgresql+asyncpg://mascope:[Filtered]@db:5432/mascope?ssl=off'",
            id="url-password-with-at",
        ),
        pytest.param(
            "'https://x.test:443/a@b and mailto:a@b.test'",
            "'https://x.test:443/a@b and mailto:a@b.test'",
            id="url-without-password",
        ),
        pytest.param(
            "'Authorization: Bearer abc.def'",
            "'Authorization: [Filtered]'",
            id="header",
        ),
        pytest.param(
            "'mascope:ratelimit:login:203.0.113.7'",
            "'mascope:ratelimit:login:[Filtered]'",
            id="ipv4-key",
        ),
        pytest.param(
            "'mascope:ratelimit:login:2001:db8::/64'",
            "'mascope:ratelimit:login:[Filtered]/64'",
            id="ipv6-key",
        ),
        pytest.param(
            "'[::1]:8080, ::ffff:192.0.2.1, fe80::1%eth0, 10.0.0.1:6379'",
            "'[[Filtered]]:8080, [Filtered], [Filtered]%eth0, [Filtered]:6379'",
            id="addresses",
        ),
        pytest.param(
            "'2001:db8:0:0:0:0:2:1: refused'",
            "'[Filtered]: refused'",
            id="ipv6-then-colon",
        ),
        pytest.param(
            "'v1.16.1 at 12:30:45 on 2026-12-09T15:21:03, aa:bb:cc:dd:ee:ff, 300.1.1.1'",
            "'v1.16.1 at 12:30:45 on 2026-12-09T15:21:03, aa:bb:cc:dd:ee:ff, 300.1.1.1'",
            id="no-address",
        ),
        pytest.param(
            "'mascope:pairing:start status_code=500 peak_count=3'",
            "'mascope:pairing:start status_code=500 peak_count=3'",
            id="plain-keys",
        ),
    ],
)
def test_text_in_a_variable_is_filtered(text, filtered):
    assert rl._filter_text(text) == filtered


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(repr("a." * 150_000), id="dotted"),
        pytest.param(repr("-".join(["word"] * 60_000)), id="hyphenated"),
        pytest.param("{'secret': " + "[" * 300_000, id="unclosed-brackets"),
        pytest.param("{'key': (" + "'" * 300_000, id="empty-strings"),
        pytest.param(
            "{" + ", ".join(f"'token{i}': ('a', 'b')" for i in range(12_000)) + "}",
            id="many-keys",
        ),
        pytest.param(repr("a://a:" * 50_000), id="url-starts"),
    ],
)
def test_a_long_text_is_filtered_in_linear_time(text):
    """
    The SDK sends a variable however long, and ``before_send`` runs on the
    thread that captures, the backend's event loop among them. 300 KB takes
    about 0.1 s; a filter that rescans the text from each of its dots or
    brackets would take tens of seconds.
    """
    start = time.perf_counter()
    rl._filter_text(text)
    assert time.perf_counter() - start < 3


def test_a_filter_that_fails_drops_every_frames_variables(monkeypatch):
    """Rather than send a frame's variables unchecked, send none."""

    def broken(value):
        raise ValueError("broken")

    monkeypatch.setattr(rl, "_filter_variable", broken)
    frames = [
        {"module": "mascope_backend.api.lib.rate_limit", "vars": {"n": "1"}},
        {"module": "mascope_backend.db", "vars": {"m": "2"}},
    ]
    event = {"exception": {"values": [{"stacktrace": {"frames": frames}}]}}

    assert rl._filter_frame_variables(event, {}) is event
    assert frames == [
        {"module": "mascope_backend.api.lib.rate_limit"},
        {"module": "mascope_backend.db"},
    ]
