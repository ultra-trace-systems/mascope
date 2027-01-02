# -*- coding: utf-8 -*-
from abc import abstractmethod
from datetime import datetime, timedelta, timezone

import numpy as np
from scipy.signal import find_peaks

import mascope_signal.compute as m_compute
from mascope_backend.api.new.instrument_configs.schemas import (
    InstrumentConfigFitParams,
    PeakShape,
)
from mascope_backend.api.new.instrument_configs.service import fit_instrument_functions
from mascope_backend.file_converter.base_processor import (
    BaseFileProcessor,
    SampleFileProps,
    with_file_context,
)
from mascope_backend.file_converter.errors import (
    EMPTY_ACQUISITION_MESSAGE,
    SINGLE_SCAN_MESSAGE,
    UNUSABLE_SCAN_TIMES_MESSAGE,
    EmptyAcquisitionError,
)
from mascope_file.name import TOFWERK, TOFWERK_H5, timestamp_from_filename
from mascope_signal.noise import max_peak_snr
from mascope_tofwerk.tofwerk import (
    NoScansRecordedError,
    missing_from_file,
    open_h5_file,
    read_mz_calibration,
    recorded_scan_times,
)


def _mean_interval(recorded: np.ndarray) -> float:
    """
    Mean spacing between consecutive recorded scans.

    One definition, used both for the reported interval and for the term that
    extends the sample length past the start of its last scan, so the two can
    never come to disagree about what an interval is.

    :param recorded: Recorded scan start times, at least two long.
    :type recorded: numpy.ndarray
    :return: Mean measurement interval [s]
    :rtype: float
    """
    return float(np.mean(np.diff(recorded)))


# Threshold factor for determining blank measurements based on noise level
NOISE_THRESHOLD_FACTOR = 5
# Threshold for signal-to-noise ratio to classify a measurement as blank
BLANK_SNR_THRESHOLD = 10


