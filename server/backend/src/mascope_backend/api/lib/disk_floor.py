"""
The free-disk floor the server keeps under what it writes into ``temp/``.

``temp/`` holds the resumable uploads' spool (``temp/tus/``) and every user's
downloads, so whatever fills it stops the instruments' uploads too. Two
writers can each be large: an upload, bounded per transfer but not in number,
and a bundle of raw files zipped for a download. Each is admitted only when
the space it needs leaves `[backend] tus_min_free_disk_gb` free on the
filesystem it writes to.

An upload is also held to what the uploads before it were promised. Each
declares its size when it is created and sends its bytes later, so the free
space alone says nothing of the bytes still to come: the caller passes them as
``claimed`` and they count as taken. What is left is a race between backend
workers, which share no lock: each can admit one upload before it sees the
other's. That is at most one upload per worker beyond the floor, and every
later creation counts them all.

A zip is checked against the free space as it is: no claims are counted,
neither the uploads' nor another zip's. It holds a whole batch's raw files,
which can be larger than the floor, and several zips started together each
read the free space before any of them has grown: they all pass, and between
them they can take ``temp/`` below the floor, or fill it. That race is
accepted here; what would bound it is one stored zip per account at a time,
which is not done. The floor stops a zip that alone would cross it, and the
download rate limit bounds how often an account can ask.

An mzML export is the third writer, and its size is not known before it is
written: it depends on the scans each file holds and the window asked for. It
is not estimated. The export checks the floor with nothing needed before each
file and again as it writes, and stops, removing what it wrote, once the free
space is below the floor; the download budget bounds how often an account can
start one. The reader's own copy of a file is written in one call, between
two checks. Exports running together can each be inside that call at once, so
the free space can go below the floor by one such copy for each export
running at the time before they stop. That is accepted here, as the zips'
race is.

A floor of 0 turns the check off, and free space that cannot be read never
refuses: an unreadable filesystem is a reason to stop guarding, not a reason
to stop working - the same rule the CLI's update guard applies before an
update.
"""

import shutil
from dataclasses import dataclass

from mascope_backend.runtime import runtime


_GB = 1024**3


def min_free_bytes() -> int:
    """
    The free space, in bytes, an admitted write must leave behind.

    :return: `[backend] tus_min_free_disk_gb` in bytes; 0 when the check is
        off.
    """
    return runtime.config.tus_min_free_disk_gb * _GB


def free_disk_bytes(path: str) -> int | None:
    """
    Free bytes on the filesystem that holds ``path``.

    :param path: A file or directory on the filesystem to measure.
    :return: The free bytes, or ``None`` when they cannot be read (logged).
    """
    try:
        return shutil.disk_usage(path).free
    except OSError as error:
        runtime.logger.warning(f"Could not measure free disk space at {path}: {error}")
        return None


@dataclass(frozen=True)
class DiskShortfall:
    """A write the floor refuses: the space free, claimed, needed and to keep."""

    #: Free bytes on the filesystem.
    free: int
    #: Bytes the write needs.
    needed: int
    #: Bytes that must stay free (:func:`min_free_bytes`).
    floor: int
    #: Bytes that writes already admitted have yet to take. Can exceed ``free``:
    #: a write checked against the free space alone may have taken it since.
    claimed: int = 0

    def _free_space(self) -> str:
        """The free space, and how much is held for uploads, if any is."""
        free = f"{self.free / _GB:.1f} GB free"
        if self.claimed:
            free += f" ({self.claimed / _GB:.1f} GB held for uploads in progress)"
        return free

    def message(self, what: str) -> str:
        """
        The refusal as the user reads it.

        :param what: What was refused, as in "this upload" without the
            "this": ``"upload"``, ``"download"``.
        :return: How much is free and already claimed, how much the write
            needs and how much must stay free, and that it can be tried again
            once space is freed. A write of no known size, checked as it goes
            (an mzML export), is not said to need anything.
        """
        needs = (
            f"the {what} needs {self.needed / _GB:.1f} GB and " if self.needed else ""
        )
        return (
            f"Not enough free disk space for this {what}: "
            f"{self._free_space()}, {needs}"
            f"{self.floor / _GB:.1f} GB must remain free. "
            "Retry once space has been freed."
        )

    def log_line(self, what: str, path: str) -> str:
        """
        The refusal as the server logs it.

        :param what: What was refused (see :meth:`message`); for a write of
            no known size, with its article: ``"an mzML export"``.
        :param path: Where the free space was read.
        :return: The warning to log.
        """
        refused = f"a {self.needed / _GB:.1f} GB {what}" if self.needed else what
        return (
            f"Refusing {refused}: only "
            f"{self._free_space()} at {path}, "
            f"{self.floor / _GB:.1f} GB must stay free"
        )

    def details(self) -> dict:
        """
        The three sizes in bytes, for a notification's payload.

        :return: ``free_bytes``, ``needed_bytes`` and ``min_free_bytes``.
        """
        return {
            "free_bytes": self.free,
            "needed_bytes": self.needed,
            "min_free_bytes": self.floor,
        }


def disk_shortfall(path: str, needed: int, claimed: int = 0) -> DiskShortfall | None:
    """
    Whether writing ``needed`` bytes at ``path`` would go below the floor.

    :param path: A file or directory on the filesystem the write goes to.
    :param needed: The bytes the write takes.
    :param claimed: Bytes that writes already admitted there have yet to take.
        Read them before calling: a byte that lands in between is then counted
        twice rather than not at all.
    :return: ``None`` when the write may go ahead: it leaves the floor free,
        the floor is 0, or the free space cannot be read. Otherwise the
        sizes.
    """
    floor = min_free_bytes()
    if floor <= 0:
        return None
    free = free_disk_bytes(path)
    if free is None:
        return None
    if free - claimed - needed >= floor:
        return None
    return DiskShortfall(free=free, needed=needed, floor=floor, claimed=claimed)
