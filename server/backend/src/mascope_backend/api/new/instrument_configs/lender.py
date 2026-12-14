"""The file a TOF file may take its instrument function from (``borrow``)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, select

from mascope_backend.api.controllers.calibration.lib.tof_calibration_transfer import (
    LONGEST_FILE,
    centre_time,
)
from mascope_backend.api.models.calibration.config import calibration_config
from mascope_backend.api.new.instrument_configs.borrow import Lender, is_lendable
from mascope_backend.db import InstrumentFunction as InstrumentConfig
from mascope_backend.db import IonizationMode, SampleFile, SampleItem, async_session


async def find_lender(
    instrument: str,
    polarity: str | None,
    datetime_utc: datetime,
    length: float | None,
    window_s: float | None = None,
    exclude_sample_file_id: str | None = None,
) -> Lender | None:
    """The nearest file a TOF file may take its instrument function from.

    A file of the same instrument and polarity whose centre is nearest the
    file's (:func:`centre_time`), within the window, that

    - has a sample in an ionization mode with a calibration collection, and
    - has an instrument function fitted on its own spectrum: one with
      ``borrowed_from`` NULL, so a borrowed function is never lent on.

    Its m/z calibration is not asked about: files from before the TOF node
    fitted them have none. Two equally near are told apart by their ids, so
    the choice does not depend on the order they were read in. The file
    itself has no record yet when the converter asks; a caller over stored
    files leaves it out by its id.

    :param instrument: The instrument's name, as its files' records hold it.
    :param polarity: ``"+"`` or ``"-"``; any other finds none.
    :param datetime_utc: The file's start; a naive one is read as UTC.
    :param length: The file's length [s].
    :param window_s: How far apart the centres may be [s]; None for
        ``TOF_TRANSFER_WINDOW_S``.
    :param exclude_sample_file_id: A file never to lend: the file itself.
    :return: The lender, or None.
    """
    if polarity not in ("+", "-"):
        return None
    if window_s is None:
        window_s = float(calibration_config.TOF_TRANSFER_WINDOW_S)
    if datetime_utc.tzinfo is None:
        datetime_utc = datetime_utc.replace(tzinfo=timezone.utc)
    centre = centre_time(datetime_utc, length)
    window = timedelta(seconds=window_s)
    in_calibrated_mode = exists().where(
        SampleItem.sample_file_id == SampleFile.sample_file_id,
        IonizationMode.ionization_mode_id == SampleItem.ionization_mode_id,
        IonizationMode.calibration_collection_id.is_not(None),
    )
    stmt = (
        select(
            SampleFile.sample_file_id,
            SampleFile.datetime_utc,
            SampleFile.length,
        )
        .join(
            InstrumentConfig,
            InstrumentConfig.instrument_function_id
            == SampleFile.instrument_function_id,
        )
        .where(
            SampleFile.instrument == instrument,
            SampleFile.polarity == polarity,
            SampleFile.instrument_type == "tof",
            SampleFile.datetime_utc >= centre - window - LONGEST_FILE,
            SampleFile.datetime_utc <= centre + window,
            InstrumentConfig.borrowed_from.is_(None),
            in_calibrated_mode,
        )
    )
    if exclude_sample_file_id is not None:
        stmt = stmt.where(SampleFile.sample_file_id != exclude_sample_file_id)
    async with async_session() as session:
        rows = (await session.execute(stmt)).all()
        gaps = {
            row.sample_file_id: (
                centre_time(row.datetime_utc, row.length) - centre
            ).total_seconds()
            for row in rows
        }
        near = sorted(
            (abs(gap), sample_file_id)
            for sample_file_id, gap in gaps.items()
            if abs(gap) <= window_s
        )
        # The functions are read only for the nearest, so that a day's rows
        # are not read for one; one that cannot be lent gives way to the next.
        for _, sample_file_id in near:
            row = (
                await session.execute(
                    select(
                        SampleFile.filename,
                        InstrumentConfig.instrument_function_id,
                        InstrumentConfig.peakshape,
                        InstrumentConfig.resolution_function,
                    )
                    .join(
                        InstrumentConfig,
                        InstrumentConfig.instrument_function_id
                        == SampleFile.instrument_function_id,
                    )
                    .where(SampleFile.sample_file_id == sample_file_id)
                )
            ).one_or_none()
            if row is None or not is_lendable(row.peakshape, row.resolution_function):
                continue
            return Lender(
                sample_file_id=sample_file_id,
                filename=row.filename,
                instrument_function_id=row.instrument_function_id,
                gap_s=gaps[sample_file_id],
                peakshape=row.peakshape,
                resolution_function=row.resolution_function,
            )
    return None
