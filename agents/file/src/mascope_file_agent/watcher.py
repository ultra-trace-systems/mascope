"""Watching a folder, and telling when a new file in it is complete."""

import errno
import logging
import os
import time
from queue import Empty, Queue
from threading import Event, Lock
from typing import Callable, Iterable

import watchdog
from watchdog.events import IgnorePolicy, PatternMatchingEventHandler
from watchdog.observers import Observer
from watchdog.utils.patterns import match_any_paths

from mascope_file_agent._threads import Task
from mascope_file_agent.state import UploadRecord
from mascope_sdk.acquisition import SIDECAR_SUFFIX


#: Seconds between two looks at a file that is still being written.
POLL_INTERVAL = 1

#: Seconds the observer's own thread is given to end once it is told to. It
#: only ever hands a path over, so it ends at once; the bound is there so that
#: a stop with no deadline is never a wait an interrupt cannot reach.
OBSERVER_STOP_TIME = 5

#: Windows' code for a right the account does not have. A file another program
#: holds open is a sharing violation, 32, and Python raises PermissionError
#: for both.
ERROR_ACCESS_DENIED = 5


def _access_denied(error: PermissionError) -> bool:
    """Whether the account lacks a right, rather than the file being in use.

    On Windows only the system's own code tells the two apart: both carry the
    errno EACCES. Elsewhere there is no such code, and errno says it.
    """
    winerror = getattr(error, "winerror", None)
    if winerror is not None:
        return winerror == ERROR_ACCESS_DENIED
    return error.errno in (errno.EACCES, errno.EPERM)


def _in_any_folder(pattern: str) -> str:
    """The watchdog pattern that takes ``pattern``'s file names in any folder.

    A mask names files (``*.raw``), and watchdog matches a pattern against
    the event's whole path (``PurePath.full_match``), where ``*.raw`` takes
    nothing: ``**/*.raw`` takes the same files the mask names, wherever under
    the watched folder they are.
    """
    return pattern if pattern.startswith("**/") else f"**/{pattern}"


