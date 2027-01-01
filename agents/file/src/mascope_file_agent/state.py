"""The agent's record of what it uploaded and what it still had to upload.

The record is one JSON file in the agent's data folder, beside its
``config.toml``: :data:`STATE_FILENAME`. The agent reads it at start and
writes it while it runs, so that a restart knows which files in the watched
folder still need uploading (:mod:`mascope_file_agent.catch_up`). Its layout::

    {
      "version": 1,
      "uploaded": [
        {"path": "D:\\\\Data\\\\x.raw", "size": 1234, "mtime_ns": 1767225600000000000,
         "at": "2027-01-01T00:00:00Z"}
      ],
      "set_aside": [ ...the same fields... ],
      "seeded": [ ...the same fields... ],
      "pending": ["D:\\\\Data\\\\y.raw"],
      "first_look": "2027-01-01T00:00:00Z"
    }

- ``uploaded``: each file the server accepted, as it was when it was sent:
  its path, size in bytes and modification time in nanoseconds, with the
  time of the upload in UTC. No hash is computed for it.
- ``set_aside``: each file given up on and copied to ``failed_uploads``, in
  the same shape, so that a restart does not send it again. A copy put back
  in the watched folder is a new file to the record: its modification time
  is the copy's.
- ``seeded``: each file the first look through the watched folder found,
  in the same shape, recorded as there already and not sent (below).
- ``pending``: every file the agent had seen and not finished with, whether
  it was waiting to be complete, waiting its turn, or being uploaded. The
  next start queues each of them that is still there.
- ``first_look``: when the catch-up first looked through the watched folder
  with this record, in UTC. Until it has, the record cannot tell a file that
  arrived while the agent was stopped from one it uploaded before it kept a
  record: on a new PC, with the state file deleted, at the first start after
  the upgrade that brought the record in. So the start that finds no
  ``first_look`` - no file at all, or one a run wrote whose catch-up never
  ran, as with a refused credential - records what its look finds in
  ``seeded`` and sends none of it (:mod:`mascope_file_agent.catch_up`).

An entry of ``uploaded``, ``set_aside`` or ``seeded`` older than the
catch-up's age bound (``catch_up_days``) is dropped when the file is
written: the catch-up does not look at a file that old, so the entry can say
nothing it needs. Keys the agent does not know are kept as they were, for a
newer agent that shares the file.

A missing file is an empty record with no ``first_look``. One that cannot
be read or parsed is an empty record too, with a warning in the log, but the
start that finds it sends what its look finds, as it would with the record
whole: the agent never refuses to start over it, and the worst it costs is a
file sent again, which the server refuses as one it holds. Writes go to a file beside it that is then moved into place, so an
interrupted write leaves the previous record whole.
"""

import contextlib
import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from threading import Lock


#: The name of the state file, in the agent's data folder beside config.toml.
STATE_FILENAME = "state.json"

#: The layout this module writes; see the module's description.
STATE_VERSION = 1

#: The lists of files the agent is done with.
_DONE = ("uploaded", "set_aside", "seeded")

#: Windows keeps a file locked while another process has it open (a virus
#: scanner, an indexer), so the move into place is tried a few times.
_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_DELAY_S = 0.2


