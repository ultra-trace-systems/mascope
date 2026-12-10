"""Socket.IO server initialization and configuration."""

import json as _json

import socketio

from mascope_backend.json_safe import numpy_scalars_to_python
from mascope_backend.origins import (
    is_allowed_dev_origin,
    is_trusted_write_origin,
    own_request_origins,
)
from mascope_backend.redis_scope import redis_scope, socketio_channel
from mascope_backend.runtime import runtime
from mascope_backend.socket.logging import (
    get_socket_logger,
    quiet_engineio_bad_sessions,
)
from mascope_runtime.logging import SENTRY_FINGERPRINT


def _event_name(data) -> str:
    """
    The event a packet's data is for, as far as the data says.

    python-socketio encodes an EVENT packet's data as ``[event, *args]``, so
    its first item names the event. An ACK packet's data is the handler's
    return values, with no name, and a CONNECT packet's is a dict; an ack
    whose first value is text reads as that text.

    :param data: The data the codec is given to encode.
    :return: The event's name, or ``<no event name>``.
    """
    if isinstance(data, list) and data and isinstance(data[0], str):
        return data[0]
    return "<no event name>"


class _NanSafeJson:
    """JSON codec that renders non-finite floats (NaN, Infinity) as ``null``.

    Python's default JSON encoder emits the bare literals ``NaN`` / ``Infinity``,
    which are invalid JSON. The browser's socket.io parser rejects such a packet
    with a "parse error" and disconnects, so any emitted payload carrying a
    non-finite float - e.g. an unmatched isotope's ``match_mz_error`` in a
    composition-search notification - would silently break the client socket.
    Sanitising on ``dumps`` keeps every server->client packet valid JSON;
    ``loads`` (client->server) stays standard.

    A numpy number or boolean other than ``float64`` (a ``float32``, an
    ``int64``, a ``bool_``) would make ``json.dumps`` raise out of the emit,
    and the packet would never leave. It is sent as its Python value, a
    ``float32`` NaN as ``null``, and one WARNING per packet names the event,
    fingerprinted per event so each emitter that missed one is one issue in
    error monitoring. A numpy date, duration, bytes or void value is not
    converted: ``json.dumps`` refuses it as any other value JSON cannot
    carry, and the packet is not sent.
    """

    @staticmethod
    def dumps(obj, **kwargs):
        safe, converted = numpy_scalars_to_python(obj)
        if converted:
            event = _event_name(obj)
            runtime.logger.bind(
                **{SENTRY_FINGERPRINT: [f"socket-numpy-scalar:{event}"]}
            ).warning(
                f"Socket event {event} carried numpy scalars, which JSON cannot "
                "carry; they were sent as Python values. Convert them where the "
                "payload is built"
            )
        return _json.dumps(safe, **kwargs)

    @staticmethod
    def loads(*args, **kwargs):
        return _json.loads(*args, **kwargs)


def _own_origin(origin, environ=None, *_) -> bool:
    """
    Same-origin predicate for the production handshake.

    Rebuilds the deployment's own origin from the request's translated environ
    (Engine.IO passes it alongside the origin) with the same policy helpers
    the REST write guard uses, so the two surfaces cannot drift apart.
    Engine.IO refuses a handshake only when a present ``Origin`` is
    disallowed, so a client sending none - the file converter, the instrument
    agents - still connects; ``origin=None`` reaches this predicate only from
    the CORS-header assembly, where ``False`` just withholds the allow-origin
    header.

    :param origin: The handshake's ``Origin`` header, or ``None``.
    :param environ: The WSGI-shaped request environ Engine.IO passes.
    :return: True if the origin is this deployment's own.
    """
    if not origin or environ is None:
        return False
    own = own_request_origins(
        environ.get("wsgi.url_scheme", "http"),
        environ.get("HTTP_HOST"),
        environ.get("HTTP_X_FORWARDED_PROTO"),
        environ.get("HTTP_X_FORWARDED_HOST"),
    )
    return is_trusted_write_origin(origin, own, dev=False)


def _allowed_origins():
    """
    Origin policy for the Socket.IO handshake.

    Engine.IO refuses a handshake whose ``Origin`` is not allowed, which is the
    only server-side cross-site check the realtime channel has: the auth cookie
    is ``SameSite=lax``, so without this the browser's default is the sole thing
    standing between a hostile page and a credentialed connection.

    In production the app is same-origin, so the predicate accepts only the
    deployment's own origin, reconstructed per request from the proxy headers
    by :func:`mascope_backend.origins.own_request_origins` - the module the
    REST write guard reads too, one policy for both surfaces. Deriving it per
    request keeps the check host-agnostic, so a deployment on any hostname
    works with no configuration.

    Development serves the app from Vite on another port, so those origins are
    named explicitly. A predicate rather than a list because the tailnet case is
    a pattern; Engine.IO calls it with the origin and the WSGI environ.

    Note that ``[]`` would be wrong for "deny all": Engine.IO skips validation
    entirely when the setting is an empty list.

    :return: A predicate; which one depends on the runtime mode.
    """
    if runtime.mode == "dev":
        return lambda origin, *_: is_allowed_dev_origin(origin)
    return _own_origin


def create_socket_server() -> socketio.AsyncServer:
    """
    Create Socket.IO server with Redis for multi-worker coordination.

    Redis is required for all deployment modes (dev/prod) as it handles:
    - Cross-worker Socket.IO event routing (pub/sub) - socketio.AsyncRedisManager redis client
    - Session storage and RBAC validation - RedisStorageClient (see socket/storage/client.py)

    :return: Configured Socket.IO server instance
    :rtype: socketio.AsyncServer
    :raises RuntimeError: If Redis is not configured properly
    """
    if not runtime.config.redis or runtime.config.redis.get_redis_url() is None:
        raise RuntimeError(
            "Redis configuration is required for Socket.IO server. "
            "Check that Redis is configured in your mascope.toml file."
        )
    redis_url = runtime.config.redis.get_redis_url()
    # Instances on one dev Redis would otherwise publish and hear events on one
    # channel, and a browser on one would act on another's (see redis_scope).
    channel = socketio_channel(redis_scope)

    try:
        client_manager = socketio.AsyncRedisManager(redis_url, channel=channel)
        runtime.logger.info(
            f"Socket server: Connected to Redis at {redis_url}, channel {channel}"
        )
    except Exception as e:
        raise RuntimeError(f"Failed to connect to Redis at {redis_url}: {e}.") from e

    # engineio logs on the stdlib logger itself, given engineio_logger=False
    # below; a logger object there would let its INFO lines through.
    quiet_engineio_bad_sessions()
    return socketio.AsyncServer(
        async_mode="asgi",  # run in ASGI mode
        cors_allowed_origins=_allowed_origins(),
        json=_NanSafeJson,  # emit valid JSON (NaN/Infinity -> null); see class docstring
        client_manager=client_manager,  # Redis manager for multi-worker
        namespaces=[
            "/",  # default namespace for general communication user socket client -> mascope server
            "/file-converter",  # namespace for file converter service
            "/tof-agent",  # namespace for TOF-instrument agent
        ],
        ping_timeout=300,  # 5 minutes for ping response
        logger=get_socket_logger(),
        engineio_logger=False,
    )


# Main Socket.IO server instance
sio = create_socket_server()
