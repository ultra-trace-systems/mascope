import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime

from mascope_backend.api.new.instrument_configs.schemas import (
    InstrumentConfigFitParams,
    PeakShape,
)
from mascope_backend.api.new.instrument_configs.service import fit_instrument_functions
from mascope_backend.file_converter.base_processor import (
    BaseFileProcessor,
    SampleFileProps,
    computes_axis_fingerprints,
    with_file_context,
)
from mascope_backend.file_converter.errors import (
    EMPTY_ACQUISITION_MESSAGE,
    UNFINISHED_ACQUISITION_MESSAGE,
    EmptyAcquisitionError,
)
from mascope_file.name import THERMO, THERMO_RAW
from mascope_signal.instrument_func.fit import ORBI_FIT_DMZ
from mascope_signal.ms2_store import holds_fragmentation, write_ms2_store
from mascope_thermo.axis_fingerprint import compute_axis_fingerprint
from mascope_thermo.axis_fingerprint.reference import minimal_document
from mascope_thermo.backend import backend_name, open_backend
from mascope_thermo.scan_events import MisreadScanEventsError
from mascope_thermo.streams import pooled_ms1_streams, scan_streams
from mascope_thermo.thermo import (
    NoScansFoundError,
    UnfinishedAcquisitionError,
    get_polarity_options,
)


_log = logging.getLogger(__name__)


@contextmanager
def _empty_acquisition_named() -> Iterator[None]:
    """Name a file that recorded no scans, or was never finished, as data."""
    try:
        yield
    except UnfinishedAcquisitionError as e:
        raise EmptyAcquisitionError(UNFINISHED_ACQUISITION_MESSAGE) from e
    except NoScansFoundError as e:
        raise EmptyAcquisitionError(EMPTY_ACQUISITION_MESSAGE) from e


