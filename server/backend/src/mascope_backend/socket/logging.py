import inspect
import logging
import re

from mascope_backend.runtime import runtime


logger = runtime.logger.bind(method="EVENT")


class SocketLoggingHandler(logging.Handler):
    # based on https://loguru.readthedocs.io/en/stable/overview.html#entirely-compatible-with-standard-logging
    def emit(self, record: logging.LogRecord) -> None:
        # Get corresponding Loguru level if it exists.
        level: str | int
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        # Find caller from where originated the logged message.
        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1

        # python-socketio's plain WARNING/ERROR lines are transport noise (bad
        # packets, emits to closed sessions), not operator signal: clamp them
        # to INFO. Records carrying exc_info (e.g. an uncaught event-handler
        # exception) keep their native level.
        if record.exc_info is None and record.levelno > logging.INFO:
            level = "INFO"

        logger.opt(depth=depth, exception=record.exc_info).log(
            level, record.getMessage()
        )


#: The stdlib logger python-socketio writes to, its Redis manager included.
SOCKET_LOGGER_NAME = "sio_logger"

#: How python-socketio's Redis manager starts the lines it logs at ERROR before
#: trying again: a publish it will resend, and the listener reconnecting
#: ("... retrying in N secs", one line per backoff delay).
REDIS_RETRY_PREFIXES = (
    "Cannot publish to redis... retrying",
    "Cannot receive from redis... retrying",
)


class RedisRetryLevelFilter(logging.Filter):
    """
    Log python-socketio's Redis retry lines at INFO instead of ERROR.

    The runtime turns on sentry-sdk's stdlib logging integration
    (``mascope_runtime.logging._sentry_options``), which files every stdlib
    ERROR record as an event once the logger's handlers have run, so the clamp
    in :class:`SocketLoggingHandler` never applied to it. Each Redis restart
    then filed one monitoring issue per retry delay. A logger filter runs
    before both, so the record they see is already INFO: a breadcrumb, not an
    event.

    Only the retry lines change. python-socketio's other ERROR lines, such as
    "pubsub listen() exited unexpectedly" or "Cannot publish to redis...
    giving up", mean this worker lost its cross-worker events, and are still
    reported.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno > logging.INFO and record.getMessage().startswith(
            REDIS_RETRY_PREFIXES
        ):
            record.levelno = logging.INFO
            record.levelname = logging.getLevelName(logging.INFO)
        return True


#: The stdlib logger python-engineio writes to when it is given
#: ``logger=False``, as :func:`mascope_backend.socket.server.create_socket_server`
#: does.
ENGINEIO_LOGGER_NAME = "engineio.server"

#: The lines python-engineio logs under its ``bad-sid`` key: a request that
#: names a session this worker does not hold. The id follows the text, and
#: engineio's remark on further occurrences follows the id.
_BAD_SESSION = re.compile(
    r"^(?P<what>Invalid session|'Session not found'|'Session is disconnected') "
    r"(?P<sid>\S+)(?P<rest>.*)$",
    re.DOTALL,
)


class EngineioBadSessionFilter(logging.Filter):
    """
    Log python-engineio's "Invalid session <id>" lines at WARNING, without the id.

    engineio logs the line at ERROR the first time a worker meets a request
    for a session it does not hold. The runtime turns on sentry-sdk's stdlib
    logging integration, which files that record as an event of its own,
    grouped by its text. The id is in the text, so every worker that
    met one filed a monitoring issue of its own.

    The bridge from stdlib logging into loguru cannot carry the line to the
    monitoring sink instead: under the SDK's integration the bridge names the
    record after the SDK's frame, and the sink skips the SDK's own records.
    So the filter stops the stdlib record and logs the line on the runtime
    logger itself: at WARNING, in the log files, and one monitoring issue for
    every worker and every id, grouped by this call site.

    A POST with no session at all reads "Invalid session None" and keeps its
    ``None``, since that is no id. engineio's other ERROR lines keep their
    level and their text.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING:
            return True
        match = _BAD_SESSION.match(record.getMessage())
        if match is None:
            return True
        sid = match["sid"] if match["sid"] == "None" else "<sid>"
        runtime.logger.warning(f"{match['what']} {sid}{match['rest']}")
        return False


_engineio_bad_session_filter = EngineioBadSessionFilter()


def quiet_engineio_bad_sessions() -> None:
    """Attach :class:`EngineioBadSessionFilter` to engineio's logger, once."""
    logging.getLogger(ENGINEIO_LOGGER_NAME).addFilter(_engineio_bad_session_filter)


def get_socket_logger():
    wrapped_logger = logging.Logger(SOCKET_LOGGER_NAME, level=0)
    wrapped_logger.addFilter(RedisRetryLevelFilter())
    wrapped_logger.addHandler(SocketLoggingHandler())
    return wrapped_logger