def _key(path: str) -> str:
    """The form of a path two names of the same file share.

    On Windows a path differs in case and separators from another name of the
    same file; on POSIX only a redundant separator or ``.`` does.
    """
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _utc_now() -> str:
    """Now in UTC, to the second, as ISO 8601 with a Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(stamp: str) -> float | None:
    """Seconds since the epoch of an ``at`` stamp; None when it is not one."""
    try:
        return (
            datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
            .replace(tzinfo=timezone.utc)
            .timestamp()
        )
    except (TypeError, ValueError):
        return None


class UploadRecord:
    """What the agent uploaded, and what it had still to upload.

    Safe to use from any thread. Changes are kept in memory and written by
    :meth:`flush`, which the upload loop calls about once a second and the
    agent calls again when it stops.

    :param path: The state file; None to keep the record in memory only, when
        nothing is read at start and nothing written.
    :param logger: Where the lines go.
    :param max_age: Seconds an entry of ``uploaded``, ``set_aside`` or
        ``seeded`` is kept.
    """

    def __init__(self, path: str | None = None, logger=None, max_age: float = 0):
        self.path = path
        self.logger = logger or logging.getLogger(__name__)
        self.max_age = max_age
        self._lock = Lock()
        self._flushing = Lock()
        self._done: dict[str, dict[str, dict]] = {name: {} for name in _DONE}
        # Path by key, in the order the files were seen.
        self._pending: dict[str, str] = {}
        # What the last start found in the file: the files the agent had not
        # finished with when it stopped.
        self._previous: list[str] = []
        # When the catch-up first looked with this record; None while it has
        # not (see the module).
        self._first_look: str | None = None
        # Whether the file was there but could not be read.
        self._damaged = False
        # Keys of the file this module does not know, written back as read.
        self._other: dict = {}
        self._dirty = False
        self._write_failed = False

    @property
    def kept(self) -> bool:
        """Whether the record is kept in a file, and so outlives the agent."""
        return self.path is not None

    def load(self) -> None:
        """Read the state file, if there is one; anything else is an empty record."""
        if self.path is None:
            return
        try:
            with open(self.path, "rb") as file:
                data = json.load(file)
            if not isinstance(data, dict):
                raise ValueError("it does not hold a JSON object")
        except FileNotFoundError:
            self.logger.info(
                f"No upload record at {self.path} yet; starting an empty one."
            )
            return
        except (OSError, ValueError) as e:
            self._damaged = True
            self.logger.warning(
                f"The upload record {self.path} could not be read ({e}). Starting "
                "with an empty one: files in the watched folder the agent "
                "uploaded before may be sent again, and the server refuses "
                "those it holds."
            )
            return
        done = {name: {} for name in _DONE}
        pending: dict[str, str] = {}
        for name in _DONE:
            for entry in data.get(name) or ():
                entry = self._entry(entry)
                if entry is not None:
                    done[name][_key(entry["path"])] = entry
        for path in data.get("pending") or ():
            if isinstance(path, str) and path:
                pending.setdefault(_key(path), path)
        with self._lock:
            self._done = done
            self._pending = pending
            self._previous = list(pending.values())
            first_look = data.get("first_look")
            self._first_look = first_look if isinstance(first_look, str) else None
            self._other = {
                key: value
                for key, value in data.items()
                if key not in ("version", "pending", "first_look", *_DONE)
            }

    @staticmethod
    def _entry(entry) -> dict | None:
        """An entry of one of the lists of files done with, as read; None when it
        is not one."""
        if not isinstance(entry, dict):
            return None
        path, size, mtime = entry.get("path"), entry.get("size"), entry.get("mtime_ns")
        if not isinstance(path, str) or not path:
            return None
        if not isinstance(size, int) or not isinstance(mtime, int):
            return None
        return {"path": path, "size": size, "mtime_ns": mtime, "at": entry.get("at")}

    @property
    def first_look_due(self) -> bool:
        """Whether the catch-up has not yet looked through the folder with this
        record, which cannot then tell what it uploaded before; see the module.

        False for a file that was there but could not be read: that start
        sends what it finds.
        """
        with self._lock:
            return self._first_look is None and not self._damaged

    def looked(self) -> None:
        """The catch-up looked through the folder with this record.

        Written at the next flush even when nothing else changed, so that the
        next start catches up rather than looking for the first time again.
        """
        with self._lock:
            if self._first_look is None:
                self._first_look = _utc_now()
                self._dirty = True

    def seed(self, path: str, stat: os.stat_result) -> bool:
        """Record a file the first look found as there already, not to send.

        :return: False, and nothing recorded, for a file the agent is handling
            (its upload must not be forgotten) or one the record holds already
        """
        key = _key(path)
        with self._lock:
            if key in self._pending or any(key in self._done[n] for n in _DONE):
                return False
            self._done["seeded"][key] = {
                "path": path,
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
                "at": _utc_now(),
            }
            self._dirty = True
            return True

    def previous_pending(self) -> list[str]:
        """The files the agent had not finished with when it last stopped."""
        with self._lock:
            return list(self._previous)

    def add_pending(self, path: str) -> bool:
        """Note a file the agent has begun to handle.

        :return: False when it was being handled already, so that it is not
            queued a second time
        """
        key = _key(path)
        with self._lock:
            if key in self._pending:
                return False
            self._pending[key] = path
            self._dirty = True
            return True

    def is_pending(self, path: str) -> bool:
        """Whether the agent is handling the file, or had not finished with it."""
        with self._lock:
            return _key(path) in self._pending

    def discard(self, path: str) -> None:
        """The agent is done with a file it neither uploaded nor set aside."""
        with self._lock:
            if self._pending.pop(_key(path), None) is not None:
                self._dirty = True

    def uploaded(self, path: str, stat: os.stat_result | None) -> None:
        """The server accepted the file, which was as ``stat`` describes it."""
        self._done_with("uploaded", path, stat)

    def set_aside(self, path: str, stat: os.stat_result | None) -> None:
        """The file was given up on and copied to ``failed_uploads``."""
        self._done_with("set_aside", path, stat)

    def _done_with(self, name: str, path: str, stat: os.stat_result | None) -> None:
        key = _key(path)
        with self._lock:
            self._pending.pop(key, None)
            for other in _DONE:
                self._done[other].pop(key, None)
            if stat is not None:
                self._done[name][key] = {
                    "path": path,
                    "size": stat.st_size,
                    "mtime_ns": stat.st_mtime_ns,
                    "at": _utc_now(),
                }
            self._dirty = True

    def knows(self, path: str, stat: os.stat_result) -> bool:
        """Whether the file was uploaded, set aside or seeded as it is now.

        The same size and modification time as when it was: a file written
        again since, in place, is a file to upload again.
        """
        key = _key(path)
        with self._lock:
            for name in _DONE:
                entry = self._done[name].get(key)
                if (
                    entry is not None
                    and entry["size"] == stat.st_size
                    and entry["mtime_ns"] == stat.st_mtime_ns
                ):
                    return True
        return False

    def flush(self) -> None:
        """Write the record, if it changed since it was last written.

        A write that fails is said once in the log, and tried again at the
        next flush; the record stays in memory meanwhile.
        """
        if self.path is None:
            return
        # One flush at a time: the upload loop's and the stop's can overlap
        # when a stop gives up waiting, and the older document written second
        # would undo the newer one.
        with self._flushing:
            self._flush()

    def _flush(self) -> None:
        """Write the record if it changed; under ``_flushing``."""
        with self._lock:
            if not self._dirty:
                return
            self._prune()
            document = {
                **self._other,
                "version": STATE_VERSION,
                **{name: list(self._done[name].values()) for name in _DONE},
                "pending": list(self._pending.values()),
            }
            if self._first_look is not None:
                document["first_look"] = self._first_look
            self._dirty = False
        try:
            self._write(document)
        except OSError as e:
            with self._lock:
                self._dirty = True
                said, self._write_failed = self._write_failed, True
            if not said:
                self.logger.warning(
                    f"Could not write the upload record {self.path}: {e}. The "
                    "agent keeps trying; until it can, a restart may send "
                    "files again or miss ones it had queued."
                )
            return
        with self._lock:
            said, self._write_failed = self._write_failed, False
        if said:
            self.logger.info(f"The upload record {self.path} is written again.")

    def _prune(self) -> None:
        """Drop the entries older than the catch-up looks. Under the lock.

        With the catch-up off (an age of 0) that is every one of them.
        """
        oldest = time.time() - self.max_age
        for name in _DONE:
            entries = self._done[name]
            for key in [
                key
                for key, entry in entries.items()
                if (_epoch(entry.get("at")) or 0) < oldest
            ]:
                del entries[key]

    def _write(self, document: dict) -> None:
        """Write the document beside the state file, then move it into place."""
        directory = os.path.dirname(os.path.abspath(self.path)) or "."
        os.makedirs(directory, exist_ok=True)
        handle, temp_path = tempfile.mkstemp(
            dir=directory, prefix=".state.", suffix=".json.tmp"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(document, file, indent=1)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            for attempt in range(_REPLACE_ATTEMPTS):
                try:
                    os.replace(temp_path, self.path)
                    break
                except PermissionError:
                    if attempt == _REPLACE_ATTEMPTS - 1:
                        raise
                    time.sleep(_REPLACE_RETRY_DELAY_S)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)
            raise