class TofProcessor(BaseFileProcessor):
    """Process the ``.h5`` file of a TOF, whichever software wrote it.

    What does not depend on how the file is laid out is here, so that it is
    the same for every TOF. A subclass reads the files of one software
    (:class:`H5Processor` reads TofDaq's).
    """

    #: A TOF file whose own spectrum cannot carry its peak width and shape
    #: takes them from a neighbouring file of a mode with calibrants
    #: (``mascope_backend.api.new.instrument_configs.borrow``).
    borrows_instrument_functions = True

    def __init__(self, socket_client, file_queue, shutdown_event, peak_guard=None):
        super().__init__(
            socket_client=socket_client,
            file_queue=file_queue,
            shutdown_event=shutdown_event,
            peak_guard=peak_guard,
        )

    @property
    def file_extension(self) -> str:
        """Get the file extension for h5 files

        :return: File extension
        :rtype: str
        """
        return ".h5"

    @property
    def filename(self) -> str:
        """The stored file name: the on-disk stem, with the acquisition time
        put after the instrument segment when the stem does not carry one.

        The filestore files a sample under the date in its name, so the name
        has to carry the acquisition time. The Thermo processor always injects
        it; here it is injected only when missing, since TOF acquisition
        software usually stamps its files already and a second stamp would
        change every existing name.

        Settled once per file. The answer reaches the reader - and so can fail
        - while the filestore directory is already laid down under the earlier
        answer, and a name that changed under it would leave that directory
        orphaned and the retry hitting it. Cleared with the rest of the
        per-file cache as the next file is picked up.
        """
        cached = self._per_file_cache.get("filename")
        if cached is not None:
            return cached
        return self._per_file_cache.setdefault("filename", self._stored_filename())

    def _stored_filename(self) -> str:
        """Work out the stored name; see :attr:`filename`, which keeps it.

        :return: The name this file is stored under
        :rtype: str
        """
        stem = self._strip_filepath(self.file_to_process)
        try:
            timestamp_from_filename(stem)
            return stem
        except ValueError:
            pass
        try:
            stamp = datetime.fromisoformat(self.timestamp).strftime(
                "%Y.%m.%d-%Hh%Mm%Ss"
            )
        except Exception:  # noqa: BLE001  (the reader's own error types vary)
            # The time could not be read off the file. The name goes out as it
            # is, and the filestore step reports the missing time exactly as it
            # did before this injection existed - rather than a name lookup
            # failing on a file that has not been opened for anything else.
            return stem
        if "_" in stem:
            return stem.replace("_", f"_{stamp}_", 1)
        return f"{stem}_{stamp}"

    @property
    def scan_streams(self) -> list[dict]:
        """The file's scan streams: none recorded for TOF h5 files.

        A TOF acquisition is one stream: a single ion mode and one mass
        axis, with no per-scan filter to tell scans apart. The census exists
        for Orbitrap files, whose methods can alternate what they measure.

        :return: Empty list
        :rtype: list[dict]
        """
        return []

    @property
    def axis_fingerprint(self) -> dict:
        """The axis fingerprint: none for TOF h5 files.

        It reads the frequency bands of an Orbitrap's m/z axis, which a
        time-of-flight axis does not have.

        :return: Empty dict
        :rtype: dict
        """
        return {}

    @property
    def _is_blank_measurement(self) -> bool:
        """Determine if the file being processed is a blank/zero measurement

        This is determined by analyzing spikes/peaks in sum signal and comparing the
        maximum peak height to the noise level (signal to noise ratio).
        If the maximum peak to noise ratio is below a defined threshold,
        the measurement is classified as blank.

        The measurement comes from ``max_peak_snr``, shared with the
        ambient-spectrum detection in ``mascope_signal.instrument_func.fit``
        so the two cannot come to disagree about what the noise level is. It
        answers the two degenerate spectra specially - no peaks at all, and no
        measurable noise floor - and both are blank measurements here.

        Asked only of a file with no lender to borrow instrument functions
        from (``BaseFileProcessor._process_file``): one with a lender is a
        blank only if the detector finds no peak in it.
        """
        # Get the sum signal and find potential peaks
        sum_signal = m_compute.get_sum_signal(self.filename).values
        peak_indices, _ = find_peaks(sum_signal)
        peak_heights = sum_signal[peak_indices]

        max_signal_to_noise = max_peak_snr(peak_heights, NOISE_THRESHOLD_FACTOR)
        if max_signal_to_noise is None:
            # No noise floor to measure against - a single peak, or a saturated
            # signal whose peaks are all the same height. Nothing stands out
            # from the rest, so the measurement is blank. A signal with no
            # peaks at all is scored 0.0 instead and reaches the same answer
            # below; the shared measure is what keeps the empty array away from
            # the np.max() that used to raise on it here.
            return True

        # bool(), not the numpy bool the comparison yields: the property is
        # annotated bool and the other returns are real bools, so without it
        # the answer's type would depend on which branch produced it.
        return bool(max_signal_to_noise < BLANK_SNR_THRESHOLD)

    @abstractmethod
    def _read_recorded_scan_times(self) -> np.ndarray:
        """Read the start time [s] of every scan the file holds.

        :raises EmptyAcquisitionError: When the file holds no scan.
        """
        raise NotImplementedError

    def _recorded_scan_times(self) -> np.ndarray:
        """
        Recorded scan start times for the file being processed, refusing what
        cannot be measured.

        The reader decides which scans the file holds; this adds the two
        further conditions ingestion needs, because a sample is stored with an
        interval and a length and neither can be derived without them. Both are
        refusals rather than repairs: a fabricated time axis would be stored
        and believed.

        Cached: ``interval`` and ``length`` are separate schema fields, so the
        props collector asks for both and would otherwise open the h5 file
        twice and read its scan times twice for one answer. The cache is
        emptied as each file is picked up, so it cannot outlive the file it
        describes.

        :return: Recorded scan start times, at least two long and all finite
        :rtype: numpy.ndarray
        :raises EmptyAcquisitionError: When no measurable time axis was
            recorded.
        """
        recorded = self._per_file_cache.get("recorded_scan_times")
        if recorded is not None:
            return recorded
        recorded = self._read_recorded_scan_times()
        if recorded.size < 2:
            # One scan gives no inter-scan spacing to average; the mean of an
            # empty diff is NaN, which pydantic accepts, so it would be stored
            # as the sample's interval and length and only surface later, when
            # serializing the sample to JSON rejects a non-compliant float.
            raise EmptyAcquisitionError(SINGLE_SCAN_MESSAGE)
        if not np.isfinite(recorded).all():
            # The same NaN, reached the other way: an unwritten slot before the
            # last recorded scan rather than after it. The reader trims the
            # tail, so what is left here is a hole in the middle of the axis.
            raise EmptyAcquisitionError(UNUSABLE_SCAN_TIMES_MESSAGE)
        self._per_file_cache["recorded_scan_times"] = recorded
        return recorded

    @property
    def interval(self) -> float:
        """Mean measurement interval in seconds, i.e. length of one spectrum in the sample

        :return: Measurement interval [s]
        :rtype: float
        """
        return _mean_interval(self._recorded_scan_times())  # [s]

    @property
    def length(self) -> float:
        """Length of the sample file in seconds

        :return: Sample length [s]
        :rtype: float
        """
        recorded = self._recorded_scan_times()
        # Total length of the sample file is the difference between
        # starts of the first and the last scan + mean interval between scans
        return float(recorded[-1] - recorded[0]) + _mean_interval(recorded)  # [s]

    def _offset_outside_the_file(self, acquired_utc: datetime) -> tuple[float, str]:
        """The UTC offset of a file that does not declare one.

        Order: the zone the uploading agent reported for the instrument PC,
        evaluated at the acquisition instant ("agent"); else the zone of the
        browser a web upload came from ("browser"), a weaker hint, since that
        machine may stand anywhere; else the converter host's zone at that
        instant ("guess") - the legacy fallback, wrong whenever the instrument
        PC and the converter host disagree on timezone or DST.

        :param acquired_utc: The acquisition's start, as an aware datetime.
        :type acquired_utc: datetime
        :return: UTC offset [s] and its source ("agent", "browser" or "guess")
        :rtype: tuple[float, str]
        """
        zone, source = self._reported_timezone()
        if zone is not None:
            offset = acquired_utc.astimezone(zone).utcoffset()
            return offset.total_seconds(), source
        # astimezone() with no argument attaches the host's zone at that
        # instant; total_seconds() keeps west-of-UTC offsets negative.
        offset = acquired_utc.astimezone().utcoffset()
        return offset.total_seconds(), "guess"

    @staticmethod
    def _file_context_manager(file_path: str):
        """Context manager for h5 files

        :param file_path: Path to the h5 file
        :type file_path: str
        :return: Context manager for h5 file
        :rtype: context manager
        """
        return open_h5_file(file_path)

    def _process_instrument_config(
        self, sample_file_props: SampleFileProps
    ) -> tuple[any, any, any, any]:
        """Fit instrument functions"""
        dmz = 0.5
        fit_params = InstrumentConfigFitParams()
        (
            peakshape_numpy,
            resolution_function_partial,
            _,
        ) = fit_instrument_functions(
            sample_file_props.filename, r_sq_thres=fit_params.threshold, dmz=dmz
        )

        # Convert peakshape to lists to be serialized
        peakshape = PeakShape(
            x=peakshape_numpy["x"].tolist(), y=peakshape_numpy["y"].tolist()
        )

        # Get resolution function coefficients
        partial_coefficients = resolution_function_partial.keywords
        resolution_function = [partial_coefficients["a"], partial_coefficients["b"]]

        return (
            peakshape,
            resolution_function,
            peakshape_numpy,
            resolution_function_partial,
        )


