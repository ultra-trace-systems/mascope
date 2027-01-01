"""The catch-up at start: the files that arrived while the agent was stopped.

The watcher learns of a file only from the event its arrival raises, so a
file written while the agent was not running - through a reboot of the
instrument PC, an update, a crash - raises none the agent hears. At start,
once the credential has been checked, the agent queues:

1. every file its record says it had not finished with when it stopped (the
   record's ``pending``, :mod:`mascope_file_agent.state`) that is still
   there, in the order it had them;
2. then the files in the watched folder (and its subfolders, when they are
   watched) that the watcher would report, that arrived at most
   ``catch_up_days`` ago, and that the record does not hold as uploaded or
   set aside with the same size and modification time: at most
   ``catch_up_files`` of them, the newest, queued oldest first.

Each is waited on to be complete, as a new file is, and then goes to the
uploader.

The first look with a record (:attr:`UploadRecord.first_look_due
<mascope_file_agent.state.UploadRecord.first_look_due>`) queues none of the
files it finds: it records them as there already, all of them whatever
``catch_up_files`` says, but for those the agent is handling, and the next
start catches up from there. A record that has never looked cannot tell a
file that arrived while the agent was stopped from one it uploaded before it
kept a record: on a new PC, with the state file deleted, at the first start
after the upgrade that brought the record in. Sending them would send up to
a week of files the server holds, each refused only after its whole upload.
What arrived while the agent was stopped before that start is not sent,
which is how the agent behaved before it kept a record: Raw files in the app
uploads them. A first look a stop cuts short records nothing and does not
count, so that the next start looks for the first time again; one that runs
out of time records what it found, and a later start may send a file it did
not reach.

A file the record does not know but the server holds, as one uploaded from
another machine, or every file at a start whose state file could not be
read, is sent, and the server refuses it as a file it holds.

The look is bounded, because an acquisition folder can hold years of files
on a network share: by the two settings, and by :data:`LOOK_TIME_BUDGET`,
after which the look stops with what it found so far. The watched folder is
looked at first, then its subfolders newest-named first, as the setup
wizard's look is (``wizard._folder_evidence``): acquisition folders are
commonly named by date. An ignored folder (``failed_uploads``) is not looked
inside.
"""

import os
import time
from typing import Callable


#: Seconds the look through the watched folder may take. It stops then, with
#: the files it found so far, and the log says so.
LOOK_TIME_BUDGET = 10.0

#: Seconds in a day.
DAY = 24 * 60 * 60


def _arrived(stat: os.stat_result) -> float:
    """When a file arrived in the folder, as well as the file system can say.

    The later of its modification time and its creation time (``st_birthtime``
    where there is one, else ``st_ctime``, which Windows gives as the creation
    time and POSIX as the time the file was last changed, renames included). A
    file copied in with its old modification time kept, as Windows Explorer
    keeps it, arrived when it was copied.
    """
    created = getattr(stat, "st_birthtime", None)
    if created is None:
        created = stat.st_ctime
    return max(stat.st_mtime, created)


def _under(root: str, path: str) -> bool:
    """Whether ``path`` is inside the folder ``root``."""
    root, path = (os.path.normcase(os.path.abspath(p)) for p in (root, path))
    try:
        return os.path.commonpath([root, path]) == root and path != root
    except ValueError:
        # On different drives.
        return False


def look(
    root: str,
    recursive: bool,
    matches: Callable[[str], bool],
    since: float,
    stop: Callable[[], bool],
    ignored_folders: tuple[str, ...] = (),
    budget: float | None = None,
) -> tuple[list[tuple[float, str, os.stat_result]], bool]:
    """The files under ``root`` that match and arrived after ``since``.

    :param root: The watched folder
    :type root: str
    :param recursive: Whether its subfolders are looked in too
    :type recursive: bool
    :param matches: Whether a file, by its path, is one to upload
    :type matches: Callable[[str], bool]
    :param since: Seconds since the epoch; a file that arrived before is left
    :type since: float
    :param stop: Asked between files: True ends the look at once
    :type stop: Callable[[], bool]
    :param ignored_folders: Names of folders not looked inside, wherever
        they are
    :type ignored_folders: tuple[str, ...]
    :param budget: Seconds the look may take; None for :data:`LOOK_TIME_BUDGET`
    :type budget: float | None
    :return: Each file found as (when it arrived, its path, its stat), and
        whether the look went through everything rather than stopping early
    :rtype: tuple[list[tuple[float, str, os.stat_result]], bool]
    """
    deadline = time.monotonic() + (LOOK_TIME_BUDGET if budget is None else budget)
    found = []
    folders = [root]
    while folders:
        folder = folders.pop(0)
        subfolders = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if stop() or time.monotonic() > deadline:
                        return found, False
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and entry.name not in ignored_folders:
                                subfolders.append(entry.path)
                            continue
                        if not entry.is_file() or not matches(entry.path):
                            continue
                        stat = entry.stat()
                    except OSError:
                        # Gone between the listing and the look, or not ours
                        # to read: no file to upload now.
                        continue
                    arrived = _arrived(stat)
                    if arrived >= since:
                        found.append((arrived, entry.path, stat))
        except OSError:
            continue
        folders.extend(sorted(subfolders, reverse=True))
    return found, True


