# -*- coding: utf-8 -*-
"""Base file processor class for shared functionality between different file type processors."""

import os
import shutil
import time
from abc import ABC, ABCMeta, abstractmethod
from datetime import datetime as dt
from datetime import timedelta, timezone
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from typing import NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import mascope_sdk
from mascope_backend.api.new.instrument_configs.borrow import (
    Lender,
    choose_instrument_functions,
)
from mascope_backend.api.new.instrument_configs.schemas import PeakShape
from mascope_file.io import load_array, write_props
from mascope_file.name import (
    INSTRUMENT_TYPE_BY_EXTENSION,
    get_instrument_name,
    parse_path_from_item_filename,
)
from mascope_runtime.logging import SENTRY_FINGERPRINT
from mascope_signal.instrument_func.fit import InsufficientPeaksError
from mascope_signal.peak import compute_peaks, write_empty_peak_timeseries

from .api import (
    check_sample_file_db_record,
    create_instrument_config_db_record,
    create_sample_file_db_record,
    delete_sample_file_by_filename,
    fetch_lender,
)
from .errors import (
    UNREGISTERED_FILE_MESSAGE,
    UnregisteredFileError,
    describe_exception,
    is_routine_file_failure,
)
from .peak_guard import PeakDetectionGuard
from .runtime import runtime
from .schema import SampleFileProps


# Configure service name to use in request headers
mascope_sdk.SERVICE_NAME = "file-converter"


def composites_scan_streams() -> bool:
    """Whether this deployment processes a multi-experiment file per experiment.

    ``composite_scan_streams`` in the runtime ``[backend]`` config
    (``mascope_runtime.config.BackendConfig``). The converter reads it
    because peak detection runs here, and it is the first conversion of a
    file that decides whether its peak store holds a peak list per scan
    stream; a rebuild of the store keeps what was decided then. The backend
    reads the same setting where a file is re-processed, which decides again
    (``mascope_backend.api.controllers.sample.files.process.peaks``).

    :return: True when a file whose method measures more than one thing in a
        polarity is to get a peak list per stream
        (``mascope_thermo.streams.peak_streams``).
    :rtype: bool
    """
    backend = runtime.full_config.backend
    return bool(backend is not None and backend.composite_scan_streams)


def computes_axis_fingerprints() -> bool:
    """Whether this deployment computes a raw Orbitrap file's axis
    fingerprint as it converts the file.

    ``axis_fingerprint`` in the runtime ``[backend]`` config
    (``mascope_runtime.config.BackendConfig``), ``"ingest"`` by default. A
    config with no ``[backend]`` section computes it, as the default says.

    :return: False only when the deployment sets it ``"off"``.
    :rtype: bool
    """
    backend = runtime.full_config.backend
    return backend is None or backend.axis_fingerprint != "off"


def with_file_context(prop_getter) -> callable:
    """Abstract file context manager decorator

    :param prop_getter: Property getter function
    :type prop_getter: callable
    :return: Wrapped property getter
    """

    def wrapper(self):
        # Use the class's context manager, passing the file path
        with self._file_context_manager(self.file_to_process) as file_handle:
            self.file_handle = file_handle
            prop = prop_getter(self)

        self.file_handle = None
        return prop

    return wrapper


def describe_file_state(path) -> str:
    """A file's size and how long ago it was last written, for a failure report.

    A file the converter cannot open may be one it picked up too early. The
    watcher holds a file until its size is stable across a poll, so one that
    gets through mid-write belongs to a writer that paused longer than that,
    and its size alone looks like any damaged file's - the time since its last
    write is what tells the two apart.

    :param path: The file.
    :return: ``"<n> bytes, last written <s> s ago"``, or ``"size unknown"``
        when the file cannot be read.
    """
    try:
        st = os.stat(path)
    except OSError:
        return "size unknown"
    return f"{st.st_size} bytes, last written {time.time() - st.st_mtime:.1f} s ago"


#: A wall clock that occurs twice: the clocks went back over it, so the same
#: reading names two instants an offset-change apart.
WALL_TIME_AMBIGUOUS = "ambiguous"
#: A wall clock that never occurred: the clocks jumped forward over it, so the
#: reading names no instant at all.
WALL_TIME_NONEXISTENT = "nonexistent"


class WallTimeOffset(NamedTuple):
    """The offset chosen for a wall clock, and what was uncertain about it."""

    #: UTC offset in seconds, negative west of UTC.
    seconds: int
    #: ``WALL_TIME_AMBIGUOUS``, ``WALL_TIME_NONEXISTENT``, or None when the
    #: wall clock names exactly one instant.
    anomaly: str | None
    #: The offset the other reading would have given, None when unambiguous.
    #: The stored UTC time is wrong by this difference if the choice was wrong.
    alternative_seconds: int | None


