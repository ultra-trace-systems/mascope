"""Socket storage configuration.

Centralized configuration for Redis-backed socket state storage including
session management and room tracking.
"""

from pydantic import BaseModel

from mascope_backend.redis_scope import redis_scope, scoped_key_prefix


class SocketStorageConfig(BaseModel):
    """
    Configuration for socket storage (sessions, rooms, etc.).

    Defines TTL values and Redis key prefixes for socket-related state.

    With a ``scope`` (dev, see ``mascope_backend.redis_scope``) every key
    carries it after the ``mascope:`` namespace, so instances on one Redis keep
    their sessions, rooms, socket indexes, service presence and worker
    heartbeats apart. Unscoped, the keys start with the bare prefixes below.
    """

    # This backend's Redis scope; "" in production
    scope: str = ""

    # TTL settings (in seconds)
    session_ttl: int = 86400  # 24 hours - Socket session lifetime
    room_ttl: int = 86400  # 24 hours - Room membership tracking lifetime

    # A web socket's session, its entry in its user's socket index and its room
    # record are refreshed by the worker holding the connection for as long as
    # it stays connected, not only when the client emits: the SPA emits nothing
    # but subscribe/unsubscribe, so a tab that only listens would otherwise have
    # them lapse under it and could no longer be evicted. A worker that dies
    # takes its renewals with it, and the TTLs above clear what it left.
    session_renewal_interval: int = 3600  # How often a connected socket refreshes them

    # Service presence keys are short-lived and refreshed while the service
    # stays connected, so a key can never outlive the process that wrote it: an
    # unclean backend death (power loss, OOM, `docker kill`) runs no disconnect
    # handler, and without expiry the stale key would report a converter
    # connected until Redis was flushed. The TTL bounds that window; the renewal
    # interval must stay well under it so an event-loop stall cannot let a live
    # service's key lapse.
    service_ttl: int = 30  # Presence key lifetime absent renewal
    service_renewal_interval: int = 10  # How often a connected service refreshes it

    # A worker's heartbeat key tells a web socket it still holds from one a
    # dead worker left behind (see storage/workers.py): the session above
    # outlives its worker by up to a day, the heartbeat by worker_ttl. As for
    # services, the renewal interval stays well under the TTL.
    worker_ttl: int = 30  # Heartbeat key lifetime absent renewal
    worker_renewal_interval: int = 10  # How often a running worker refreshes it
    # A failed heartbeat is a warning kept out of monitoring, like any Redis
    # blip the socket storage rides out. This many timed beats failed in a row
    # report the outage to monitoring once, and the next beat that succeeds
    # reports it over; a web socket's connect beats too, but only its success
    # counts. At one beat per worker_renewal_interval, six span about a minute
    # (two when Redis hangs, as each beat then waits out its timeouts), where a
    # Redis restart is answering again by the next beat or the one after.
    redis_outage_beats: int = 6

    # An eviction or a logout's sign-out that found Redis out of reach is kept
    # by the worker that tried it (see socket/eviction.py), which asks Redis
    # again every interval and tries it once more when it answers. At most this
    # many are kept; one more is dropped with a monitored error.
    sign_out_retry_interval: int = 10  # How often a kept sign-out asks again
    sign_out_retry_limit: int = 1000  # How many a worker keeps

    # A web socket the renewal finds with no session but in rooms was signed
    # out partway, or is signing in, which clears its session before it saves
    # the new one. It is read again after this pause, and taken out of its
    # rooms only if it still has no session (see socket/eviction.py).
    sessionless_check_pause: float = 5.0  # Seconds between the two reads

    # Redis key prefixes
    session_key_prefix: str = "mascope:session:"  # Session storage keys
    room_members_key_prefix: str = "mascope:rooms:members:"  # Users in room
    room_user_key_prefix: str = "mascope:rooms:user:"  # Rooms user is in
    service_key_prefix: str = "mascope:service:"  # Service presence keys
    user_sockets_key_prefix: str = "mascope:sockets:user:"  # A user's web sockets
    socket_rooms_key_prefix: str = "mascope:sockets:rooms:"  # Rooms a socket is in
    worker_key_prefix: str = "mascope:workers:"  # Worker heartbeat keys
    socket_worker_key_prefix: str = "mascope:sockets:worker:"  # A socket's worker
    # Web sessions a logout has ended (api/new/auth/sessions.py)
    ended_session_key_prefix: str = "mascope:sessions:ended:"

    def _prefix(self, prefix: str) -> str:
        """
        One of the prefixes above, with this config's scope in it.

        Every key is built through this, so scoping it scopes each key the
        methods below build.

        :param prefix: One of the ``*_key_prefix`` fields.
        :return: The prefix unscoped; ``mascope:<scope>:...`` scoped.
        """
        return scoped_key_prefix(prefix, self.scope)

    def session_key(self, sid: str, namespace: str) -> str:
        """
        Build Redis key for session storage.

        :param sid: Socket.IO session ID
        :type sid: str
        :param namespace: Socket.IO namespace
        :type namespace: str
        :return: Redis key in format 'mascope:session:{namespace}:{sid}'
        :rtype: str
        """
        return f"{self._prefix(self.session_key_prefix)}{namespace}:{sid}"

    def members_key(self, room_id: str) -> str:
        """
        Build Redis key for room members set.

        :param room_id: Room identifier (e.g., "batch-123")
        :return: Full Redis key (e.g., "mascope:rooms:members:batch-123")
        """
        return f"{self._prefix(self.room_members_key_prefix)}{room_id}"

    def user_key(self, user_id: int) -> str:
        """
        Build Redis key for user's room set.

        :param user_id: User ID
        :type user_id: int
        :return: Full Redis key (e.g., "mascope:rooms:user:5")
        """
        return f"{self._prefix(self.room_user_key_prefix)}{user_id}"

    def service_key(self, service_name: str) -> str:
        """
        Build Redis key for service presence.

        :param service_name: Service identifier (e.g., "file-converter")
        :type service_name: str
        :return: Full Redis key (e.g., "mascope:service:file-converter")
        :rtype: str
        """
        return f"{self._prefix(self.service_key_prefix)}{service_name}"

    def user_sockets_key(self, user_id: int) -> str:
        """
        Build Redis key for the set of a user's web socket session IDs.

        :param user_id: User ID
        :type user_id: int
        :return: Full Redis key (e.g., "mascope:sockets:user:5")
        :rtype: str
        """
        return f"{self._prefix(self.user_sockets_key_prefix)}{user_id}"

    def socket_rooms_key(self, sid: str) -> str:
        """
        Build Redis key for the set of rooms one web socket has joined.

        :param sid: Socket.IO session ID
        :type sid: str
        :return: Full Redis key (e.g., "mascope:sockets:rooms:abc123")
        :rtype: str
        """
        return f"{self._prefix(self.socket_rooms_key_prefix)}{sid}"

    def worker_key(self, worker_id: str) -> str:
        """
        Build Redis key for a worker's heartbeat.

        :param worker_id: Worker identifier
        :type worker_id: str
        :return: Full Redis key (e.g., "mascope:workers:4f1c...")
        :rtype: str
        """
        return f"{self._prefix(self.worker_key_prefix)}{worker_id}"

    def socket_worker_key(self, sid: str) -> str:
        """
        Build Redis key for the worker holding one web socket.

        :param sid: Socket.IO session ID
        :type sid: str
        :return: Full Redis key (e.g., "mascope:sockets:worker:abc123")
        :rtype: str
        """
        return f"{self._prefix(self.socket_worker_key_prefix)}{sid}"

    def ended_session_key(self, session_id: str) -> str:
        """
        Build Redis key for the record that a web session has been ended.

        Scoped like the rest: instances on one Redis may hold copies of the
        same accounts, and the id of an older session is made of its account
        and its issue time.

        :param session_id: The session, as ``sessions.web_session_id`` names it
        :type session_id: str
        :return: Full Redis key (e.g., "mascope:sessions:ended:x7Qf...")
        :rtype: str
        """
        return f"{self._prefix(self.ended_session_key_prefix)}{session_id}"


# Global storage config instance
storage_config = SocketStorageConfig(scope=redis_scope)