class H5Processor(TofProcessor):
    """Read and process the h5 files of TOFWERK's TofDaq"""

    def _get_sample_file_props(self) -> SampleFileProps:
        """Extract the file's properties, saying what is missing where the file
        lacks what they are read from.

        :raises ValueError: When an attribute or a group is missing, with the
            name of every one that is.
        """
        try:
            return super()._get_sample_file_props()
        except KeyError as e:
            # h5py names the one it was asked for, in terms of its own
            missing = self._missing_from_file()
            if not missing:
                raise
            raise ValueError(
                "The file lacks what a TofDaq file is read by: "
                f"{', '.join(missing)}. A program that copied or repacked the "
                "file may have left them out; upload it as the acquisition "
                "software wrote it."
            ) from e

    @with_file_context
    def _missing_from_file(self) -> list[str]:
        """What the file lacks (:func:`~mascope_tofwerk.tofwerk.missing_from_file`)"""
        return missing_from_file(self.file_handle)

    @property
    def source_format(self) -> str:
        """The format the file is read in again once it is stored: TofDaq's

        :return: Source format
        :rtype: str
        """
        return TOFWERK_H5

    @property
    def vendor(self) -> str:
        """The instrument's maker: TOFWERK, whose software TofDaq is

        A file TofDaq wrote on another maker's instrument has a processor of
        its own (``mascope_ionicon.processor.TofDaqPtrProcessor``).

        :return: Vendor
        :rtype: str
        """
        return TOFWERK

    @property
    def acquisition_params(self) -> dict:
        """Acquisition parameters reported by the instrument.

        Not implemented for TofDaq h5 files yet, so reported as empty. The h5
        root attributes and the untouched ``Instrument Data`` group (voltages,
        pressures, temperatures) are the natural source when the Orbitrap
        capture has shown which parameters are worth modelling; there is no
        committed h5 fixture to develop it against today.

        :return: Empty dict
        :rtype: dict
        """
        return {}

    @with_file_context
    def _read_recorded_scan_times(self) -> np.ndarray:
        """
        Read the recorded scan times. The reader decides which scans the file
        holds.

        :return: Recorded scan start times
        :rtype: numpy.ndarray
        :raises EmptyAcquisitionError: When the file holds no scan.
        """
        try:
            return recorded_scan_times(self.file_handle["TimingData"]["BufTimes"])
        except NoScansRecordedError as e:
            raise EmptyAcquisitionError(EMPTY_ACQUISITION_MESSAGE) from e

    @property
    @with_file_context
    def method_file(self) -> str:
        """TofDaq Recorder configuration file name used in the acquisition.

        :return: Configuration file name
        :rtype: str
        """
        method_file = self.file_handle.attrs["Configuration File"]
        return (
            method_file.decode() if isinstance(method_file, bytes) else str(method_file)
        ).strip()

    @property
    @with_file_context
    def mz_calibration(self) -> dict:
        """Mass calibration properties

        :return: Mass calibration properties
        :rtype: dict
        """
        return read_mz_calibration(self.file_handle)

    @property
    @with_file_context
    def range(self) -> list:
        """m/z range of the sample file

        :return: m/z range [first, last]
        :rtype: list
        """
        mass_axis = self.file_handle["FullSpectra"]["MassAxis"]
        return [float(mass_axis[0]), float(mass_axis[-1])]

    @property
    @with_file_context
    def polarity(self) -> str:
        """Polarity option in the sample file.

        :return: '-' for negative, '+' for positive
        :rtype: str
        """
        ion_mode = self.file_handle.attrs["IonMode"]
        ion_mode_str = (
            ion_mode.decode() if isinstance(ion_mode, bytes) else str(ion_mode)
        )
        ion_mode_str = ion_mode_str.strip().lower()
        if ion_mode_str == "negative":
            return "-"
        elif ion_mode_str == "positive":
            return "+"

    @property
    @with_file_context
    def sample_interval(self) -> float:
        """Sample interval in nanoseconds

        :return: Sample interval [ns]
        :rtype: float
        """
        try:
            return float(
                self.file_handle["FullSpectra"].attrs["SampleInterval"][0] * 1e9
            )  # [s]->[ns]
        except IndexError:
            return float(self.file_handle["FullSpectra"].attrs["SampleInterval"] * 1e9)

    @property
    @with_file_context
    def single_ion_signal(self) -> float:
        """Single ion signal [mV*ns/ion]

        :return: Single ion signal [mV*ns/ion]
        :rtype: float
        """
        try:
            sis = float(self.file_handle["FullSpectra"].attrs["Single Ion Signal"][0])
        except IndexError:
            sis = float(self.file_handle["FullSpectra"].attrs["Single Ion Signal"])
        return sis

    @property
    @with_file_context
    def timestamp(self) -> str:
        """Timestamp in isoformat, local timezone

        :return: Timestamp
        :rtype: str
        """
        try:
            filetime = float(
                self.file_handle["TimingData"].attrs["AcquisitionTimeZero"][0]
            )
        except IndexError:
            filetime = float(
                self.file_handle["TimingData"].attrs["AcquisitionTimeZero"]
            )
        # Windows FILETIME ticks: 100-nanosecond intervals since 1601-01-01
        epoch = datetime(1601, 1, 1)
        python_datetime = epoch + timedelta(
            microseconds=filetime // 10, seconds=self.utc_offset
        )
        # Omit microseconds
        python_datetime = python_datetime.replace(microsecond=0)
        return python_datetime.isoformat()

    def _acquisition_instant_utc(self) -> datetime:
        """Acquisition start as an aware UTC instant.

        Requires an open file handle (call under ``with_file_context``).

        :return: Acquisition start in UTC
        :rtype: datetime
        """
        try:
            filetime = float(
                self.file_handle["TimingData"].attrs["AcquisitionTimeZero"][0]
            )
        except IndexError:
            filetime = float(
                self.file_handle["TimingData"].attrs["AcquisitionTimeZero"]
            )
        # Windows FILETIME ticks: 100-nanosecond intervals since 1601-01-01 UTC
        epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
        return epoch + timedelta(microseconds=filetime // 10)

    def _resolve_utc_offset(self) -> tuple[float, str]:
        """Resolve the UTC offset, preferring what the file itself declares.

        Order: the LocalTimeOffsetToUTC attribute the acquisition software
        wrote ("file"); else what is known beside the file
        (:meth:`_offset_outside_the_file`). Requires an open file handle.

        :return: UTC offset [s] and its source ("file", "agent", "browser"
            or "guess")
        :rtype: tuple[float, str]
        """
        try:
            try:
                hours = float(
                    self.file_handle["TimingData"].attrs["LocalTimeOffsetToUTC"][0]
                )
            except IndexError:
                hours = float(
                    self.file_handle["TimingData"].attrs["LocalTimeOffsetToUTC"]
                )
            return hours * 3600.0, "file"
        except KeyError:
            pass

        return self._offset_outside_the_file(self._acquisition_instant_utc())

    @property
    @with_file_context
    def utc_offset(self) -> float:
        """UTC offset in seconds applied to the local timestamp

        :return: UTC offset in seconds
        :rtype: float
        """
        return self._resolve_utc_offset()[0]

    @property
    @with_file_context
    def utc_offset_source(self) -> str:
        """What determined utc_offset: "file", "agent", "browser" or "guess"

        :return: Offset source
        :rtype: str
        """
        return self._resolve_utc_offset()[1]
