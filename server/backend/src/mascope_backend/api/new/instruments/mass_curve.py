"""The fixed exponent of a TOF instrument's mass curve.

A TOF file's axis is fitted as ``i = p1 * sqrt(m) + p2``. On an instrument
whose curve was measured to be ``i = p1 * m**p3 + p2`` with a ``p3`` off one
half, that leaves tens of ppm far above the calibrants, where no calibrant
shows it. Its row can hold that ``p3`` (``instrument.tof_fixed_p3``), and every
calibration of its files then fits ``p1`` and ``p2`` with it held.

The value is read here wherever a fit's parameters are made - the calibration
of a sample, the TOF re-calibration and the calibration audit - and handed on
in them (``CalibrationFitParams.fixed_p3``), so the fit itself reads no
instrument. An operator sets it with the script ``set_tof_mass_curve``.
"""

from sqlalchemy import select

import mascope_file.name as m_name
from mascope_backend.db import Instrument, async_session


#: The values an instrument's exponent may be set to. One half is an ideal
#: TOF; the ones measured are within 0.00004 of it, and 0.001 from it bends
#: the axis by hundreds of ppm between two calibrants. The bounds are for a
#: mistyped value, not for judging a measured one.
TOF_FIXED_P3_BOUNDS = (0.499, 0.501)


async def instrument_fixed_p3(filename: str) -> float | None:
    """The exponent a file's calibration holds: its instrument's.

    :param filename: The file's name, whose first segment is the instrument's
        as its row spells it.
    :return: The instrument's ``tof_fixed_p3``; None for an instrument
        without one, or without a row, whose TOF files take the square-root
        model. Only a TOF is ever given one.
    """
    async with async_session() as session:
        return (
            await session.execute(
                select(Instrument.tof_fixed_p3).where(
                    Instrument.name == m_name.get_instrument_name(filename)
                )
            )
        ).scalar_one_or_none()