def resolve_wall_time_offset(
    local_dt: dt, zone: ZoneInfo | None = None
) -> WallTimeOffset:
    """
    Resolve an instrument-local wall clock to a UTC offset.

    Vendors like Thermo record the acquisition time as the instrument PC's wall
    clock with no offset in the file, and a wall clock is not a point in time:
    around a daylight-saving transition it either names two instants (the hour
    the clocks repeat) or none (the hour they skip). No amount of care recovers
    the missing information from the file, so this resolves it deliberately and
    says when it had to.

    The choice is ``fold=0`` in both cases - the reading as the pre-transition
    rule would have produced it. For the repeated hour that is the first of the
    two passes; for the skipped hour it maps the reading through the offset the
    instrument's clock still had, which is what a machine that has not yet
    applied the jump would have written. This matches Python's default and the
    common convention, and being deterministic matters more than the coin-flip
    it stands in for: the alternative is reported so the error is bounded and
    explainable rather than invisible.

    :param local_dt: Naive wall clock as the instrument recorded it.
    :type local_dt: datetime
    :param zone: Zone to read it in; None uses the converter host's own, the
        last-resort fallback for uploads that carry no zone.
    :type zone: ZoneInfo | None
    :return: The chosen offset and any anomaly.
    :rtype: WallTimeOffset
    """

    def _at(fold: int) -> timedelta:
        """The offset that maps this wall clock to UTC under ``fold``.

        Derived from the resolved instant rather than read off the aware
        datetime, because the two are not the same quantity inside a skipped
        hour: ``utcoffset()`` on a naive ``astimezone()`` reports the offset of
        the instant the reading landed on, which is on the far side of the
        transition, while ``replace(tzinfo=...)`` reports the offset used to
        get there. Reading them off directly makes the host branch classify
        gaps backwards; subtracting the UTC instant asks both branches the same
        question.
        """
        moment = local_dt.replace(fold=fold)
        aware = moment.replace(tzinfo=zone) if zone is not None else moment.astimezone()
        as_utc = aware.astimezone(timezone.utc).replace(tzinfo=None)
        return moment - as_utc

    first, second = _at(0), _at(1)
    if first == second:
        return WallTimeOffset(int(first.total_seconds()), None, None)

    # The offsets differ, so a transition sits on this wall clock. Which kind
    # follows from the direction: clocks going back (the offset shrinks)
    # repeat an hour, clocks going forward (it grows) skip one.
    anomaly = WALL_TIME_AMBIGUOUS if first > second else WALL_TIME_NONEXISTENT
    return WallTimeOffset(
        int(first.total_seconds()), anomaly, int(second.total_seconds())
    )


class FileFunctions(NamedTuple):
    """The instrument functions a file's peaks are detected with, and what its
    instrument function row stores of them."""

    #: The peak shape, as the row stores it.
    peakshape: PeakShape
    #: The resolution function's coefficients, as the row stores them.
    resolution_function: list
    #: The peak shape and the resolution function, as detection takes them.
    detection: tuple
    #: Where they were borrowed from (``instrument_configs.borrow``); None
    #: for the file's own fit.
    borrowed_from: dict | None = None


class FileWorker(Thread):
    """A thread that takes files off a queue and converts them, one at a time.

    :param file_queue: The paths of the files to convert.
    :param shutdown_event: Set when the service stops: the file in hand is
        finished, and no other is taken.
    """

    def __init__(self, file_queue: Queue, shutdown_event: Event):
        super().__init__()
        self.file_queue = file_queue
        self.shutdown_event = shutdown_event
        self.file_to_process = None  # Path to the file being converted

    def convert(self, file_path: str) -> None:
        """Convert one file, and clear ``file_to_process`` once it is dealt
        with."""
        raise NotImplementedError

    def run(self):
        """Main processing loop."""
        runtime.logger.info(f"Running {self.__class__.__name__} ({self.name})")

        while not self.shutdown_event.is_set():
            try:
                self.file_to_process = self.file_queue.get(timeout=0.1)
            except Empty:
                # No file to process, continue
                continue
            self.convert(self.file_to_process)

        runtime.logger.info(f"Exiting {self.__class__.__name__} ({self.name})")

    def requeue_inflight(self) -> str | None:
        """Offer the file this thread was converting back to the queue.

        Called by the service's supervisor once this thread has died, so the
        replacement picks the file up. It is the only way back for a file that
        was already dequeued: the watcher computes new work as a difference
        against its previous walk, so a file still sitting in the streams
        folder is never offered again.

        The marker is cleared as the file is handed over, so a slot whose
        replacement could not be built does not offer the same path again on
        its next attempt. A file that is no longer in the streams folder was
        already converted or moved aside, and re-queueing it would fail a
        second time and report that failure to the user for an upload that
        actually succeeded.

        :return: The path handed back, or None if there was nothing to hand back
        :rtype: str | None
        """
        path = self.file_to_process
        if path is None:
            return None
        self.file_to_process = None
        if not os.path.exists(path):
            # The marker outlived the work: nothing left to retry. Say so, so
            # that a file which is missing for some other reason - an unmounted
            # streams share, say - is not dropped without a word.
            runtime.logger.warning(
                f"{self.__class__.__name__} ({self.name}) died holding {path}, "
                f"which is no longer in the streams folder; not re-queued"
            )
            return None
        self.file_queue.put(path)
        return path


