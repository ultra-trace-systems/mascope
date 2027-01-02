"""
Maintenance script to fix the exponent of a TOF instrument's mass curve, or
to take a fixed one back, and to show what each instrument's files were
calibrated with.

A TOF file's m/z axis is fitted as ``i = p1*sqrt(m) + p2`` on its calibrants,
and far above the heaviest one the axis is only as good as the square root.
On an instrument whose curve was measured as ``i = p1*m^p3 + p2``, with a
``p3`` off 0.5, it is tens of ppm out there, alike in every file. The
instrument's row can carry that ``p3`` (``instrument.tof_fixed_p3``): every
calibration of its files then holds it and fits p1 and p2, and each record
names the value (``quality.model.fixed_p3``).

- With nothing set, it lists every TOF instrument: its fixed p3, or the
  square root, and how many of its files were calibrated on which curve.
- ``TOF_CURVE_INSTRUMENT`` alone lists that instrument.
- With ``TOF_CURVE_P3`` too, it sets the value, or clears it with ``none``.

A value holds from the next file the instrument measures; nothing needs a
restart. The files it has already are not touched: they are due for
``recalibrate_tof``, which refits each from its stored peaks. Until then the
instrument's files lie on two curves, which agree at the calibrants and part
above them.

**The value comes from a measurement on that instrument**, over heavy ions of
known formula in many of its files. Instruments of one kind differ, so never
take it from another, nor from one file's three-parameter fit, whose p3
follows the noise of its few calibrants. The script refuses an instrument that
has registered no TOF file, and a value outside 0.499 to 0.501, which is a
mistyped one.

Usage:
    mascope prod db script run set_tof_mass_curve --skip-backup
    TOF_CURVE_INSTRUMENT=<name> TOF_CURVE_P3=<value> \\
        mascope prod db script run set_tof_mass_curve --skip-backup
    TOF_CURVE_INSTRUMENT=<name> TOF_CURVE_P3=none \\
        mascope prod db script run set_tof_mass_curve --skip-backup

It writes one value and logs the one it replaces, so it needs no backup.

Date: 2027-01-02
"""

import asyncio
import os
import sys
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import select, text

from mascope_backend.api.new.instruments.mass_curve import TOF_FIXED_P3_BOUNDS
from mascope_backend.db import Instrument, async_session, configure_database_engine
from mascope_backend.runtime import runtime


#: What ``TOF_CURVE_P3`` says to clear the value.
CLEAR = "none"

#: One instrument's TOF files by what their records say of the curve: the
#: status, the Tofwerk mode, the exponent the file's own fit held, and the
#: one the fit it was transferred from held.
_FILES_SQL = """
    SELECT status, mode, held, lent, count(*) AS files
    FROM (
        SELECT mz_calibration #>> '{status}' AS status,
               mz_calibration #>> '{mode}' AS mode,
               mz_calibration #>> '{quality,model,fixed_p3}' AS held,
               mz_calibration #>> '{transfer,sources,0,fixed_p3}' AS lent
        FROM sample_file
        WHERE instrument = :name AND instrument_type = 'tof'
    ) AS record
    GROUP BY status, mode, held, lent
"""


class Refused(ValueError):
    """A request that is not carried out: nothing was written."""


@dataclass(frozen=True)
class Config:
    instrument: str | None
    #: Whether a value is to be written, and which: None clears it.
    write: bool
    p3: float | None


def read_config() -> Config:
    """The run's settings, from the environment.

    :raises Refused: On a value without an instrument, and on one that is
        neither a number within :data:`TOF_FIXED_P3_BOUNDS` nor ``none``.
    """
    instrument = (os.environ.get("TOF_CURVE_INSTRUMENT") or "").strip() or None
    raw = (os.environ.get("TOF_CURVE_P3") or "").strip()
    if not raw:
        return Config(instrument=instrument, write=False, p3=None)
    if instrument is None:
        raise Refused("TOF_CURVE_P3 needs an instrument: set TOF_CURVE_INSTRUMENT.")
    if raw.lower() == CLEAR:
        return Config(instrument=instrument, write=True, p3=None)
    try:
        p3 = float(raw)
    except ValueError:
        raise Refused(
            f"TOF_CURVE_P3={raw!r} is not a number. To clear the value, "
            f"set it to '{CLEAR}'."
        ) from None
    low, high = TOF_FIXED_P3_BOUNDS
    if not low <= p3 <= high:
        raise Refused(
            f"TOF_CURVE_P3={raw!r} is not between {low} and {high}: a TOF's "
            "exponent is within a few hundred-thousandths of 0.5."
        )
    return Config(instrument=instrument, write=True, p3=p3)