class RawFileReading:
    """What a raw Orbitrap file says of itself, read from the file alone.

    The properties of :class:`SampleFileProps` that come from the raw file
    and nothing else. Not its name, its time or its time zone, which come
    from its upload as well. Apart from the thread that converts a file
    (:class:`RawProcessor`), so that a stored file can be read again as its
    conversion reads it (:class:`StoredRawFile`).

    A subclass sets ``file_to_process``, the path of the raw file.
    """

    file_to_process: str | None

    @property
    @with_file_context
    def interval(self) -> float:
        """Mean measurement interval in seconds, i.e. length of one spectrum in the sample

        :return: Measurement interval [s]
        :rtype: float
        """
        scans = self.file_handle.num_scans()
        return self.length / scans if scans else 0.0  # [s]

    @property
    @with_file_context
    def length(self) -> float:
        """Length of the sample file in seconds

        No filters are applied, so a reader that finds nothing here is
        reporting a file with no scans at all. It says so with
        ``NoScansFoundError``, which ``_get_sample_file_props`` names as an
        empty acquisition for the extraction as a whole.

        :return: Sample length [s]
        :rtype: float
        :raises NoScansFoundError: When the file holds no scans.
        """
        times = self.file_handle.scan_times(ms_type=None)  # all scans, seconds
        # No `if times.size` guard: scan selection raises rather than handing
        # back an empty array, so max() always has something to take.
        return float(times.max())  # [s]

    @property
    @with_file_context
    def acquisition_params(self) -> dict:
        """Acquisition parameters reported by the instrument.

        Sampled from the per-scan trailer; see
        ``ReaderBackend.acquisition_parameters``. Capturing this must never cost
        us a file, so any reader failure degrades to an empty dict and a
        warning rather than failing ingestion - except a file whose scan
        events the reader misread, which is refused: the refusal is the
        file's, not the census's.

        :return: Acquisition parameter summary, or {} if unavailable
        :rtype: dict
        :raises MisreadScanEventsError: When the file's scan events are
            misread (:mod:`mascope_thermo.scan_events`).
        """
        try:
            return self.file_handle.acquisition_parameters()
        except NoScansFoundError:
            # A scanless file has no per-scan trailer to sample, and neither
            # has one whose scans are all MS2. Either way it is a property of
            # the data, so it must not reach the generic handler below: that
            # logs a traceback at WARNING, the level the error-monitoring sink
            # subscribes to, and this property is read before the one that
            # fails the file - so an empty acquisition would be reported as a
            # fault before the extraction could fail it as data.
            _log.info(
                "No scans to sample acquisition parameters from for %s",
                self.file_to_process,
            )
            return {}
        except MisreadScanEventsError:
            # Not degraded like the failures below: this property is read
            # before the one that would fail the file, so the refusal would
            # reach error monitoring as a warning traceback first, and the
            # file would then be refused all the same.
            raise
        except Exception:
            _log.warning(
                "Could not read acquisition parameters for %s",
                self.file_to_process,
                exc_info=True,
            )
            return {}

    @property
    @with_file_context
    def scan_streams(self) -> list[dict]:
        """The file's scan streams: its scans grouped into the experiments
        of its acquisition method, and by scan signature where it records
        none.

        See :func:`mascope_thermo.streams.scan_streams`. A census like
        ``acquisition_params``, so it must never cost us a file either: a
        reader failure degrades to an empty list and a warning, and a file
        whose scan events the reader misread is refused, as there.

        Peak detection pools every MS1 scan of a polarity into one peak list,
        so a polarity whose MS1 scans come from more than one stream is logged
        at INFO, once per file. It is a property of the acquisition, not a
        fault.

        :return: One dict per stream, or [] if unavailable
        :rtype: list[dict]
        :raises MisreadScanEventsError: When the file's scan events are
            misread (:mod:`mascope_thermo.scan_events`).
        """
        try:
            streams = scan_streams(self.file_handle)
        except MisreadScanEventsError:
            raise
        except Exception:
            _log.warning(
                "Could not take the scan stream census of %s",
                self.file_to_process,
                exc_info=True,
            )
            return []
        for polarity, keys in pooled_ms1_streams(streams).items():
            _log.info(
                "%s holds %d MS1 scan streams in polarity %s, which peak "
                "detection pools into one peak list: %s",
                self.file_to_process,
                len(keys),
                polarity,
                "; ".join(keys),
            )
        return streams

    @property
    @with_file_context
    def axis_fingerprint(self) -> dict:
        """The file's axis fingerprint: the m/z offset its mass calibration
        stored in each frequency band, read back from the stored profile.

        See :func:`mascope_thermo.axis_fingerprint.compute_axis_fingerprint`,
        which reads the profile of at most eight scans per acquisition mode.
        Computed unless the deployment sets ``[backend] axis_fingerprint`` to
        ``"off"``, which stores ``{}``.

        A measurement served to others, like the censuses above, so it must
        never cost us a file. The library hands back a document whatever
        fails: its ``error`` document is stored and logged as a warning, and
        so is any failure around the call. An ``unavailable`` document says
        that the reader cannot read the stored points, which is how this
        deployment is set up rather than a fault, and is logged at INFO. A
        file with no scans stores ``{}``, at INFO as in
        ``acquisition_params``: it is refused as an empty acquisition by the
        property that reads its length. A file whose scan events the reader
        misread does not get here: the census properties ``SampleFileProps``
        declares before this one refuse it first, where the library would
        hand back its ``error`` document and this would log a warning.

        :return: The fingerprint document, or {} when not computed
        :rtype: dict
        """
        if not computes_axis_fingerprints():
            return {}
        try:
            reader = backend_name()
            document = compute_axis_fingerprint(self.file_handle, reader_name=reader)
        except NoScansFoundError:
            _log.info(
                "No scans to compute the axis fingerprint of %s from",
                self.file_to_process,
            )
            return {}
        except Exception as e:
            _log.warning(
                "Could not compute the axis fingerprint of %s",
                self.file_to_process,
                exc_info=True,
            )
            return minimal_document("error", f"{type(e).__name__}: {e}")
        if document["status"] == "error":
            _log.warning(
                "Could not compute the axis fingerprint of %s: %s",
                self.file_to_process,
                document["error"],
            )
        elif document["status"] == "unavailable":
            _log.info(
                "The axis fingerprint of %s is unavailable under the %s reader",
                self.file_to_process,
                reader,
            )
        return document

    @property
    @with_file_context
    def _records_survey_scans(self) -> bool:
        """Whether the acquisition recorded any MS1 scans.

        Peak detection and the instrument-function fit both read MS1, so an
        acquisition of fragmentation scans alone would reach the fit with
        nothing to run on, and fail there on the reader's own
        ``NoScansFoundError`` - a traceback that reads as a fault in Mascope.
        Asking here is what lets such a file be stored instead, without a fit
        and without peaks (``_process_without_survey_scans``): every property
        the extraction reads is answerable from its MS2 scans, and so are the
        MS2 reads.

        A file holding no scans at all is a different condition, the empty
        acquisition the extraction has already refused by the time this is
        asked. The two are still told apart here, by the scan count, so that
        an empty file can never be taken for one with only fragmentation scans.

        :return: True when at least one MS1 scan was recorded
        :rtype: bool
        :raises NoScansFoundError: When the file holds no scans at all.
        """
        try:
            self.file_handle.scan_indices(ms_type="Ms")
        except NoScansFoundError:
            if not self.file_handle.num_scans():
                raise
            return False
        return True

    @property
    @with_file_context
    def method_file(self) -> str:
        """Instrument method file the acquisition ran with.

        The Xcalibur path of the ``.meth`` file as the file records it, see
        ``ReaderBackend.method_file``. Like ``acquisition_params`` this is
        descriptive metadata, so a reader that cannot supply it degrades to ""
        and a warning rather than failing ingestion.

        :return: Instrument method file path, or "" when absent or unreadable
        :rtype: str
        """
        try:
            return self.file_handle.method_file()
        except Exception:
            _log.warning(
                "Could not read the instrument method for %s",
                self.file_to_process,
                exc_info=True,
            )
            return ""

    @property
    @with_file_context
    def instrument_model(self) -> str | None:
        """The instrument model the file names, its ``Model``.

        What both backends report (``ReaderBackend.instrument_details``); the
        default one reports no serial number or software version, so the
        model is all the instrument's row takes from the file. Descriptive,
        like ``method_file``: a reader that cannot supply it gives None and a
        warning rather than failing ingestion.

        :return: The model, or None when absent or unreadable
        :rtype: str | None
        """
        try:
            model = self.file_handle.instrument_details().get("Model")
        except Exception:
            _log.warning(
                "Could not read the instrument model for %s",
                self.file_to_process,
                exc_info=True,
            )
            return None
        # OpenTFRaw answers "" for a model it does not recognise.
        return str(model).strip() or None if model is not None else None

    @property
    def vendor(self) -> str:
        """The instrument's maker: only Thermo's write ``.raw`` files

        :return: Vendor
        :rtype: str
        """
        return THERMO

    @property
    def mz_calibration(self) -> None:
        """M/z calibration coefficient is not applicable for Orbi files

        :return: None
        :rtype: None
        """
        return None

    @property
    @with_file_context
    def range(self) -> list:
        """M/z range of the sample file

        :return: M/z range
        :rtype: list
        """
        low, high = self.file_handle.mass_range()
        return [low, high]

    @property
    def polarity(self) -> str:
        """Polarity options in the sample file

        :return: Polarity options
        :rtype: str
        """
        return get_polarity_options(self.file_to_process)

    @property
    def sample_interval(self) -> None:
        """Sample interval is not applicable for Orbi files

        :return: None
        :rtype: None
        """
        return None

    @property
    def single_ion_signal(self) -> None:
        """Single ion signal is not applicable for Orbi files

        :return: None
        :rtype: None
        """
        return None

    @staticmethod
    def _file_context_manager(file_path: str):
        """Context manager for raw files.

        Uses the reader-backend seam (OpenTFRaw by default, Thermo when its DLLs
        are configured) so file processing needs no proprietary dependency.

        :param file_path: Path to the raw file
        :return: Reader backend bound to the file
        :rtype: ReaderBackend
        """
        return open_backend(file_path)


