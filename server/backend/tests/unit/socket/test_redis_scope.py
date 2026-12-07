"""
Tests for the Redis scope: what keeps dev instances on one Redis apart.

Several dev instances share one Redis. Without a scope they publish and hear
Socket.IO events on one channel - a browser on one reloads on another's
events - and pool their socket storage by id. In dev the channel and every
socket storage key carry the env; a production server keeps the bare names it
has always used, spelled out here so a change to them is a deliberate one.
"""

import pytest

from mascope_backend import redis_scope as scope_module
from mascope_backend.redis_scope import (
    resolve_redis_scope,
    scoped_key_prefix,
    socketio_channel,
)
from mascope_backend.socket import server as server_module
from mascope_backend.socket.storage import config as storage_config_module
from mascope_backend.socket.storage.config import SocketStorageConfig


@pytest.fixture(autouse=True)
def _no_scope_override(monkeypatch):
    """Let the mode decide, whatever the shell running the tests exported."""
    monkeypatch.delenv("MASCOPE_COOKIE_SCOPED", raising=False)


def _every_key(config: SocketStorageConfig) -> list[str]:
    """One key of each kind the socket storage writes."""
    return [
        config.session_key("abc123", "/"),
        config.members_key("batch-7"),
        config.user_key(5),
        config.service_key("file-converter"),
        config.user_sockets_key(5),
        config.socket_rooms_key("abc123"),
        config.worker_key("w1"),
        config.socket_worker_key("abc123"),
    ]


# Today's production names. A production server must keep them: renaming one
# would orphan what a running server wrote, and the channel would split the
# workers of an upgraded deployment from those not yet restarted.
PRODUCTION_KEYS = [
    "mascope:session:/:abc123",
    "mascope:rooms:members:batch-7",
    "mascope:rooms:user:5",
    "mascope:service:file-converter",
    "mascope:sockets:user:5",
    "mascope:sockets:rooms:abc123",
    "mascope:workers:w1",
    "mascope:sockets:worker:abc123",
]


# --- the scope ----------------------------------------------------------------


def test_production_has_no_scope():
    assert resolve_redis_scope("prod", "default") == ""


def test_dev_is_scoped_to_the_env():
    assert resolve_redis_scope("dev", "wt-a") == "wt-a"
    assert resolve_redis_scope("dev", "wt-b") == "wt-b"


def test_an_env_name_with_a_colon_cannot_reach_another_envs_keys():
    # "a:rooms" would otherwise make "mascope:a:rooms:..." keys, which read as
    # env "a"'s. The scope is a token without separators.
    scope = resolve_redis_scope("dev", "a:rooms")

    assert ":" not in scope
    assert scope != "a"


@pytest.mark.parametrize("value", ["0", "false", "off"])
def test_the_cookie_override_turns_the_scope_off_too(monkeypatch, value):
    # One switch for the cookie and the Redis names, so the two cannot
    # disagree about whether an instance is scoped.
    monkeypatch.setenv("MASCOPE_COOKIE_SCOPED", value)

    assert resolve_redis_scope("dev", "wt-a") == ""


def test_the_cookie_override_turns_the_scope_on_in_production(monkeypatch):
    monkeypatch.setenv("MASCOPE_COOKIE_SCOPED", "1")

    assert resolve_redis_scope("prod", "wt-a") == "wt-a"


# --- the Socket.IO channel ----------------------------------------------------


def test_production_channel_is_the_library_default():
    assert socketio_channel("") == "socketio"


def test_dev_channels_of_two_envs_differ():
    channel_a = socketio_channel(resolve_redis_scope("dev", "wt-a"))
    channel_b = socketio_channel(resolve_redis_scope("dev", "wt-b"))

    assert channel_a == "socketio:wt-a"
    assert channel_b == "socketio:wt-b"


class _ManagerSpy:
    """Stands in for socketio.AsyncRedisManager, recording how it was made."""

    made: list[tuple[str, dict]] = []

    def __init__(self, url, **kwargs):
        type(self).made.append((url, kwargs))


@pytest.fixture
def manager_spy(monkeypatch):
    _ManagerSpy.made = []
    monkeypatch.setattr(server_module.socketio, "AsyncRedisManager", _ManagerSpy)
    monkeypatch.setattr(server_module.socketio, "AsyncServer", lambda **kwargs: kwargs)
    return _ManagerSpy.made


@pytest.mark.parametrize(
    ("scope", "channel"),
    [("wt-a", "socketio:wt-a"), ("wt-b", "socketio:wt-b"), ("", "socketio")],
)
def test_the_server_publishes_on_its_scopes_channel(
    manager_spy, monkeypatch, scope, channel
):
    monkeypatch.setattr(server_module, "redis_scope", scope)

    made = server_module.create_socket_server()

    assert [kwargs for _, kwargs in manager_spy] == [{"channel": channel}]
    assert made["client_manager"] is not None


# --- the socket storage keys --------------------------------------------------


def test_production_keys_are_todays():
    assert _every_key(SocketStorageConfig()) == PRODUCTION_KEYS
    assert _every_key(SocketStorageConfig(scope="")) == PRODUCTION_KEYS


def test_dev_keys_of_two_envs_all_differ():
    keys_a = _every_key(SocketStorageConfig(scope=resolve_redis_scope("dev", "wt-a")))
    keys_b = _every_key(SocketStorageConfig(scope=resolve_redis_scope("dev", "wt-b")))

    assert set(keys_a).isdisjoint(keys_b)
    assert set(keys_a).isdisjoint(PRODUCTION_KEYS)


def test_dev_keys_carry_the_env_after_the_namespace():
    assert _every_key(SocketStorageConfig(scope="wt-a")) == [
        "mascope:wt-a:session:/:abc123",
        "mascope:wt-a:rooms:members:batch-7",
        "mascope:wt-a:rooms:user:5",
        "mascope:wt-a:service:file-converter",
        "mascope:wt-a:sockets:user:5",
        "mascope:wt-a:sockets:rooms:abc123",
        "mascope:wt-a:workers:w1",
        "mascope:wt-a:sockets:worker:abc123",
    ]


def test_an_env_named_like_a_key_segment_is_still_scoped():
    # An env called "session" must not leave the session keys bare.
    config = SocketStorageConfig(scope="session")

    assert config.session_key("abc123", "/") == "mascope:session:session:/:abc123"


def test_the_storage_uses_this_backends_scope():
    # The one config every storage module imports is built with the scope the
    # socket server's channel is, so keys and channel are scoped together.
    assert storage_config_module.storage_config.scope == scope_module.redis_scope
    assert server_module.redis_scope == scope_module.redis_scope


def test_a_prefix_outside_the_namespace_is_refused():
    with pytest.raises(ValueError):
        scoped_key_prefix("other:session:", "wt-a")