class FileProcessorMeta(ABCMeta):
    """Metaclass that automatically creates abstract properties based on SampleFileProps fields."""

    def __new__(mcs, name, bases, namespace, **kwargs):
        # Only apply to BaseFileProcessor, not its subclasses
        if name == "BaseFileProcessor":
            schema_fields = SampleFileProps.model_fields

            if "__annotations__" not in namespace:
                namespace["__annotations__"] = {}

            # Create abstract properties for each schema field
            for field_name, field_info in schema_fields.items():
                if field_name in namespace:
                    continue

                # Add type to class annotations for type checker recognition
                field_type = field_info.annotation
                namespace["__annotations__"][field_name] = field_type

                def make_abstract_property(prop_type, description):
                    """Create abstract property with proper closure"""

                    def getter(self):
                        raise NotImplementedError

                    getter.__doc__ = description
                    getter.__annotations__ = {"return": prop_type}

                    return property(abstractmethod(getter))

                # Get description from field info
                description = getattr(
                    field_info, "description", f"Abstract property for {field_name}"
                )

                # Add the abstract property to the namespace
                namespace[field_name] = make_abstract_property(field_type, description)

        return super().__new__(mcs, name, bases, namespace, **kwargs)


class BaseFileProcessor(FileWorker, ABC, metaclass=FileProcessorMeta):
    """Base class for file processors with shared functionality.

    Abstract properties are automatically generated from SampleFileProps schema fields
    using the FileProcessorMeta metaclass. This ensures a single source of truth
    for property definitions.
    """

    def __init__(
        self,
        socket_client,
        file_queue=Queue(),
        shutdown_event=Event(),
        peak_guard: PeakDetectionGuard | None = None,
    ):
        super().__init__(file_queue, shutdown_event)
        runtime.logger.info(f"{self.__class__.__name__} initialized")

        self.socket_client = socket_client
        self.cancel_event = Event()
        self.active = Event()
        self.peak_guard = peak_guard

        # Values derived from the file currently being processed, cached so a
        # property read twice (utc_offset and utc_offset_source are separate
        # schema fields) costs one resolution. Cleared as each file is picked
        # up: the filestreams path repeats across acquisitions, so keying on it
        # would let one file's answer carry into the next.
        self._per_file_cache: dict = {}
        self.file_handle = None  # Abstract file reference, managed by context manager
        # Whether the file being processed has its database record: what
        # decides, on a failure, whether its sample directory goes
        self._record_created = False

    # Additional abstract properties not in SampleFileProps
    @property
    @abstractmethod
    def file_extension(self) -> str:
        """Get the file extension for the specific file type.

        :return: File extension
        :rtype: str
        """
        raise NotImplementedError

    # Abstract methods - must be implemented by subclasses
    @staticmethod
    @abstractmethod
    def _file_context_manager(file_path: str):
        """Get the file context manager for the specific file type.

        :param file_path: Path to the file
        :type file_path: str
        :return: File context manager
        """
        raise NotImplementedError

    @abstractmethod
    def _process_instrument_config(
        self, sample_file_props: SampleFileProps
    ) -> tuple[any, any, any, any]:
        """Fit instrument functions."""
        raise NotImplementedError

    @property
    @abstractmethod
    def _is_blank_measurement(self) -> bool:
        """Determine if the file being processed a blank/zero measurement (no peaks)."""
        pass

    #: Whether a file of this kind may take its instrument functions from a
    #: neighbouring file (``instrument_configs.borrow``): a TOF file may
    #: (``TofProcessor``), an Orbitrap file never.
    borrows_instrument_functions = False

    @property
    def _records_survey_scans(self) -> bool:
        """Whether the file holds scans that peaks are detected in.

        Every file does, unless its processor knows of a kind that does not:
        an Orbitrap acquisition of fragmentation scans alone records no MS1
        scan, and peak detection and the instrument-function fit read nothing
        else (``RawProcessor``). Such a file is stored without either, by
        ``_process_without_survey_scans``.
        """
        return True

    # Common methods - used by all subclasses
    def _check_orphan_sample_file_filestore(self, filename: str) -> bool:
        """Check if file's directory exists in filestore without corresponding
        database record."""
        try:
            # Check if filestore directory exists
            data_path = parse_path_from_item_filename(filename)
            if not os.path.exists(data_path):
                return False

            # Get file context and check database record
            file_context = self._get_file_context()
            return not check_sample_file_db_record(filename, file_context.access_token)

        except RuntimeError:
            raise
        except Exception:
            runtime.logger.exception(f"Error checking orphaned filestore {filename}")
            return False

    def _cleanup_successful_file(self, file_to_process: str, file_basename: str):
        """Handle successful file processing cleanup."""
        try:
            # Delete file from streams folder
            runtime.logger.info("Deleting file from the streams folder")
            os.remove(file_to_process)
            runtime.logger.info(f"Successfully deleted file: {file_to_process}")
        except FileNotFoundError:
            # File already deleted - this is not critical
            runtime.logger.info(
                f"File {file_to_process} was already deleted from streams folder"
            )
        except PermissionError as e:
            # File locked - this may indicate an issue with file handle cleanup
            # in _finalize(); the file remains in the streams folder and may
            # need manual cleanup.
            runtime.logger.warning(f"Could not delete file {file_to_process}: {e}")
        except Exception:
            # Other deletion errors - log but don't fail
            runtime.logger.exception(
                f"Unexpected error during file deletion {file_to_process}"
            )

        # Always clear context at the end, regardless of file deletion success
        self.socket_client.context_manager.clear_context(file_basename)

    def _compute_peaks(
        self, filename: str, instrument_functions: tuple[any, any, any]
    ) -> None:
        """Compute peaks for the processed file.

        Uses the peak detection guard to avoid running peak detection
        concurrently for the same file (per filename).
        """
        if self.peak_guard is not None:
            is_acquired, acquisition_failure_reason = self.peak_guard.acquire(filename)
            if not is_acquired:
                raise RuntimeError(acquisition_failure_reason)
        try:
            compute_peaks(
                filename, instrument_functions, per_stream=composites_scan_streams()
            )
        finally:
            # Release the guard in case of any exception to avoid deadlocks,
            # but only if it was acquired successfully
            if self.peak_guard is not None:
                self.peak_guard.release(filename)

    def _copy_file_to_filestore(self, source_path: str, target_dir: str) -> None:
        """Copy raw file to filestore."""
        data_raw_path = os.path.join(target_dir, f"data{self.file_extension}")
        shutil.copy(source_path, data_raw_path)

    def _create_db_record(
        self,
        sample_file_props: SampleFileProps,
        instrument_function_id: str | None,
    ) -> None:
        """
        Create database record for the sample file.

        None instrument_function_id indicates a file no peaks were detected
        in: a blank measurement, or an acquisition with no scans to detect
        them in.

        :param sample_file_props: File properties
        :type sample_file_props: SampleFileProps
        :param instrument_function_id: FK to instrument config
        :type instrument_function_id: str | None
        :raises RuntimeError: If database record creation fails
        """
        try:
            file_context = self._get_file_context()
            create_sample_file_db_record(
                sample_file_props,
                instrument_function_id,
                access_token=file_context.access_token,
                device_id=getattr(file_context, "device_id", None),
                source_filename=getattr(file_context, "source_filename", None),
                acquisition=getattr(file_context, "acquisition", None),
                sha256=getattr(file_context, "sha256", None),
            )
            self._record_created = True

        except Exception as e:
            # No log here: the raised RuntimeError is logged with its
            # traceback by the processing loop's handler. The sample
            # directory goes with every failure before the record, in
            # _process_file.
            raise RuntimeError(f"Failed to create database record: {e}") from e

    def _remove_filestore_directory(self, filename: str) -> None:
        """Remove the sample directory of a file whose record was never made.

        The directory is made first and the record last, with the instrument
        functions and the peak detection between them, and each of those can
        fail. A directory left behind has no record pointing at it. The next
        upload of the file meets it, and the orphan check - which reads any
        answer but a 200 as "no record" - sends that upload to remove the
        directory through the server; where what failed was the converter's
        own credential, that removal is refused as well, and the upload ends
        in a failed delete. The removal also needs the instrument workspace's
        admin where the upload needed its editor, so for most uploaders that
        path never cleared anything.

        :param filename: Sample filename, whose directory the filestore holds
        :type filename: str
        """
        data_path = parse_path_from_item_filename(filename)
        if not os.path.exists(data_path):
            return
        try:
            shutil.rmtree(data_path)
            runtime.logger.info(
                f"Removed the sample directory of {filename}: its record was not created"
            )
        except Exception:
            # The failure being handled is what the loop reports; this one
            # only says the directory is still there
            runtime.logger.exception(
                f"Could not remove the sample directory of {filename}"
            )

    def _create_filestore_directory(
        self, sample_file_props: SampleFileProps, source_file_path: str
    ) -> None:
        """Create filestore directory, write properties, and copy file."""
        filename = sample_file_props.filename
        data_path = parse_path_from_item_filename(filename)

        # Create sample file directory, will raise FileExistsError if directory exists
        os.makedirs(data_path)

        try:
            # Write properties to the sample file
            write_props(filename, sample_file_props.model_dump(by_alias=True))

            # Copy file to the sample file folder using subclass-specific method
            self._copy_file_to_filestore(source_file_path, data_path)

        except Exception:
            # Cleanup directory if file operations fail
            if os.path.exists(data_path):
                shutil.rmtree(data_path)
            raise

    def _find_lender(self, sample_file_props: SampleFileProps) -> Lender | None:
        """The file this one may take its instrument functions from, if any.

        None for a kind of file that never borrows
        (:attr:`borrows_instrument_functions`). A lookup that fails is
        reported and read as no lender: the file is then processed as it was
        before files could borrow, rather than failed.

        :param sample_file_props: The file's properties.
        :return: The lender, or None.
        """
        if not self.borrows_instrument_functions:
            return None
        try:
            return fetch_lender(
                sample_file_props, self._get_file_context().access_token
            )
        except Exception:  # noqa: BLE001 - the file goes on without a lender
            runtime.logger.opt(exception=True).warning(
                f"Could not look for a file to lend {sample_file_props.filename} "
                "its instrument functions; fitting its own alone"
            )
            return None

    def _fit_instrument_functions(
        self, sample_file_props: SampleFileProps, lender: Lender | None
    ) -> FileFunctions:
        """Fit the file's instrument functions (sub-class specific), and
        choose between them and the lender's
        (``instrument_configs.borrow.choose_instrument_functions``).

        :param sample_file_props: The file's properties.
        :param lender: The file it may borrow from, or None.
        :raises InsufficientPeaksError: When its own fit fails and there is
            no lender.
        :return: The functions to detect its peaks with and to store.
        """
        try:
            own = self._process_instrument_config(sample_file_props)
        except InsufficientPeaksError:
            if lender is None:
                raise
            own = None
        if lender is None:
            peakshape, resolution_function, *detection = own
            return FileFunctions(peakshape, resolution_function, tuple(detection))
        chosen = choose_instrument_functions(
            None if own is None else (own[2], own[3]), lender
        )
        if chosen.borrowed_from is None:
            return FileFunctions(own[0], own[1], chosen.detection)
        runtime.logger.info(
            f"Peak width and shape of {sample_file_props.filename} taken from "
            f"{lender.filename}, {abs(lender.gap_s) / 60:.0f} min away: "
            + (
                "its own fit failed"
                if own is None
                else "its own width is "
                f"{chosen.borrowed_from['width_ratio'] or float('inf'):.2f} "
                "times off"
            )
        )
        return FileFunctions(
            PeakShape(**lender.peakshape),
            list(lender.resolution_function),
            chosen.detection,
            chosen.borrowed_from,
        )

    def _create_instrument_config(
        self, sample_file_props: SampleFileProps, functions: FileFunctions
    ) -> str:
        """Write the file's instrument functions to the database: a row of
        its own, a borrowed function's included, which says where it came
        from.

        :param sample_file_props: The file's properties.
        :param functions: What :meth:`_fit_instrument_functions` chose.
        :return: The row's instrument_function_id.
        """
        file_context = self._get_file_context()
        return create_instrument_config_db_record(
            sample_file_props,
            functions.peakshape,
            functions.resolution_function,
            access_token=file_context.access_token,
            borrowed_from=functions.borrowed_from,
        )

    def _detected_no_peaks(self, filename: str) -> bool:
        """Whether the detection just run found no peak in the file: every
        peak it found, a weak one included."""
        return load_array(filename, "peak_timeseries").sizes.get("mz", 0) == 0

    def _emit_progress_notification(self, progress: int):
        """Emit file processing progress notification."""
        file_basename = os.path.basename(self.file_to_process)
        instrument = get_instrument_name(file_basename)

        self.socket_client.emit(
            "file_processing_progress",
            {
                "filename": file_basename,
                "instrument": instrument,
                "progress": progress,
            },
        )

    def _finalize(self):
        """Finalize processing - close file and reset state."""
        self.active.clear()
        self.cancel_event.clear()

    #: A file last written this recently (seconds) whose upload context has
    #: not arrived yet may be one whose ``file-converter.auth`` event is still
    #: crossing Redis: the upload awaits only that event's publish, and a busy
    #: worker stretches its delivery to seconds, while the watcher queues a
    #: file one to two seconds after it appears. An older one is a leftover.
    CONTEXT_GRACE_MAX_FILE_AGE = 60.0
    #: How long (seconds) to wait for such a late context before failing.
    CONTEXT_GRACE_WAIT = 10.0
    #: How often (seconds) to look for it meanwhile.
    CONTEXT_GRACE_POLL = 0.25

    def _await_file_context(self):
        """Get the current file's context, waiting briefly when it may be late.

        A file last written within ``CONTEXT_GRACE_MAX_FILE_AGE`` gets up to
        ``CONTEXT_GRACE_WAIT`` for its context to arrive. One left over from
        before a restart, which is older, fails at once, so a backlog adds no
        delay.

        :raises UnregisteredFileError: When no context arrives.
        """
        context_manager = self.socket_client.context_manager
        base_filename = os.path.basename(self.file_to_process)
        if context_manager.get_context(base_filename) is None:
            try:
                age = time.time() - os.stat(self.file_to_process).st_mtime
            except OSError:
                age = None
            if age is not None and age < self.CONTEXT_GRACE_MAX_FILE_AGE:
                deadline = time.monotonic() + self.CONTEXT_GRACE_WAIT
                while (
                    context_manager.get_context(base_filename) is None
                    and time.monotonic() < deadline
                    and not self.shutdown_event.wait(self.CONTEXT_GRACE_POLL)
                ):
                    pass
        return self._get_file_context()

    def _get_file_context(self):
        """Get file context for the current file being processed.

        :raises UnregisteredFileError: When no upload registered one.
        """
        base_filename = os.path.basename(self.file_to_process)

        if not (
            file_context := self.socket_client.context_manager.get_context(
                base_filename
            )
        ):
            raise UnregisteredFileError(UNREGISTERED_FILE_MESSAGE)
        return file_context

    def _wall_time_offset(self, local_dt: dt, zone: ZoneInfo | None) -> int:
        """The UTC offset for this file's wall-clock acquisition time.

        Resolves through :func:`resolve_wall_time_offset` and reports a DST
        anomaly against the file being processed, so a timestamp that lands on
        the wrong side of a transition is explainable afterwards instead of
        merely wrong.

        :param local_dt: The instrument-local acquisition time, naive.
        :type local_dt: datetime
        :param zone: The zone to read it in, or None for the converter host's.
        :type zone: ZoneInfo | None
        :return: UTC offset in seconds.
        :rtype: int
        """
        resolved = resolve_wall_time_offset(local_dt, zone)
        if resolved.anomaly is not None:
            zone_name = zone.key if zone is not None else "the converter host's zone"
            runtime.logger.warning(
                f"Acquisition time {local_dt.isoformat()} is {resolved.anomaly} "
                f"in {zone_name} for "
                f"{os.path.basename(self.file_to_process)}: the file records a "
                "wall clock and carries no offset, so the instant cannot be "
                f"recovered exactly. Using {resolved.seconds} s "
                f"(the alternative is {resolved.alternative_seconds} s); the "
                "stored UTC time may be off by the difference."
            )
        return resolved.seconds

    def _reported_timezone(self) -> tuple[ZoneInfo | None, str | None]:
        """The zone the upload reported for the file, and who reported it.

        An agent's zone first: it is the instrument PC's own, or configured
        for it. Else the browser's, when the upload came through the web
        app: a weaker hint, since that machine may stand anywhere, so it is
        recorded under its own name and a repair can tell the two apart. A
        name that is not a known IANA zone is logged and skipped, and the
        offset falls through to the next source.

        :return: The zone and its source, ``"agent"`` or ``"browser"``, or
            ``(None, None)`` when no socket client or context is registered
            or neither reported a usable zone.
        :rtype: tuple[ZoneInfo | None, str | None]
        """
        context_manager = getattr(self.socket_client, "context_manager", None)
        if context_manager is None:
            return None, None
        base_filename = os.path.basename(self.file_to_process)
        context = context_manager.get_context(base_filename)
        if context is None:
            return None, None
        for attribute, source in (
            ("instrument_timezone", "agent"),
            ("browser_timezone", "browser"),
        ):
            zone_name = getattr(context, attribute, None)
            if not zone_name:
                continue
            try:
                return ZoneInfo(zone_name), source
            except (ZoneInfoNotFoundError, ValueError, KeyError):
                runtime.logger.warning(
                    f"Uploader reported unknown timezone '{zone_name}' for "
                    f"{base_filename}; falling back for the UTC offset"
                )
        return None, None

    def _context_timezone(self) -> ZoneInfo | None:
        """The zone the upload reported, whoever reported it.

        See :meth:`_reported_timezone`, which also says who.
        """
        return self._reported_timezone()[0]

    @property
    def acquisition_timezone(self) -> str | None:
        """The IANA zone the upload reported, when it was a valid one.

        The agent's for the instrument PC, else the browser's for a web
        upload. Recorded whether or not it decided the offset, which
        ``utc_offset_source`` says.
        """
        zone = self._context_timezone()
        return zone.key if zone is not None else None

    @property
    def ms2_store(self) -> dict:
        """The file's MS2 store, which is not written yet when the properties
        are read: ``{}``, filled in by :meth:`_store_ms2` once the file is in
        the filestore."""
        return {}

    def _store_ms2(self, sample_file_props: SampleFileProps) -> None:
        """Write the file's MS2 store, if its kind of file has one.

        Called once the file is in the filestore, before whatever path it
        takes after - a blank, an acquisition with no scans to detect peaks
        in, an ordinary one - so each of them gets it; a file that fails later
        loses it with its sample directory. Only a raw Orbitrap file records
        fragmentation scans (``RawProcessor``): a processor of any other kind
        writes nothing, as here.

        :param sample_file_props: The file's properties, as written.
        :type sample_file_props: SampleFileProps
        """

    @property
    def instrument_type(self) -> str:
        """The instrument class, from the reader that opened the file.

        Each processor reads one file type, and the watcher routes files to
        processors by extension, so the extension names the reader and the
        reader names the class. Recorded in the props and on the database row
        rather than parsed from the file name, which lets an instrument be
        called what its operator calls it.
        """
        return INSTRUMENT_TYPE_BY_EXTENSION[self.file_extension]

    @property
    def instrument_model(self) -> str | None:
        """The instrument model the file names, or None where it names none.

        None here, which is what a TofDaq file gives: it records its digitizer
        and its acquisition software, not the instrument. A processor whose
        reader reports a model overrides this (``RawProcessor``).
        """
        return None

    def _get_sample_file_props(self) -> SampleFileProps:
        """Extract sample file properties from the opened file.

        Note: Properties are dynamically generated by FileProcessorMeta metaclass
        from SampleFileProps schema fields.
        """
        # Dynamic approach - build properties dict from schema fields
        props_data = {}
        schema_fields = SampleFileProps.model_fields

        for field_name in schema_fields.keys():
            # Get the property value using getattr to avoid linter issues
            value = getattr(self, field_name)
            props_data[field_name] = value

        return SampleFileProps(**props_data)

    def _handle_failed_file(self, file_path: str) -> None:
        """Handle failed file - moves file to failed_files folder if possible."""
        runtime.logger.info(
            f"File {file_path} was not processed, moving to the folder of failed files"
        )
        try:
            failed_folder = os.path.join(os.path.dirname(file_path), "failed_files")
            os.makedirs(failed_folder, exist_ok=True)
            # Use full path to enable overwrite if the file already exists
            failed_file = os.path.join(failed_folder, os.path.basename(file_path))
            shutil.move(file_path, failed_file)
            runtime.logger.info(f"Moved failed file to: {failed_file}")
        except PermissionError as e:
            # File is locked - this indicates the file is still being processed;
            # it remains in the streams folder and may need manual cleanup.
            runtime.logger.warning(f"Could not move locked file {file_path}: {e}")
        except Exception:
            runtime.logger.exception(
                f"Failed to move file {file_path} to the error folder"
            )

    def _process_as_blank(self, sample_file_props: SampleFileProps) -> None:
        """Ingest a file as a blank measurement.

        Skips peak detection, writes an empty peak timeseries, and creates a
        sample file DB record without an instrument config. Used for files
        classified as blank, for low-signal files whose instrument functions
        cannot be fit and that have no lender to borrow them from, and for
        files with a lender whose detection found no peak.
        """
        write_empty_peak_timeseries(sample_file_props.filename)
        self._create_db_record(sample_file_props, instrument_function_id=None)
        self._emit_progress_notification(100)

    def _process_without_survey_scans(self, sample_file_props: SampleFileProps) -> None:
        """Ingest a file that holds no scans to detect peaks in.

        An acquisition of fragmentation scans alone. It is stored as a blank
        measurement is - an empty peak timeseries, and a sample file record
        with no instrument config, which is what every reader of a file's
        peaks already takes to mean "there are none" - but it is not one: a
        blank was looked at and showed no signal, while this file has signal
        that peaks are simply not detected in. Its scan-stream census is what
        tells the two apart afterwards (``SampleFileProps.scan_streams`` holds
        no MS1 stream), and its fragmentation scans stay readable from the
        stored file.

        The store's scan axis is that of every scan the file has: with no MS1
        scan there is no other axis to give it.
        """
        write_empty_peak_timeseries(sample_file_props.filename, scan_type=None)
        self._create_db_record(sample_file_props, instrument_function_id=None)
        self._emit_progress_notification(100)

    def _process_file(
        self, sample_file_props: SampleFileProps, file_path: str, retry_count: int = 0
    ) -> None:
        """Process file with orphaned directory handling."""
        filename = sample_file_props.filename

        try:
            self._emit_progress_notification(0)
            # Create filestore directory, write properties, and copy file
            self._create_filestore_directory(sample_file_props, file_path)
        except FileExistsError as exc:
            self._handle_existing_filestore(
                exc, sample_file_props, file_path, retry_count
            )
            return

        self._record_created = False
        try:
            self._emit_progress_notification(10)

            self._store_ms2(sample_file_props)

            # A file with a lender at hand is a blank only if the detector
            # finds nothing with the functions chosen: neither the blank test
            # nor a failed fit of its own makes it one
            lender = self._find_lender(sample_file_props)

            if lender is None and self._is_blank_measurement:
                # Routine classification of a measurement, not a fault
                runtime.logger.info(
                    f"Blank measurement detected: {filename}, skipping peak detection"
                )
                self._process_as_blank(sample_file_props)
                return

            if not self._records_survey_scans:
                # Routine: what the acquisition recorded, not a fault
                runtime.logger.info(
                    f"No scans to detect peaks in: {filename}, skipping the "
                    "instrument-function fit and peak detection"
                )
                self._process_without_survey_scans(sample_file_props)
                return

            # Fit instrument functions, or take the lender's
            try:
                functions = self._fit_instrument_functions(sample_file_props, lender)
            except InsufficientPeaksError:
                # Low-signal file just above the blank threshold: the spectrum has
                # too few quality peaks to fit instrument functions, and there is
                # no lender to borrow them from. Treat it as a blank measurement
                # instead of failing the whole file.
                runtime.logger.info(
                    f"Insufficient quality peaks to fit instrument functions for "
                    f"{filename}, treating as blank measurement"
                )
                self._process_as_blank(sample_file_props)
                return

            self._emit_progress_notification(25)

            # Compute peak data
            self._compute_peaks(filename, functions.detection)

            if lender is not None and self._detected_no_peaks(filename):
                # Routine classification of a measurement, not a fault
                runtime.logger.info(
                    f"No peaks detected in {filename}, treating as blank measurement"
                )
                self._process_as_blank(sample_file_props)
                return

            self._emit_progress_notification(90)

            # Store the instrument functions, then the sample file DB record
            # with its FK to them
            instrument_function_id = self._create_instrument_config(
                sample_file_props, functions
            )
            self._create_db_record(sample_file_props, instrument_function_id)

            self._emit_progress_notification(100)

        except Exception:
            # Whatever failed before the record - the instrument functions,
            # the peak detection, the record itself - leaves a directory no
            # record points at; it goes with the failure. A record once made
            # keeps its directory whatever fails after it.
            if not self._record_created:
                self._remove_filestore_directory(filename)
            raise

    def _handle_existing_filestore(
        self,
        exc: FileExistsError,
        sample_file_props: SampleFileProps,
        file_path: str,
        retry_count: int,
    ) -> None:
        """A sample directory the filestore already holds: an orphan is
        removed and the file processed again, a file with a record is
        refused."""
        filename = sample_file_props.filename
        # Check if filestore exists without database record (orphaned)
        if self._check_orphan_sample_file_filestore(filename):
            if retry_count >= 1:
                runtime.logger.error(
                    f"Retry limit reached for orphaned filestore cleanup: {filename}"
                )
                raise exc
            runtime.logger.info(
                f"Found orphaned filestore for {filename}, cleaning up and retrying..."
            )

            self._remove_orphaned_filestore(filename)

            # Retry after cleanup
            self._process_file(
                sample_file_props, file_path, retry_count=retry_count + 1
            )
        else:
            # Routine user mistake (re-uploading an existing file); the
            # raised FileExistsError is what reports it upstream.
            runtime.logger.info(
                f"File already exists in the filestore with valid database record: {filename}"
            )
            raise FileExistsError(
                "File already exists, please delete the old file, rename the file you want to "
                "upload or contact the administrator."
            ) from exc

    def _remove_orphaned_filestore(self, filename: str) -> None:
        """Remove orphaned filestore directory and any database record."""
        try:
            file_context = self._get_file_context()
            delete_sample_file_by_filename(filename, file_context.access_token)
        except Exception:
            # No log here: the re-raised exception is logged with its
            # traceback by the processing loop's handler
            raise

    def _strip_filepath(self, filepath: str) -> str:
        """Strip path and file extension"""
        return os.path.splitext(os.path.basename(filepath))[0]

    def convert(self, file_path: str) -> None:
        """Convert one file and report how it went. Never raises an ``Exception``:
        what fails is reported, and the thread goes on to the next file.

        :param file_path: The file, in the streams folder.
        """
        file_basename = None
        instrument = None
        try:
            self.file_to_process = file_path
            self._per_file_cache = {}
            file_basename = os.path.basename(self.file_to_process)
            instrument = get_instrument_name(file_basename)

            # Main processing block
            try:
                # Set active flag
                runtime.logger.info(
                    f"Processing file: {Path(self.file_to_process).name}"
                )
                self.active.set()

                # Every record of the file is written with its uploader's
                # credential: without one nothing can store it, so fail it
                # before the file is read and the instruments are fitted
                self._await_file_context()

                # Get sample file properties using subclass implementation
                sample_file_props = self._get_sample_file_props()

                # Process file (raises exceptions on failure)
                self._process_file(sample_file_props, self.file_to_process)

                runtime.logger.info(
                    f"Finished processing file: {Path(self.file_to_process).name}"
                )

                # CRITICAL: Finalize BEFORE cleanup to release file locks
                self._finalize()

                self.socket_client.emit(
                    "file_processing_success",
                    {
                        "filename": file_basename,
                        "instrument": instrument,
                    },
                )

                # Success: delete file and clear context
                self._cleanup_successful_file(self.file_to_process, file_basename)

            except Exception as e:
                error_msg = describe_exception(e)
                if is_routine_file_failure(e):
                    # Routine data-side outcomes - a duplicate upload, or
                    # an acquisition that recorded no scans. The file
                    # still fails and the user is still notified over the
                    # socket, but neither is a fault in Mascope.
                    #
                    # INFO, not WARNING: the error-monitoring sink
                    # subscribes at WARNING (see mascope_runtime.logging),
                    # so a warning here would still mint an event - one
                    # per routine failure, for nothing that is wrong.
                    runtime.logger.info(
                        f"Failed to process file {Path(self.file_to_process).name}: {e}"
                    )
                elif isinstance(e, UnregisteredFileError):
                    # One issue for every such file, and no traceback: the
                    # stack is always this check's, and the file's age is
                    # what tells a restart from a context that came late
                    runtime.logger.bind(
                        **{SENTRY_FINGERPRINT: ["file-converter-unregistered-file"]}
                    ).error(
                        f"Failed to process file {Path(self.file_to_process).name} "
                        f"({describe_file_state(self.file_to_process)}): {e}"
                    )
                else:
                    runtime.logger.exception(
                        f"Failed to process file {Path(self.file_to_process).name} "
                        f"({describe_file_state(self.file_to_process)})"
                    )

                # CRITICAL: Finalize BEFORE error emission to ensure file is closed
                self._finalize()

                if isinstance(e, UnregisteredFileError):
                    # The uploader cannot be told: the backend takes a
                    # processing error only with the uploader's credential,
                    # the very thing missing. The admins are told instead.
                    self.socket_client.emit(
                        "upload_lost",
                        {"filename": file_basename, "instrument": instrument},
                    )
                else:
                    # Emit clean error message
                    self.socket_client.emit(
                        "file_processing_error",
                        {
                            "filename": file_basename,
                            "instrument": instrument,
                            "error": error_msg,
                        },
                    )

                # Clear context after error emission
                self.socket_client.context_manager.clear_context(file_basename)
                self._handle_failed_file(self.file_to_process)

            # Handled either way: the file has been deleted or moved
            # aside, so it is no longer in flight. Clearing the marker
            # is what stops a later death from offering an already
            # converted file back to the queue.
            self.file_to_process = None

        except Exception as e:
            # The recovery itself talks to the socket and the filesystem, so it
            # can fail too - and an exception raised HERE escapes this method
            # and kills the thread for good, which is how the converter used to
            # stop processing every subsequent upload until restart (#1350).
            # Recovery is best-effort by definition: log and keep serving. The
            # reporting call is inside the guard as well, so that reporting the
            # failure can never itself become the failure.
            try:
                # Catch any unexpected errors
                runtime.logger.exception(
                    f"Unexpected error in {self.__class__.__name__}"
                )
                if self.file_to_process is not None and file_basename is not None:
                    # Ensure finalize is called before emission
                    self._finalize()

                    self.socket_client.emit(
                        "file_processing_error",
                        {
                            "filename": file_basename,
                            "instrument": instrument or "unknown",
                            "error": describe_exception(e),
                        },
                    )

                    # Clear context after emission
                    self.socket_client.context_manager.clear_context(file_basename)

                    # Move the file aside exactly as the inner handler does.
                    # Surviving the error is only half the job: without this
                    # the file stays in the streams folder, where the
                    # watcher's previous-walk baseline never offers it again
                    # and nobody goes looking for it.
                    self._handle_failed_file(self.file_to_process)
                    self.file_to_process = None
            except Exception:
                # Leave the in-flight marker set: the file is still wherever
                # it was, so if this thread does die later the supervisor
                # should still offer it back to the queue.
                runtime.logger.exception(
                    f"{self.__class__.__name__} ({self.name}) could not report a "
                    f"failed file; continuing so later files still process"
                )