#: The fields of ``SampleFileProps`` a raw file gives by itself
#: (:class:`RawFileReading`), in the order the converter reads them. The
#: order decides which read refuses a file first: the censuses are read
#: before anything that would report a misread file as another fault.
RAW_FILE_FIELDS = tuple(
    name for name in SampleFileProps.model_fields if hasattr(RawFileReading, name)
)


class StoredRawFile(RawFileReading):
    """A raw Orbitrap file read as its conversion reads it, outside any thread.

    :param path: The raw file.
    :type path: str
    """

    def __init__(self, path: str):
        self.file_to_process = path
        self.file_handle = None

    def read_fields(self) -> dict:
        """Every field a conversion takes from the raw file.

        :return: The fields of :data:`RAW_FILE_FIELDS`, by name
        :rtype: dict
        :raises EmptyAcquisitionError: When the file recorded no scans, or
            was never finished.
        :raises MisreadScanEventsError: When the file's scan events are
            misread (:mod:`mascope_thermo.scan_events`).
        """
        with _empty_acquisition_named():
            return {name: getattr(self, name) for name in RAW_FILE_FIELDS}

    def records_survey_scans(self) -> bool:
        """Whether the acquisition recorded any MS1 scans
        (:attr:`RawFileReading._records_survey_scans`).

        :rtype: bool
        """
        return self._records_survey_scans