class FileSystemWatcher:
    """Watch a folder for new files, and report each one once it is complete.

    A file is complete when its size has stopped changing and it can be
    renamed, which on Windows it cannot while the program writing it holds it
    open. Each complete file is handed to the ``on_ready`` callbacks, in
    order, one file at a time, on a thread of the watcher's own.

    :param path: The folder to watch.
    :param mask: Pattern of the file names to report.
    :param recursive: Whether subfolders are watched too.
    :param on_ready: Called with the path of each complete file, in order. An
        error in one is logged and does not keep the file from the rest.
    :param on_dropped: Called with the path of each file the watcher had seen
        and did not report, because it was stopped first.
    :param logger: Where the lines go.
    :param shutdown_event: Set to give up waiting for files to complete;
        :meth:`stop` sets it.
    :param ignored_folders: Names of folders whose files are never reported,
        wherever under ``path`` they are.
    :param record: Holds the files being handled, so that a file seen twice
        is handled once; each is noted in it when seen, and let go of when it
        turns out to be no file to upload. None for a record of its own.
    """

    class FileSystemEventHandler(PatternMatchingEventHandler):
        """File system event handler

        Implement callbacks for file system events.

        :param PatternMatchingEventHandler: Event handler from the watchdog package
        :type PatternMatchingEventHandler: watchdog.events.PatternMatchingEventHandler
        """

        def __init__(self, client, patterns):
            self.client = client
            # An acquisition record beside a data file goes with that file's
            # upload and is never a file to upload, whatever the mask takes.
            # A move is let through unless both of its names are records:
            # on_moved judges it by its new name alone.
            super().__init__(
                patterns=[_in_any_folder(p) for p in patterns],
                ignore_patterns=[_in_any_folder(f"*{SIDECAR_SUFFIX}")],
                ignore_policy=IgnorePolicy.ALL,
            )

        def on_created(self, event: watchdog.events.FileSystemEvent) -> None:
            """New file created

            :param event: Filesystem event
            :type event: watchdog.events.FileSystemEvent
            """
            self.client.seen(event.src_path)

        def on_moved(self, event: watchdog.events.FileSystemEvent) -> None:
            """File moved

            :param event: Filesystem event
            :type event: watchdog.events.FileSystemEvent
            """
            # A move is reported when either of its two names matches. Only
            # the new one says whether this is now a file to upload: one
            # renamed away from the mask - to x.raw.bak, say - is not, and
            # taken all the same it is refused for its extension and copied
            # to failed_uploads as if it had been tried.
            if match_any_paths(
                [event.dest_path],
                included_patterns=self.patterns,
                excluded_patterns=self.ignore_patterns,
                case_sensitive=self.case_sensitive,
            ):
                self.client.seen(event.dest_path)

    def __init__(
        self,
        path: str,
        mask: str,
        recursive: bool = False,
        on_ready: Iterable[Callable[[str], None]] = (),
        on_dropped: Callable[[str], None] | None = None,
        logger=None,
        shutdown_event=None,
        ignored_folders: Iterable[str] = (),
        record: UploadRecord | None = None,
    ):
        self.path = path
        self.mask = mask
        self.recursive = recursive
        #: The callbacks a complete file is handed to, in order.
        self.on_ready = list(on_ready)
        self.on_dropped = on_dropped
        self.logger = logger or logging.getLogger(__name__)
        self.shutdown_event = shutdown_event or Event()
        self.ignored_folders = tuple(ignored_folders)
        self.record = record if record is not None else UploadRecord(logger=self.logger)
        self.observer = Observer()
        self.handler = self.FileSystemEventHandler(self, patterns=[self.mask])
        # The files the observer saw, in the order it saw them. They are
        # handled on a thread of the watcher's own, not on the observer's:
        # the observer holds a lock of its own while a handler runs, and
        # stopping it waits for that lock - so a handler that waited for a
        # file to complete would hold up the stop for as long as it took.
        self._seen = Queue()
        self._handling = Task(self._handle_seen, "file-agent-watcher")
        self._lock = Lock()
        self._watching = False

    def seen(self, fname: str) -> None:
        """Take a new file from the observer, to handle in its turn.

        A file already being handled is not taken again: a file written under
        one name and renamed to another can be reported twice, and the server
        refuses the second upload of a file it holds.

        :param fname: File path
        :type fname: str
        """
        if self._ignored(fname) is None and not self.record.add_pending(fname):
            self.logger.debug(f"Already handling {fname}")
            return
        self._seen.put((fname, None))

    def check(self, fname: str, hand_to: Callable[[str], None]) -> None:
        """Take a file found other than by the observer, to handle in its turn.

        It is waited on to be complete as a new file is, and then handed to
        ``hand_to`` alone, not to the ``on_ready`` callbacks: it is a file
        that was there before the watcher was, and what they write beside a
        new file may not hold for it. Note it in the record as being handled
        before handing it here.

        :param fname: File path
        :type fname: str
        :param hand_to: Called with the path once the file is complete
        :type hand_to: Callable[[str], None]
        """
        self._seen.put((fname, (hand_to,)))

    def matches(self, fname: str) -> bool:
        """Whether a file is one the watcher reports.

        It matches the mask, is no acquisition record, and is in no ignored
        folder: the test an event's path passes.

        :param fname: File path, under the watched folder
        :type fname: str
        :return: True for a file the watcher would report
        :rtype: bool
        """
        return self._ignored(fname) is None and match_any_paths(
            [fname],
            included_patterns=self.handler.patterns,
            excluded_patterns=self.handler.ignore_patterns,
            case_sensitive=self.handler.case_sensitive,
        )

    def _handle_seen(self) -> None:
        """Handle the files the observer saw, one at a time, until stopped."""
        while True:
            item = self._seen.get()
            if item is None:
                return
            fname, callbacks = item
            try:
                self.on_filesystem_object_created(fname, callbacks)
            except Exception:
                self.logger.exception("Unexpected error handling filesystem event")

    def _ignored(self, fname: str) -> str | None:
        """The ignored folder the file is in, or None when it is in none."""
        folders = os.path.normpath(fname).split(os.sep)
        for ignored in self.ignored_folders:
            if ignored in folders:
                return ignored
        return None

    def on_filesystem_object_created(
        self, fname: str, callbacks: Iterable[Callable[[str], None]] | None = None
    ) -> None:
        """Callback on file created.

        First wait while filesize is changing. Then check file access
        by dummy rename operation. Finally, hand the file to ``on_ready``.

        :param fname: File path
        :type fname: str
        :param callbacks: What to hand the file to; None for ``on_ready``
        :type callbacks: Iterable[Callable[[str], None]] | None
        """
        ignored = self._ignored(fname)
        if ignored is not None:
            # failed_uploads holds copies of files that already failed; watching
            # it recursively would re-upload (and re-fail) them in a loop
            self.logger.debug(f"Ignoring file in {ignored}: {fname}")
            self.record.discard(fname)
            return
        if callbacks is None:
            self.logger.info(f"File created: {fname}")
        try:
            complete = self._wait_until_complete(fname)
        except FileNotFoundError as e:
            # Deleted or renamed while it was still being written, which
            # acquisition software does as a matter of course - a temporary
            # name until the file is whole, say. Nothing went wrong here.
            self.logger.warning(
                f"{os.path.basename(fname)}: not uploaded, as it was gone "
                f"before it was complete ({e}). A file renamed to a name the "
                "agent watches for is uploaded under that name."
            )
            self.record.discard(fname)
            return
        if not complete:
            if self.on_dropped is not None:
                self.on_dropped(fname)
            return
        for callback in tuple(self.on_ready if callbacks is None else callbacks):
            try:
                callback(fname)
            except Exception:
                self.logger.exception(
                    f"Unexpected error handling the new file {fname}; continuing"
                )

    def _wait_until_complete(self, fname: str) -> bool:
        """Wait until nothing is writing the file.

        A rename refused because the account lacks the right to it is logged
        once as an error and waited on like a file in use. The file is not
        handed on without the test: a program can hold a file readable and
        unchanged between two writes, and the server refuses a second upload
        of a file it holds.

        :param fname: File path
        :type fname: str
        :return: Whether the file is complete; False when the wait was given
            up because the watcher is stopping
        :rtype: bool
        """
        filesize = -1
        denied = False
        while True:
            while filesize != os.path.getsize(fname):
                filesize = os.path.getsize(fname)
                if self.shutdown_event.wait(POLL_INTERVAL):
                    return False
            try:
                os.rename(fname, fname)
                return True
            except PermissionError as e:
                if _access_denied(e) and not denied:
                    denied = True
                    self.logger.error(
                        f"{os.path.basename(fname)}: not uploaded yet, as the "
                        "account the agent runs as may not rename files in "
                        f"{os.path.dirname(fname)} ({e}). The agent renames "
                        "each new file to its own name to tell that it is "
                        "complete. Give the account the Modify right on the "
                        "folder and the files in it. The agent keeps trying, "
                        "and the files after this one wait for it."
                    )
                else:
                    self.logger.debug(f"File {fname} is not ready")
                if self.shutdown_event.wait(POLL_INTERVAL):
                    return False

    def start(self) -> None:
        """Start watching.

        Start `FileSystemEventHandler`

        :raises FileNotFoundError: If the watched folder is not there
        :raises OSError: If the observer could not open the watched folder in
            the time it waits for it: on Windows, a folder the account the
            agent runs as may not read, or one on a network share that is
            offline or slow to answer
        """
        # Looked for here, not left to the observer: on Windows it opens the
        # folder on a thread of its own, and a folder that is not there ends
        # that thread and leaves start() to give up waiting for it, with an
        # error that does not say why.
        if not os.path.isdir(self.path):
            raise FileNotFoundError(f"The watched folder is not there: {self.path}")
        # Under the lock stop() takes, so that a stop from another thread
        # finds the watcher either not started or started, never in between.
        with self._lock:
            self.observer.schedule(self.handler, self.path, recursive=self.recursive)
            try:
                self.observer.start()
            except Empty as e:
                # watchdog 7's Windows observer opens the folder on a reader
                # thread of its own and waits two seconds for it. When the
                # open fails, that thread prints its error and ends, and the
                # wait runs out with an error that names nothing. The
                # observer's own thread has not started by then, so stop()
                # finds nothing to wait for.
                raise OSError(
                    f"The watched folder could not be opened: {self.path}. "
                    "Windows did not open it within the time the folder "
                    "watcher waits for it. Check that the account the agent "
                    "runs as may read the folder and, for a folder on a "
                    "network share, that the share is reachable and answers "
                    "in time."
                ) from e
            self._handling.start()
            self._watching = True
        scope = " and its subfolders" if self.recursive else ""
        self.logger.info(
            f"Started watching {self.path}{scope} for new files "
            f"matching pattern '{self.mask}'"
        )

    def stop(self, timeout: float | None = None) -> bool:
        """Stop watching.

        Stop `FileSystemEventHandler`. A file whose turn had not come is
        handed to ``on_dropped``, and so is one the watcher was still waiting
        on to be complete.

        :param timeout: Seconds to wait for the file being handled, which is
            as long as its ``on_ready`` callbacks take; None to wait until
            they are done
        :type timeout: float | None
        :return: Whether the watcher's threads ended in that time. False when
            called from an ``on_ready`` callback, whose thread ends after it.
        :rtype: bool
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        self.shutdown_event.set()
        with self._lock:
            watching, self._watching = self._watching, False
            if watching:
                self.observer.stop()
                # Behind whatever the observer had already seen.
                self._seen.put(None)
        if self.observer.ident is None:
            return True  # never started
        self.observer.join(
            OBSERVER_STOP_TIME if timeout is None else min(timeout, OBSERVER_STOP_TIME)
        )
        # The thread that handles the files is the one a stop can have to wait
        # for. Asked from one of its own callbacks, it ends after the callback.
        ended = self._handling.wait(
            None if deadline is None else max(0.0, deadline - time.monotonic())
        )
        if ended and watching:
            self.logger.info("File system watcher stopped")
        return ended
