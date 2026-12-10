import threading
from collections import OrderedDict
from dataclasses import dataclass, field

import socketio

from mascope_backend.file_converter.socket.events import SocketEventHandler
from mascope_backend.file_converter.socket.session import FileContextManager
from mascope_backend.runtime import runtime
from mascope_backend.service_token import FILE_CONVERTER_SERVICE_TOKEN
from mascope_runtime.logging import SENTRY_FINGERPRINT


# The acknowledgement codes that are a verdict on the token itself: any later
# event carrying it would be dropped as well. The others (the token could not
# be checked just now, the backend's role configuration is broken) say
# nothing about the next event, so it is still sent.
TOKEN_REJECTIONS = frozenset({"SOCKET_UNAUTHENTICATED", "SOCKET_FORBIDDEN"})

# The most files whose rejections are kept at once. A file's entry goes when
# its context is cleared; the files that never had one (a peak request carries
# its own token) or whose last acknowledgement came back after it was cleared
# are dropped oldest first past this, so the entries stay bounded for the life
# of the process. Dropping one costs at most one more rejected event and one
# more warning for that file.
MAX_REJECTED_FILES = 256

# The error tracker's issue for a backend that refuses the converter's service
# token: one for every such stretch on every server, since the URL in the
# message would otherwise split it.
TOKEN_REFUSED_FINGERPRINT = "file-converter-service-token-refused"


@dataclass
class _FileRejections:
    """What the backend rejected for one file."""

    # The access token rejected by a TOKEN_REJECTIONS code, whose events are
    # no longer sent (None when only other codes were seen). Neither field
    # is in the repr: both hold the token.
    token: str | None = field(default=None, repr=False)
    # The (token, code) rejections already logged, so each is logged once
    # however many events it drops
    reported: set[tuple[str | None, str]] = field(default_factory=set, repr=False)