def curve_name(p3: float | None) -> str:
    """The curve an instrument's files are calibrated on, as the log says it."""
    return "the square root (no fixed p3)" if p3 is None else f"p3 fixed at {p3}"


async def set_p3(name: str, p3: float | None) -> float | None:
    """Write the instrument's value.

    :param name: The instrument, as its files name it.
    :param p3: The value; None to clear it.
    :return: The value it had.
    :raises Refused: For a name no instrument has, or one that has registered
        no TOF file.
    """
    async with async_session() as session:
        instrument = (
            await session.execute(
                select(Instrument).where(Instrument.name == name).with_for_update()
            )
        ).scalar_one_or_none()
        if instrument is None:
            raise Refused(
                f"No instrument is called '{name}'. The name is the first part of "
                "its files' names, in their spelling."
            )
        if instrument.instrument_type != "tof":
            raise Refused(f"'{name}' has registered no TOF file.")
        before = instrument.tof_fixed_p3
        instrument.tof_fixed_p3 = p3
        await session.commit()
    return before


async def tof_instruments(name: str | None) -> list[tuple[str, float | None]]:
    """Each TOF instrument's name and fixed p3, or only the one named."""
    query = (
        select(Instrument.name, Instrument.tof_fixed_p3)
        .where(Instrument.instrument_type == "tof")
        .order_by(Instrument.name)
    )
    if name is not None:
        query = query.where(Instrument.name == name)
    async with async_session() as session:
        return [tuple(row) for row in (await session.execute(query)).all()]


def calibrated_with(
    status: str | None, mode: str | None, held: str | None, lent: str | None
) -> str:
    """What a file's record says it was calibrated with.

    :param status: The record's ``status``; None on one from before a record
        had any, and on a file without a record.
    :param mode: Its Tofwerk mode.
    :param held: The exponent its own fit held.
    :param lent: The exponent the fit it was transferred from held.
    """
    if status == "transferred":
        return f"transferred, {curve_name(float(lent) if lent else None)}"
    if status not in ("ok", "poor", None):
        return "not calibrated"
    if held:
        return curve_name(float(held))
    return {"0": "the square root", "2": "a p3 fitted to the file"}.get(
        mode or "", "not calibrated"
    )


async def file_curves(name: str) -> Counter:
    """How many of the instrument's TOF files were calibrated on each curve."""
    async with async_session() as session:
        rows = (await session.execute(text(_FILES_SQL), {"name": name})).all()
    counts = Counter()
    for row in rows:
        counts[calibrated_with(row.status, row.mode, row.held, row.lent)] += row.files
    return counts


async def show(name: str | None) -> None:
    """Log each TOF instrument's curve, and what its files were calibrated
    with."""
    instruments = await tof_instruments(name)
    if not instruments:
        runtime.logger.info(
            "No TOF instrument has registered a file."
            if name is None
            else f"No TOF instrument is called '{name}'."
        )
    for instrument, p3 in instruments:
        runtime.logger.info(f"{instrument}: {curve_name(p3)}")
        for what, files in (await file_curves(instrument)).most_common():
            runtime.logger.info(f"  {files} file(s): {what}")


async def run() -> None:
    config = read_config()
    await configure_database_engine()
    if config.write:
        before = await set_p3(config.instrument, config.p3)
        if before == config.p3:
            runtime.logger.info(
                f"{config.instrument} has it already: {curve_name(before)}."
            )
        else:
            runtime.logger.info(
                f"{config.instrument}: {curve_name(before)} -> "
                f"{curve_name(config.p3)}. It holds from the next file on. The "
                "files calibrated before are due for recalibrate_tof."
            )
    await show(config.instrument)


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except Refused as refused:
        # A refusal, not a failure: nothing was written
        runtime.logger.error(str(refused))
        sys.exit(1)
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