def fit_raw_instrument_config(
    filename: str,
) -> tuple[PeakShape, list[float], dict, Callable]:
    """Fit the instrument functions of a stored raw Orbitrap file.

    :param filename: The sample file's stored name.
    :type filename: str
    :return: The peak shape and the coefficients of the resolution function,
        as an instrument config records them, and the two as peak detection
        takes them
    :rtype: tuple[PeakShape, list[float], dict, Callable]
    :raises mascope_signal.instrument_func.fit.InsufficientPeaksError: When
        the file holds too few peaks to fit them.
    """
    # The settings a scan stream's own fit is made at as well
    # (mascope_signal.instrument_func.streams)
    dmz = ORBI_FIT_DMZ
    fit_params = InstrumentConfigFitParams()
    (
        peakshape_numpy,
        resolution_function_partial,
        _,
    ) = fit_instrument_functions(filename, r_sq_thres=fit_params.threshold, dmz=dmz)

    # Convert peakshape to lists to be serialized
    peakshape = PeakShape(
        x=peakshape_numpy["x"].tolist(), y=peakshape_numpy["y"].tolist()
    )

    # Get resolution function coefficients
    partial_coefficients = resolution_function_partial.keywords
    resolution_function = [partial_coefficients["a"]]

    return (
        peakshape,
        resolution_function,
        peakshape_numpy,
        resolution_function_partial,
    )