class FileConverterSocketClient:
    """Socket.IO client for file converter service"""

    def __init__(
        self,
        url: str,
        peak_recompute_queue=None,
        peak_guard=None,
        shutdown_event=None,
    ):
        self.url = url
        self.sio = socketio.Client(
            logger=False,
            ssl_verify=False,
            # Send no Origin. This is a service-to-service client, not a page, so
            # it has no origin to speak for - but websocket-client synthesises
            # one from the URL it dials unless told not to, and the server side
            # rejects a handshake whose Origin is not the deployment's own (see
            # mascope_backend.socket.server). Suppressing it keeps the converter
            # outside that check entirely rather than relying on the synthesised
            # value happening to match whatever host it connected to.
            websocket_extra_options={"suppress_origin": True},
        )
        # A file's rejections go with its context: the file is done with,
        # and a new upload of it brings a new context and a new token
        self.context_manager = FileContextManager(on_clear=self._forget_rejections)
        # What the backend rejected for each file (by its normalized name),
        # oldest first. An event for a file carrying its rejected token would
        # only be dropped again, so it is not sent. A later context or peak
        # request brings a fresh token, which is sent as usual. Only a
        # rejection of the token itself (TOKEN_REJECTIONS) holds events back.
        # Written from the Socket.IO thread that runs acknowledgement
        # callbacks, read from the processing threads that emit.
        self._rejections: OrderedDict[str | None, _FileRejections] = OrderedDict()
        self._rejected_lock = threading.Lock()
        # How many sent events the backend has not acknowledged yet.
        # ``sio.emit`` only queues a packet, and ``sio.disconnect`` closes the
        # websocket without waiting for the queue, so an event sent right
        # before it is mostly lost; the stop waits on this count before it
        # disconnects. Every event is counted: the backend acknowledges each
        # one it handles, a rejection included, and the last ones a worker or
        # a processor sends while the converter stops (a peak detection's
        # result, a conversion's success) are as easily lost as the stop's
        # own answers.
        self._awaited = 0
        self._awaited_changed = threading.Condition()
        # Whether the last connect attempt was refused by the backend, which
        # makes a stretch of refusals: the first is warned about, the rest
        # are not. Written from the Socket.IO thread that reads the
        # backend's answer, read from the startup wait.
        self._token_refused = False
        self._refusal_lock = threading.Lock()
        self.event_handler = SocketEventHandler(
            self,
            peak_recompute_queue=peak_recompute_queue,
            peak_guard=peak_guard,
            shutdown_event=shutdown_event,
        )
        self._print_registered_events()

    def _print_registered_events(self):
        """Print all registered event handlers in a single line"""
        all_events = [
            f"{event}"
            for namespace in self.sio.handlers.values()
            for event in namespace.keys()
        ]
        runtime.logger.debug(
            f"Registered socket events: {', '.join(sorted(set(all_events)))}"
        )

    def connect(self):
        """Connect to Mascope server.

        Raises on failure; the caller owns retry and logging (during a
        stack restart the backend is expected to be unreachable for a
        while, so a failed attempt here is not an incident by itself).
        """
        # Guard check if already connected (multiple workers race condition)
        if self.sio.connected:
            runtime.logger.debug("Already connected, skipping reconnect")
            return

        self.sio.connect(
            self.url,
            headers={"X-Service-Name": "file-converter"},
            # Prove this is the genuine converter, not a client that guessed the
            # public X-Service-Name string; the backend refuses the namespace
            # connect without it (see the /file-converter connect handler).
            auth={"service_token": FILE_CONVERTER_SERVICE_TOKEN},
            namespaces=["/file-converter"],
            # Websocket only: a single persistent connection stays pinned to one
            # backend worker. The default polling handshake issues several HTTP
            # requests that a multi-worker backend (workers="auto") load-balances
            # across processes, so the Engine.IO session is never found on the
            # worker handling the next request and the namespace never connects.
            # The file-converter reaches the backend directly (no nginx ip_hash
            # stickiness), so it must avoid polling itself.
            transports=["websocket"],
        )

    @property
    def token_refused(self) -> bool:
        """Whether the backend refused the last attempt to connect."""
        with self._refusal_lock:
            return self._token_refused

    def connect_failed(self, reason=None) -> None:
        """Read why an attempt to connect the namespace failed.

        Called for Socket.IO's ``connect_error`` event, which comes both for
        an attempt of ``connect`` and for one of the reconnects the library
        runs by itself after a drop. The backend refusing the namespace
        sends the reason as a dict (``{"message": "Connection rejected by
        server"}``); a backend that could not be reached at all (connection
        refused, name not resolved) comes as a string. The backend refuses
        the namespace when the service token the converter derived does not
        match its own, which is a converter or a backend still running with
        an older ``jwt_secret_key``: no retry heals that, so it is a warning
        from the first refusal, not a wait for the backend to come up. It
        refuses also when it cannot register the converter's presence, which
        the converter cannot tell apart and which passes by itself.

        :param reason: What ``connect_error`` carried
        """
        refused = isinstance(reason, dict)
        with self._refusal_lock:
            first = refused and not self._token_refused
            self._token_refused = refused
        if not refused:
            return
        if not first:
            runtime.logger.debug(
                f"The backend at {self.url} refused the file converter's "
                "service token again"
            )
            return
        runtime.logger.bind(
            **{SENTRY_FINGERPRINT: [TOKEN_REFUSED_FINGERPRINT]}
        ).warning(
            f"The backend at {self.url} is reachable but refused the file "
            "converter's service token. The two were most likely started with "
            "different jwt_secret_key values: restart the file converter (or "
            "both) so they read the same secret. The converter keeps retrying "
            "but cannot process files until it is accepted."
        )

    def connect_succeeded(self) -> None:
        """End a stretch of refusals: the namespace is connected."""
        with self._refusal_lock:
            self._token_refused = False

    def emit(self, event: str, data: dict, auth: dict = {}):
        """Emit an event to the server, with optional auth.
        If auth is not provided, will try to fill from file context
        (if filename is in data and context exists).
        The event is counted until the backend acknowledges it, so
        ``wait_for_acknowledgements`` can hold a disconnect until it is
        delivered.

        :param event: Event name to emit
        :type event: str
        :param data: Event data dict
        :type data: dict
        :param auth: Optional auth dict with 'access_token' and 'user_id'.
        :type auth: dict | None, optional
        """
        counted = False
        try:
            file_context = None
            if "filename" in data:
                # If filename is provided, try to get file context (for auth fallback)
                file_context = self.context_manager.get_context(data["filename"])
            if auth:
                # If auth is provided, it takes precedence over file context
                data.update(auth)
            else:
                # If no auth provided, try to fill from file context (if exists)
                if file_context is not None:
                    data.update(
                        {
                            "access_token": file_context.access_token,
                            "user_id": file_context.user_id,
                        }
                    )
            file_key = self._file_key(data)
            access_token = data.get("access_token")
            if access_token and self._is_rejected(file_key, access_token):
                runtime.logger.debug(
                    f"Not emitting {event} for {data.get('filename')}: "
                    "the backend rejected its access token"
                )
                return
            callback = self._counted(
                self._acknowledgement_handler(event, file_key, access_token)
            )
            with self._awaited_changed:
                self._awaited += 1
            counted = True
            self.sio.emit(
                event,
                data,
                namespace="/file-converter",
                callback=callback,
            )
        except Exception:
            if counted:
                self._acknowledged()
            runtime.logger.exception(f"Failed to emit {event}")

    def _counted(self, callback):
        """``callback``, which also counts its event as acknowledged."""

        def on_acknowledgement(*args):
            try:
                callback(*args)
            finally:
                self._acknowledged()

        return on_acknowledgement

    def _acknowledged(self) -> None:
        with self._awaited_changed:
            self._awaited = max(self._awaited - 1, 0)
            self._awaited_changed.notify_all()

    def forget_awaited(self) -> None:
        """Stop waiting for acknowledgements the connection took with it.

        Called when the socket disconnects: an event the backend had not
        acknowledged by then never will be, and a wait for it would only run
        to its timeout.
        """
        with self._awaited_changed:
            self._awaited = 0
            self._awaited_changed.notify_all()

    def wait_for_acknowledgements(self, timeout: float) -> bool:
        """Wait until the backend has acknowledged every event sent.

        :param timeout: The most seconds to wait.
        :type timeout: float
        :return: Whether all were acknowledged in time
        :rtype: bool
        """
        with self._awaited_changed:
            return self._awaited_changed.wait_for(lambda: self._awaited == 0, timeout)

    def _file_key(self, data: dict) -> str | None:
        """The name rejections are kept under: the file's normalized name, so
        a polarity's events and its file's share one (None for no file)."""
        filename = data.get("filename")
        if not isinstance(filename, str):
            return None
        return self.context_manager._normalize_filename(filename)

    def _is_rejected(self, file_key: str | None, access_token: str) -> bool:
        with self._rejected_lock:
            rejections = self._rejections.get(file_key)
            return rejections is not None and rejections.token == access_token

    def _forget_rejections(self, file_key: str) -> None:
        """Drop what was rejected for a file whose context was cleared."""
        with self._rejected_lock:
            self._rejections.pop(file_key, None)

    def _acknowledgement_handler(
        self, event: str, file_key: str | None, access_token: str | None
    ):
        """The callback that reads the backend's acknowledgement of ``event``.

        The backend acknowledges an event it rejects for auth with
        ``{"error": <code>}`` and drops it (``file_converter_socket_auth``); an
        accepted event's acknowledgement is its handler's return, today
        nothing. A rejection is logged once per file, token and code while
        the file's entry is kept; after its context is cleared or the entry
        is evicted (``MAX_REJECTED_FILES``), the same rejection is logged
        again. A rejection of the token itself (``TOKEN_REJECTIONS``) also
        remembers the token, so ``emit`` stops sending that file's events
        with it; any other code drops that one event only, since the next
        may pass.
        Events already sent before the first acknowledgement came back are
        dropped by the backend too, and logged no further. An event sent
        with no token is never held back: ``emit`` compares only a token it
        is about to send.
        """

        def on_acknowledgement(*args):
            payload = args[0] if args else None
            if not isinstance(payload, dict) or "error" not in payload:
                return
            code = str(payload["error"])
            holds_back = code in TOKEN_REJECTIONS
            with self._rejected_lock:
                rejections = self._rejections.get(file_key)
                if rejections is None:
                    rejections = self._rejections[file_key] = _FileRejections()
                    while len(self._rejections) > MAX_REJECTED_FILES:
                        self._rejections.popitem(last=False)
                if holds_back:
                    rejections.token = access_token
                # Named so error reports filter it: it holds the token.
                token_and_code = (access_token, code)
                if token_and_code in rejections.reported:
                    return
                rejections.reported.add(token_and_code)
            consequence = (
                "not sending further events for it with this access token"
                if holds_back
                else "that event is lost; later events are still sent"
            )
            # One issue for every such rejection: the file name in the
            # message would otherwise split it into one per file
            runtime.logger.bind(
                **{SENTRY_FINGERPRINT: ["file-converter-event-rejected", code]}
            ).warning(
                f"The backend rejected file converter event {event} for "
                f"{file_key}: {code}; {consequence}"
            )

        return on_acknowledgement