def catch_up(
    record,
    watcher,
    hand_to: Callable[[str], None],
    days: float,
    limit: int,
    logger,
    stop: Callable[[], bool],
) -> int:
    """Queue what arrived while the agent was stopped; see the module.

    :param record: The agent's :class:`~mascope_file_agent.state.UploadRecord`
    :param watcher: The agent's
        :class:`~mascope_file_agent.watcher.FileSystemWatcher`, which waits on
        each file to be complete
    :param hand_to: Called with each complete file: the uploader's enqueue
    :type hand_to: Callable[[str], None]
    :param days: ``catch_up_days``; 0 for no look through the folder
    :type days: float
    :param limit: ``catch_up_files``; 0 for no look through the folder
    :type limit: int
    :param logger: Where the lines go
    :param stop: True once the agent is stopping
    :type stop: Callable[[], bool]
    :return: How many files were queued
    :rtype: int
    """
    left = []
    for path in record.previous_pending():
        if (
            os.path.isfile(path)
            and _under(watcher.path, path)
            and watcher.matches(path)
        ):
            left.append(path)
        else:
            # Moved away or deleted while the agent was stopped, or no file
            # to upload now that the settings changed.
            record.discard(path)
    for path in left:
        watcher.check(path, hand_to)

    arrived = []
    skipped = 0
    complete = True
    if days > 0 and limit > 0:
        found, complete = look(
            watcher.path,
            watcher.recursive,
            watcher.matches,
            time.time() - days * DAY,
            stop,
            watcher.ignored_folders,
        )
        if record.first_look_due:
            return _first_look(record, found, complete, days, len(left), logger, stop)
        new = [
            (when, path)
            for when, path, stat in found
            if not record.is_pending(path) and not record.knows(path, stat)
        ]
        new.sort(reverse=True)
        skipped = max(0, len(new) - limit)
        for _, path in sorted(new[:limit]):
            # False when the watcher has seen it arrive since it started,
            # and has it in hand already.
            if record.add_pending(path):
                watcher.check(path, hand_to)
                arrived.append(path)

    queued = len(left) + len(arrived)
    logger.info(
        f"Catch-up at start: queued {queued} file{'' if queued == 1 else 's'} "
        f"to upload: {len(left)} the agent had not finished with when it "
        f"stopped, and {len(arrived)} that arrived in the watched folder while "
        "it was stopped."
    )
    if skipped:
        logger.warning(
            f"Catch-up at start: {skipped} more file{'' if skipped == 1 else 's'} "
            "arrived while the agent was stopped than 'catch_up_files' "
            f"({limit}) allows, and {'was' if skipped == 1 else 'were'} not "
            "queued: the newest were. To upload the rest, raise the setting and "
            "restart the agent, or upload them in Raw files."
        )
    if not complete and not stop():
        logger.warning(
            "Catch-up at start: the look through the watched folder stopped "
            f"after {LOOK_TIME_BUDGET:g} s, before it had been through every "
            "file. Files it did not reach were not queued: upload them in Raw "
            "files, or move them out of the watched folder and back in."
        )
    if days > 0 and limit > 0 and (complete or not stop()):
        # Only a start that found the file damaged has not looked before: the
        # next start catches up from this one.
        record.looked()
    return queued


def _first_look(record, found, complete, days, queued, logger, stop) -> int:
    """Record what the first look found, and send none of it; see the module.

    :return: How many files were queued: those the agent had not finished with
    """
    if not complete and stop():
        # Seconds into a first start: the next start looks for the first time
        # again, over the same files.
        return queued
    seeded = sum(record.seed(path, stat) for _, path, stat in found)
    record.looked()
    logger.info(
        f"Catch-up at start: queued {queued} file{'' if queued == 1 else 's'} "
        "the agent had not finished with when it stopped. The agent has no "
        "record yet of what it uploaded before, so the "
        f"{seeded} file{'' if seeded == 1 else 's'} in the watched folder "
        f"from the last {days:g} day{'' if days == 1 else 's'} "
        f"{'was' if seeded == 1 else 'were'} recorded as there already and "
        "not sent; upload any of them that the server lacks in Raw files. From "
        "the next start on, files that arrive while the agent is stopped are "
        "uploaded."
    )
    if not complete:
        logger.warning(
            "Catch-up at start: the look through the watched folder stopped "
            f"after {LOOK_TIME_BUDGET:g} s, before it had been through every "
            "file. Files it did not reach were not recorded, and a later start "
            "may send them; the server refuses those it holds."
        )
    return queued