class RawProcessor(RawFileReading, BaseFileProcessor):
    """Reads and processes Orbi raw files"""

    def __init__(
        self,
        socket_client,
        file_queue,
        shutdown_event,
        peak_guard=None,
    ):
        super().__init__(
            socket_client=socket_client,
            file_queue=file_queue,
            shutdown_event=shutdown_event,
            peak_guard=peak_guard,
        )

    @property
    def file_extension(self) -> str:
        """Get the file extension for raw files

        :return: File extension
        :rtype: str
        """
        return ".raw"

    @property
    def source_format(self) -> str:
        """The format the file is read in again once it is stored: Thermo's

        :return: Source format
        :rtype: str
        """
        return THERMO_RAW

    @property
    def filename(self) -> str:
        """Base filename of the raw file currently being processed

        :return: Base filename
        :rtype: str
        """
        filename = self._strip_filepath(self.file_to_process).replace(" ", "_")
        timestamp = datetime.fromisoformat(self.timestamp).strftime(
            "%Y.%m.%d-%Hh%Mm%Ss"
        )
        # Add timestamp to the filename
        return filename.replace("_", f"_{timestamp}_", 1)

    @property
    def _is_blank_measurement(self) -> bool:
        """Determine if the file being processed is a blank/zero measurement

        All Orbitrap raw files are assumed to be non-blank measurements.
        """
        return False

    def _store_ms2(self, sample_file_props: SampleFileProps) -> None:
        """Write the file's MS2 store, when its census holds fragmentation
        scans.

        Its fragmentation scans read once into a store beside the peak store,
        which the MS2 routes read instead of the raw file
        (:mod:`mascope_signal.ms2_store`), and recorded in the props and in
        ``sample_file_props`` (``ms2_store``). A file whose census holds no
        fragmentation stream, or holds no census, has none.

        Like the censuses, it must never cost us a file: a store that cannot
        be written is logged as a warning, and the file is stored without
        one, its MS2 routes reading the raw file as before the store existed.

        :param sample_file_props: The file's properties, as written.
        :type sample_file_props: SampleFileProps
        """
        if not holds_fragmentation(sample_file_props.scan_streams):
            return
        try:
            sample_file_props.ms2_store = write_ms2_store(sample_file_props.filename)
        except Exception:
            _log.warning(
                "Could not write the MS2 store of %s; its MS2 routes read the raw file",
                sample_file_props.filename,
                exc_info=True,
            )

    def _get_sample_file_props(self) -> SampleFileProps:
        """Extract the sample file properties, naming as data what is data.

        Every property that asks the reader for scans raises
        ``NoScansFoundError`` when the file recorded none, and which property
        gets there first is decided by the order of the schema fields. Naming
        the condition once, around the whole walk, is what keeps that ordering
        from mattering: no property has to carry its own arm, a property added
        later is covered by construction, and both reader backends are covered
        by the same one.

        A file with scans but no MS1 scan among them is not refused here: every
        property the walk reads is answerable from its MS2 scans, and
        ``_process_file`` stores it without peak detection
        (``_records_survey_scans``).

        A file written without a run header does not open at all, and the
        reader says so from the first property that asks for the file. It is
        named apart from the scanless file, because scans may have been
        recorded in it that nothing can reach.

        :return: The properties extracted from the file
        :rtype: SampleFileProps
        :raises EmptyAcquisitionError: When the file recorded no scans, or
            was never finished.
        """
        with _empty_acquisition_named():
            return super()._get_sample_file_props()

    @property
    @with_file_context
    def timestamp(self) -> str:
        """Acquisition timestamp in isoformat, local timezone.

        Uses the reader's file creation date when available; the OpenTFRaw reader
        does not currently surface it, so we fall back to the file's modification
        time. (See ReaderBackend.created.)

        :return: Timestamp
        :rtype: str
        """
        created = self.file_handle.created()
        if created is None:
            created = datetime.fromtimestamp(os.path.getmtime(self.file_to_process))
            # INFO: expected for readers that do not surface the creation
            # date; fires per processed file
            _log.info(
                "Reader did not provide an acquisition date; using file mtime for %s",
                self.file_to_process,
            )
        return created.isoformat()

    def _resolve_utc_offset(self) -> tuple[int, str]:
        """Resolve the UTC offset for this file's local timestamp.

        Raw files embed no offset of their own, so the order is: the zone
        the uploading agent reported for the instrument PC, evaluated at
        the file's own timestamp ("agent"); else the zone of the browser a
        web upload came from ("browser"), a weaker hint, since that machine
        may stand anywhere; else the converter host's zone at that
        timestamp ("guess") - the legacy fallback, wrong whenever the
        instrument PC and the converter host disagree on timezone or DST.

        Both readings go through ``_wall_time_offset``, which resolves the
        daylight-saving hours a bare wall clock cannot name on its own - the
        repeated one and the skipped one - deliberately, and warns when it
        had to, so a timestamp on the wrong side of a transition can be
        explained rather than merely being wrong.

        Cached for the file being processed. ``utc_offset`` and
        ``utc_offset_source`` are separate schema fields, so the props
        collector asks for both and would otherwise resolve twice - reopening
        the raw file through ``self.timestamp`` each time, and reporting any
        DST anomaly twice for one acquisition. The cache is emptied as each
        file is picked up, so it cannot outlive the file it describes.

        :return: UTC offset [s] and its source ("agent", "browser" or "guess")
        :rtype: tuple[int, str]
        """
        cached = self._per_file_cache.get("utc_offset")
        if cached is not None:
            return cached

        local_dt = datetime.fromisoformat(self.timestamp)
        zone, source = self._reported_timezone()
        # zone=None reads it in the converter host's own zone, which is what
        # the "guess" fallback means; total_seconds() keeps west-of-UTC
        # offsets negative.
        resolved = (
            self._wall_time_offset(local_dt, zone),
            source if zone is not None else "guess",
        )
        self._per_file_cache["utc_offset"] = resolved
        return resolved

    @property
    def utc_offset(self) -> int:
        """UTC offset in seconds applied to the local timestamp

        :return: UTC offset [s]
        :rtype: int
        """
        return self._resolve_utc_offset()[0]

    @property
    def utc_offset_source(self) -> str:
        """What determined utc_offset: "agent", "browser" or "guess"

        :return: Offset source
        :rtype: str
        """
        return self._resolve_utc_offset()[1]

    def _process_instrument_config(
        self, sample_file_props: SampleFileProps
    ) -> tuple[any, any, any, any]:
        """Fit instrument functions"""
        return fit_raw_instrument_config(sample_file_props.filename)
