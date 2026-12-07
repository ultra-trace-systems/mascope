"""
The Redis scope of this backend: what keeps instances on one Redis apart.

Several dev instances run against one shared Redis (``mascope dev run
--instance``), each with its own database and filestore. Without a scope they
would publish and hear Socket.IO events on one channel, and pool their socket
storage: a browser on one instance reloads on another's events when the two
hold copies of the same data, one instance's file converter marks the service
present for all, and room membership and a user's sockets are pooled by id.

The scope is decided as the session cookie's name is (``_resolve_cookie_name``
in ``api/new/auth/config.py``): the env's name in dev, nothing in production,
where a deployment owns its Redis and the names stay as they always were. The
same ``MASCOPE_COOKIE_SCOPED`` override forces it either way, so the cookie
and the Redis names never disagree about whether an instance is scoped.

A separate Redis database per instance was set aside: it would separate keys
but not pub/sub channels, which Redis shares across databases.
"""

from mascope_backend.env_scope import env_scoped, env_token
from mascope_backend.runtime import runtime
from mascope_runtime import RuntimeMode


#: The Socket.IO channel python-socketio's Redis manager uses by default.
DEFAULT_SOCKETIO_CHANNEL = "socketio"

#: The namespace every Mascope socket storage key starts with.
KEY_NAMESPACE = "mascope:"


def resolve_redis_scope(mode: RuntimeMode, env: str | None) -> str:
    """
    The Redis scope for a runtime mode and env.

    :param mode: The runtime mode ("dev" or "prod").
    :param env: The active runtime env, e.g. "default" or "wt-my-feature".
    :return: ``""`` when unscoped (production), else a token unique to ``env``
             that holds no ``:``, so a scoped key cannot read as another's.
    """
    if not env_scoped(mode):
        return ""
    return env_token(env)


def socketio_channel(scope: str) -> str:
    """
    The Socket.IO pub/sub channel for a scope.

    Every worker of one instance resolves the same scope, so they share the
    channel and still reach each other's clients.

    :param scope: A scope from :func:`resolve_redis_scope`.
    :return: ``"socketio"`` unscoped, as before; ``"socketio:<scope>"`` scoped.
    """
    if not scope:
        return DEFAULT_SOCKETIO_CHANNEL
    return f"{DEFAULT_SOCKETIO_CHANNEL}:{scope}"


def scoped_key_prefix(prefix: str, scope: str) -> str:
    """
    A ``mascope:`` key prefix with the scope after the namespace.

    :param prefix: An unscoped prefix, e.g. ``"mascope:session:"``.
    :param scope: A scope from :func:`resolve_redis_scope`.
    :return: The prefix itself unscoped; ``"mascope:<scope>:session:"`` scoped.
    :raises ValueError: If ``prefix`` is not in the ``mascope:`` namespace.
    """
    if not prefix.startswith(KEY_NAMESPACE):
        raise ValueError(f"Redis key prefix {prefix!r} is not under {KEY_NAMESPACE!r}")
    if not scope:
        return prefix
    return f"{KEY_NAMESPACE}{scope}:{prefix[len(KEY_NAMESPACE) :]}"


#: This backend's scope, resolved once.
redis_scope = resolve_redis_scope(runtime.mode, runtime.env.name)
