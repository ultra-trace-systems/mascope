"""Converting the ``.h5`` files of IoniTOF."""

import logging
from datetime import UTC, timedelta

import numpy as np

from mascope_backend.file_converter.base_processor import with_file_context
from mascope_backend.file_converter.errors import (
    EMPTY_ACQUISITION_MESSAGE,
    EmptyAcquisitionError,
)
from mascope_file.name import IONICON_H5
from mascope_ionicon.ionitof import (
    Acquisition,
    get_polarity_options,
    read_acquisition,
)
from mascope_ionicon.metadata import get_acquisition_params
from mascope_tofwerk.processor import TofProcessor
from mascope_tofwerk.tofwerk import NoScansRecordedError


_log = logging.getLogger(__name__)


class IoniconProcessor(TofProcessor):
    """Read and process the h5 files of IoniTOF, Ionicon's acquisition software.

    What a file says of its acquisition is read once
    (:func:`mascope_ionicon.ionitof.read_acquisition`), and every property
    answers from it. Nothing is fitted here but what
    :class:`~mascope_tofwerk.processor.TofProcessor` fits for any TOF: the mass
    calibration is the file's own.
    """

    @with_file_context
    def _read_acquisition(self) -> tuple[Acquisition, dict]:
        """Read what the file says of its acquisition, and the summary of it.

        The spectra need the first and not the second: a side table that is
        damaged, or of a type not seen before, costs the file its summary and
        never its conversion.
        """
        try:
            acquisition = read_acquisition(self.file_handle)
        except NoScansRecordedError as e:
            raise EmptyAcquisitionError(EMPTY_ACQUISITION_MESSAGE) from e
        try:
            params = get_acquisition_params(self.file_handle, acquisition)
        except Exception:
            _log.warning(
                "Could not read the PTR metadata of %s",
                self.file_to_process,
                exc_info=True,
            )
            params = {}
        return acquisition, params

    def _read_once(self) -> tuple[Acquisition, dict]:
        """What :meth:`_read_acquisition` gives for the file being processed."""
        cached = self._per_file_cache.get("ionitof")
        if cached is None:
            cached = self._per_file_cache["ionitof"] = self._read_acquisition()
        return cached

    @property
    def _acquisition(self) -> Acquisition:
        """What the reader says of the file being processed."""
        return self._read_once()[0]

    @property
    def source_format(self) -> str:
        """The format the file is read in again once it is stored: IoniTOF's

        :return: Source format
        :rtype: str
        """
        return IONICON_H5

    @property
    def acquisition_params(self) -> dict:
        """What the file says of its acquisition and its PTR reaction
        (:func:`mascope_ionicon.metadata.get_acquisition_params`)

        :return: Summary of the acquisition, or {} when it cannot be read
        :rtype: dict
        """
        return self._read_once()[1]

    def _read_recorded_scan_times(self) -> np.ndarray:
        """The time of each recorded cycle [s] from the first one's."""
        return self._acquisition.times

    @property
    def method_file(self) -> None:
        """None: an IoniTOF file names no method file."""
        return None

    @property
    def mz_calibration(self) -> dict:
        """The file-level mass calibration, as the acquisition made it

        :return: Mass calibration properties
        :rtype: dict
        """
        return self._acquisition.calibration.mz_calibration

    @property
    def range(self) -> list:
        """m/z range of the axis the file's spectra are read on

        :return: m/z range [first, last]
        :rtype: list
        """
        _, mz = self._acquisition.mz_axis()
        return [float(mz[0]), float(mz[-1])]

    @property
    def polarity(self) -> str:
        """Polarity of the sample file: a PTR instrument's is positive.

        :return: '+'
        :rtype: str
        """
        return get_polarity_options(self.file_to_process)

    @property
    def sample_interval(self) -> float:
        """Sample interval in nanoseconds: the width of a time bin

        Peak areas are integrated over it. Without one they would be integrated
        over m/z instead, a number no other TOF file's areas compare with, so a
        file that does not say is refused.

        :return: Sample interval [ns]
        :rtype: float
        :raises ValueError: When the file gives its time bins no width.
        """
        width_ps = self._acquisition.timebin_width_ps
        if width_ps is None or width_ps <= 0:
            raise ValueError(
                "The IoniTOF file does not say how wide its time bins are: its "
                "'Timebin width (ps)' is missing or not a width."
            )
        return width_ps / 1000.0  # [ps]->[ns]

    @property
    def single_ion_signal(self) -> float:
        """1: the spectra are ion counts, with no detector signal to divide by.

        :return: Single ion signal
        :rtype: float
        """
        return 1.0

    @property
    def timestamp(self) -> str:
        """Timestamp of the first recorded cycle in isoformat, local timezone

        :return: Timestamp
        :rtype: str
        """
        local = self._acquisition.start.astimezone(UTC) + timedelta(
            seconds=self.utc_offset
        )
        # Omit microseconds
        return local.replace(microsecond=0, tzinfo=None).isoformat()

    def _resolve_utc_offset(self) -> tuple[float, str]:
        """Resolve the UTC offset, preferring what the file itself declares.

        Order: the file's UTC_Offset ("file"); else what is known beside the
        file (:meth:`_offset_outside_the_file`).

        :return: UTC offset [s] and its source ("file", "agent", "browser"
            or "guess")
        :rtype: tuple[float, str]
        """
        acquisition = self._acquisition
        if acquisition.utc_offset_s is not None:
            return acquisition.utc_offset_s, "file"
        return self._offset_outside_the_file(acquisition.start)

    @property
    def utc_offset(self) -> float:
        """UTC offset in seconds applied to the local timestamp

        :return: UTC offset in seconds
        :rtype: float
        """
        return self._resolve_utc_offset()[0]

    @property
    def utc_offset_source(self) -> str:
        """What determined utc_offset: "file", "agent", "browser" or "guess"

        :return: Offset source
        :rtype: str
        """
        return self._resolve_utc_offset()[1]
