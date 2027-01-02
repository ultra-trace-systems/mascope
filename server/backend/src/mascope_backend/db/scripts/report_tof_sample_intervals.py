"""
Maintenance script to report the sample interval of the stored TOF files, per
instrument.

A TOF peak's area is its spectrum summed over its samples, times the file's
sample interval in ns (``calculate_peak_area`` in ``mascope_signal.fitting``).
Whether an intensity threshold set on such areas can be rescaled exactly to
one without the interval depends on whether every file it meets has the same
one. This report says what the files have.

It reads ``sample_interval`` from each TOF file's ``.props``, as the peak
detector does, and counts per instrument, apart from one another:

- each distinct value recorded, in ns, with the files at it. Values are
  compared and printed in full: two that differ in the last digit are two;
- the files with no such property, whose areas were integrated with the
  detector's default (``DEFAULT_SAMPLE_INTERVAL_NS``);
- the files that record it as null, whose areas were integrated in m/z, which
  no interval converts. The detector treats a recorded 0 the same way; the
  report lists that as the value 0.0;
- the files it could not read, by the exception's type: no ``.props``, one
  that is not JSON, or an interval that is not a finite number.

**It names nothing.** An instrument is a letter, in the order its first file
was acquired, and the report prints no file, site or path, so its lines can be
passed on as they are. The lines the runner logs before it are not part of it,
and name the database.

**It writes nothing.** It says so to the runner with ``WRITES_NOTHING``, so no
``pg_dump`` is taken before it.

Usage:
    mascope dev db script run report_tof_sample_intervals
    mascope prod db script run report_tof_sample_intervals

Date: 2027-01-02
"""

import asyncio
import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select

import mascope_file.io as m_io
from mascope_backend.db import (
    SampleFile,
    async_session,
    configure_database_engine,
)
from mascope_backend.runtime import runtime
from mascope_signal.peak import DEFAULT_SAMPLE_INTERVAL_NS


#: Read by ``mascope dev|prod db script run``, which then takes no pre-script
#: backup (``mascope_cli.pg.script_writes_nothing``). It is a promise about
#: this module: nothing here opens a write session, and all it touches
#: outside the database is reading each file's ``.props``.
WRITES_NOTHING = True


@dataclass
class Intervals:
    """What one instrument's files record as their sample interval."""

    #: Files at each recorded value, in ns.
    recorded: Counter = field(default_factory=Counter)
    #: Files without the property.
    absent: int = 0
    #: Files that record it as null.
    null: int = 0
    #: Files that could not be read, by the exception's type.
    unreadable: Counter = field(default_factory=Counter)

    @property
    def files(self) -> int:
        """Every file counted."""
        return self.recorded.total() + self.absent + self.null + self.unreadable.total()


def letter(index: int) -> str:
    """The name of the instrument met at this place: A to Z, then AA, AB."""
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(ord("A") + rest) + name
    return name


def count_file(filename: str, intervals: Intervals) -> None:
    """Count one file under what its ``.props`` records.

    :param filename: The file's name, as its database row has it.
    :param intervals: The counts of its instrument, added to.
    """
    try:
        props = m_io.read_props(filename)
        if "sample_interval" not in props:
            intervals.absent += 1
        elif props["sample_interval"] is None:
            intervals.null += 1
        else:
            value = float(props["sample_interval"])
            if not math.isfinite(value):
                raise ValueError("The sample interval is not a finite number")
            intervals.recorded[value] += 1
    except Exception as error:  # noqa: BLE001 - one file's failure
        # The type alone: the message names the file's path
        intervals.unreadable[type(error).__name__] += 1


def count_intervals(files: Iterable[tuple[str, str]]) -> dict[str, Intervals]:
    """Count files per instrument.

    :param files: Each file's instrument and filename.
    :return: The counts by the instrument's letter, in the order met.
    """
    by_instrument: dict[str, Intervals] = {}
    for instrument, filename in files:
        count_file(filename, by_instrument.setdefault(instrument, Intervals()))
    return {
        letter(index): intervals
        for index, intervals in enumerate(by_instrument.values())
    }


async def select_tof_files() -> list[tuple[str, str]]:
    """Every TOF file's instrument and filename, oldest acquisition first."""
    async with async_session() as session:
        result = await session.execute(
            select(SampleFile.instrument, SampleFile.filename)
            .where(SampleFile.instrument_type == "tof")
            .order_by(SampleFile.datetime_utc, SampleFile.filename)
        )
        return [(instrument, filename) for instrument, filename in result]


def log_report(report: dict[str, Intervals]) -> None:
    """Say what each instrument's files record."""
    log = runtime.logger.info
    total = sum(intervals.files for intervals in report.values())
    log(
        f"TOF sample intervals: {total} TOF file(s) of {len(report)} instrument(s). "
        "Nothing is written."
    )
    for name, intervals in report.items():
        log(f"Instrument {name}: {intervals.files} file(s)")
        for value, files in sorted(intervals.recorded.items()):
            log(f"    recorded {value!r} ns: {files} file(s)")
        log(
            f"    not recorded (default of {DEFAULT_SAMPLE_INTERVAL_NS} ns used): "
            f"{intervals.absent} file(s)"
        )
        log(f"    recorded as null (area integrated in m/z): {intervals.null} file(s)")
        kinds = ", ".join(
            f"{files} {kind}" for kind, files in intervals.unreadable.most_common()
        )
        log(
            f"    could not be read: {intervals.unreadable.total()} file(s)"
            + (f" ({kinds})" if kinds else "")
        )


async def run() -> None:
    """Initialise the database, count the files and log the report."""
    await configure_database_engine()
    log_report(count_intervals(await select_tof_files()))


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
