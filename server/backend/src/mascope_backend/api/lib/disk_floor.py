"""
The free-disk floor the server keeps under what it writes into ``temp/``.

``temp/`` holds the resumable uploads' spool (``temp/tus/``) and every user's
downloads, so whatever fills it stops the instruments' uploads too. Two
writers can each be large: an upload, bounded per transfer but not in number,
and a bundle of raw files zipped for a download. Each is admitted only when
the space it needs leaves `[backend] tus_min_free_disk_gb` free on the
filesystem it writes to.

The floor is checked per admission, not held as a reservation: two writers
racing each other both see the same free space. A cross-worker reservation
ledger would need Redis. For uploads the race is small: one upload is capped
by `[backend] tus_max_upload_gb`, the floor is comfortably larger than that
by default, and free space falls as the writes land, so a sustained burst
starts being refused on its own. For zips that argument does not hold. A zip
holds a whole batch's raw files, which can be larger than the floor, and
several zips started together each read the free space before any of them
has grown: they all pass, and between them they can take ``temp/`` below the
floor, or fill it. That race is accepted here; what would bound it is one
stored zip per account at a time, which is not done. The floor stops a zip
that alone would cross it, and the download rate limit bounds how often an
account can ask. A floor of 0 turns the check off, and free space
that cannot be read never refuses: an unreadable filesystem is a reason to
stop guarding, not a reason to stop working - the same rule the CLI's update
guard applies before an update.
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
    """A write the floor refuses: the space free, needed and to keep."""

    #: Free bytes on the filesystem.
    free: int
    #: Bytes the write needs.
    needed: int
    #: Bytes that must stay free (:func:`min_free_bytes`).
    floor: int

    def message(self, what: str) -> str:
        """
        The refusal as the user reads it.

        :param what: What was refused, as in "this upload" without the
            "this": ``"upload"``, ``"download"``.
        :return: How much is free, how much the write needs and how much must
            stay free, and that it can be tried again once space is freed.
        """
        return (
            f"Not enough free disk space for this {what}: "
            f"{self.free / _GB:.1f} GB free, the {what} needs "
            f"{self.needed / _GB:.1f} GB and "
            f"{self.floor / _GB:.1f} GB must remain free. "
            "Retry once space has been freed."
        )

    def log_line(self, what: str, path: str) -> str:
        """
        The refusal as the server logs it.

        :param what: What was refused (see :meth:`message`).
        :param path: Where the free space was read.
        :return: The warning to log.
        """
        return (
            f"Refusing a {self.needed / _GB:.1f} GB {what}: only "
            f"{self.free / _GB:.1f} GB free at {path}, "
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


def disk_shortfall(path: str, needed: int) -> DiskShortfall | None:
    """
    Whether writing ``needed`` bytes at ``path`` would go below the floor.

    :param path: A file or directory on the filesystem the write goes to.
    :param needed: The bytes the write takes.
    :return: ``None`` when the write may go ahead: it leaves the floor free,
        the floor is 0, or the free space cannot be read. Otherwise the
        three sizes.
    """
    floor = min_free_bytes()
    if floor <= 0:
        return None
    free = free_disk_bytes(path)
    if free is None:
        return None
    if free - needed >= floor:
        return None
    return DiskShortfall(free=free, needed=needed, floor=floor)
