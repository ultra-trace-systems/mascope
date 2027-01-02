"""A stored raw Orbitrap file, converted again in place.

Conversion is the only step that reads what a raw Orbitrap file's scan events
say. The file's polarity, range, length and method, its scan-stream census,
its MS2 store and its peaks all come from it, and nothing reads the scan
events again. So a file converted on events the reader misread, or as a blank
by a reader that found no profile in it, keeps all of that after the reader
is fixed. :func:`reconvert` derives it again from the raw file kept beside
the stores, with the reader of the day (``mascope_thermo.processor``).

**What it writes.** What a conversion derives from the raw file:

- the row's ``polarity``, ``range``, ``length`` and ``method_file``;
- ``.props``: the census and every other field the raw file gives
  (``RAW_FILE_FIELDS``). Entries a conversion does not write are left alone.
  A calibrated file keeps its ``mz_calibration`` and its ``range``, in
  ``.props`` and on the row: an m/z calibration writes both, over what the
  conversion wrote;
- the MS2 store and its group inventory. As at conversion, a store that
  cannot be written costs no file: the file is left without one;
- the peaks, whole or per stream as the server is set now, with the file's
  own instrument function. A file that has none, a blank, gets one fitted
  first. One that still has too few peaks for the fit stays blank, and one
  with no MS1 scan is stored without peaks, as a conversion stores both;
- the stream rows (``process.streams.sync_stream_rows``).

**What it keeps.** The row's id, name, acquisition time and time zone,
SHA-256, source name, acquisition record and uploader, and every sample of
the file, in every batch and workspace. Nothing runs the pipeline, binds a
chemistry or rebinds a sample. A sample that reads a polarity or a scan
stream the file no longer has is kept as it is, its TIC included, and named
(:class:`LostSample`).

**In which order.** The file's cached sum signals go first: the fit and the
detection read them, and one cached under the old conversion can be empty.
The rest waits until the peaks are detected, and comes before the peak store
is written (the ``before_write`` of ``mascope_signal.peak.compute_peaks``):
the props, the row, the samples' TIC, the MS2 store, then what a new peak
list undoes. Every batch holding one of the samples is set to ``rematch`` (a
pending ``recalibrate`` is kept) and loses its aligned peaks, and every match
of the samples is removed. These are the steps of
``db.scripts.rebuild_stale_peak_stores``, in its order.

The peak store is written last, so a process that dies partway leaves a file
that can be converted again from the start. Only what is read off the new
store follows it: the stream rows, and the samples' TIC once more. A polarity
the store stitches has the TIC of its composite, so the first read went by
the old store.

**A failure puts everything back.** Those steps commit one by one. So what
they change is recorded first (:class:`_Before`), and any failure up to and
including the write of the peak store puts back what the steps begun so far
changed (:class:`_Change`). An m/z calibration applied meanwhile, or another
status given to a batch, stays. A batch that was ``processing`` stays at
``rematch``: the run that held it may have ended since, and would not release
it again. What is only a cache is made again on request, and is not put back.

It is put back before the file's detection lock is let go (the
``on_failure`` of ``compute_peaks``; an empty store is written under the lock
the same way). Another detection of the file, such as *Detect peaks*, takes no
claim and can be waiting for that lock. It removes the matches and writes its
store once its peaks are detected, and a put-back that came later would undo
that. The lock also covers ``.props``: a detection, a weak-peak reflag and the
apply of an m/z calibration write theirs under it, so none is lost between the
put-back's read and its write. A rebuild of a stale peak
store puts back the same way (:class:`PutBack`).

**It holds the file's processing claim.** A run of the pipeline makes and
matches the file's samples and writes its stream rows, and would do so on
peaks this is replacing. So a conversion takes the claim that Re-process and
the pipeline's own starts take (``process.status.claim_keeping_status``),
from before anything is changed until it has ended, whichever way: the file
shows as queued meanwhile, and neither starts on it. A file whose run is
queued or going is refused. Once it ends, the file gets back the status it
had, unless another writer has set one since (``process.status.release_claim``):
a conversion ends no processing, so a ``done`` file stays ``done``, and one
parked for a chemistry stays parked. A process that dies leaves the file
queued, as a run that dies does: the next start of the backend marks it
failed, and a later claim takes it over after ``STALLED_AFTER``. So does a
conversion cancelled itself, as a second SIGINT cancels it: its detection
goes on in a thread, and would still be writing when the claim let a run in.
"""

import asyncio
import os
import shutil
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, TypeVar

from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_backend.acquisition_record import file_sha256
from mascope_backend.api.controllers.match.lib.match_write_lock import (
    acquire_match_write_locks,
)
from mascope_backend.api.controllers.sample.files.process.status import (
    HeldClaim,
    claim_keeping_status,
    is_claimable,
    release_claim,
)
from mascope_backend.api.controllers.sample.files.process.streams import (
    StoreStreams,
    composite_key,
    read_store_streams,
    sync_stream_rows,
)
from mascope_backend.api.new.instrument_configs.lib import read_instrument_functions
from mascope_backend.api.new.instruments.registry import instrument_id_for
from mascope_backend.api.new.ms2.inventory import write_ms2_inventory
from mascope_backend.db import (
    AcquisitionStream,
    InstrumentFunction,
    MatchCollection,
    MatchCompound,
    MatchIon,
    MatchIsotope,
    MatchSample,
    Ms2Group,
    SampleBatch,
    SampleFile,
    SampleItem,
    async_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.db.scripts import rebuild_stale_peak_stores as rebuild
from mascope_backend.method_keys import usable_streams
from mascope_signal import ms2_store as m_ms2_store
from mascope_signal.instrument_func.fit import InsufficientPeaksError
from mascope_signal.peak import PER_STREAM_PROP, write_empty_peak_timeseries
from mascope_signal.stitch import stitch_map
from mascope_thermo.processor import StoredRawFile, fit_raw_instrument_config
from mascope_thermo.streams import peak_streams

from .base_processor import composites_scan_streams
from .runtime import runtime


#: The instrument class whose raw files are converted again.
ORBITRAP = m_name.INSTRUMENT_TYPE_BY_EXTENSION[".raw"]

#: How a file was converted: with peaks, as a blank with too few peaks to fit
#: an instrument function on, or with no MS1 scan to detect peaks in.
PEAKS = "peaks"
BLANK = "blank"
NO_MS1_SCANS = "no MS1 scans"

#: Why a file whose run is queued or going is not converted again.
BUSY = "its processing is queued or under way"

#: What the file's status says while it is converted again.
CLAIM_DETAIL = "Being converted again from its raw file."

#: The row's columns a conversion derives from the raw file.
ROW_FIELDS = ("polarity", "range", "length", "method_file")

#: The props an m/z calibration writes over the conversion's
#: (``calibration_mz_fit``). The row's ``range`` is written with them.
CALIBRATED_FIELDS = ("range", "mz_calibration")

#: What a removal of a sample's matches takes.
_MATCH_TABLES = tuple(
    model.__table__
    for model in (MatchIsotope, MatchIon, MatchCompound, MatchCollection, MatchSample)
)

#: Where a file's MS2 store is copied while it may have to be put back. Not
#: ``*.zarr``, so a listing of the file's stores does not show it.
_KEPT_SUFFIX = ".kept"

T = TypeVar("T")


class NotConvertible(Exception):
    """A file that is not converted again, and why. Nothing of it is
    changed."""


class UnreadableCensus(Exception):
    """A raw file whose scan streams could not be read.

    A first conversion stores such a file without a census. Converted again,
    it would lose the census it has, so it fails instead.
    """


class NotPutBack(Exception):
    """A conversion that failed, and whose changes could not all be put back."""


class NotFollowed(Exception):
    """A conversion that wrote its peak store and failed after it.

    The stream rows, or the samples' TIC, may be those of the old store.
    Converting the file again repairs them.
    """


@dataclass(frozen=True)
class FileSample:
    """A sample of a file, and what it reads of the file."""

    sample_item_id: str
    sample_item_name: str
    sample_batch_id: str
    sample_batch_name: str
    #: Its polarity; None reads both.
    polarity: str | None
    #: The key of the stream row it reads; None for a whole polarity.
    stream_key: str | None


@dataclass(frozen=True)
class LostSample:
    """A sample that reads a part of its file the file no longer has."""

    sample: FileSample
    #: What it reads, in words: its polarity, its scan stream, or both.
    reads: str


@dataclass(frozen=True)
class Described:
    """What a conversion says of a file, as a report shows it."""

    polarity: str
    range: list
    length: float
    #: The keys of the census streams.
    streams: list[str]


@dataclass(frozen=True)
class Reading:
    """A stored file beside what its raw file reads as now."""

    sample_file_id: str
    filename: str
    #: Its instrument function's id; None for a file stored without peaks.
    instrument_function_id: str | None
    #: Whether the row holds a SHA-256, which the raw file was checked
    #: against. A file whose uploader reported none has nothing to check.
    hash_checked: bool
    #: Whether the file has an m/z calibration, whose range is kept.
    calibrated: bool
    #: Whether the raw file holds MS1 scans, the scans peaks are detected in.
    records_ms1: bool
    stored: Described
    read: Described
    #: The fields the raw file gives now (``RAW_FILE_FIELDS``).
    fields: dict = field(repr=False)
    samples: list[FileSample]
    #: The samples that read what the file will no longer have. For a file
    #: whose streams will be stitched, judged as if peaks are found in it.
    lost: list[LostSample]


@dataclass(frozen=True)
class Converted:
    """What a conversion did."""

    reading: Reading
    #: :data:`PEAKS`, :data:`BLANK` or :data:`NO_MS1_SCANS`.
    outcome: str
    #: The samples whose matches were removed, and whose batches were set to
    #: ``rematch``.
    samples: list[FileSample]
    #: The samples that read what the file no longer has, by its new store.
    lost: list[LostSample]


def batches_of(samples: list[FileSample]) -> list[str]:
    """The ids of the batches holding the samples."""
    return sorted({sample.sample_batch_id for sample in samples})


# --- reading a file again ------------------------------------------------------


async def read_again(sample_file_id: str) -> Reading:
    """Read a stored file's raw file as a conversion would, and write nothing.

    :param sample_file_id: The file.
    :return: The stored file beside what it reads as now, and its samples.
    :raises NotConvertible: When it is no raw Orbitrap file, its raw file is
        missing or is not the one that was uploaded, or its processing is
        queued or under way (:data:`BUSY`). Asked of the row as read: the
        claim is :func:`reconvert`'s, and this takes none.
    :raises UnreadableCensus: When its scan streams cannot be read.
    :raises Exception: When the raw file cannot be read, as at conversion.
    """
    async with async_session() as session:
        row = await session.get(SampleFile, sample_file_id)
    if row is None:
        raise NotConvertible("no file has this id")
    if not is_claimable(row.processing_status, row.processing_updated_utc):
        raise NotConvertible(BUSY)
    path = await asyncio.to_thread(_raw_file, row)
    raw_file = StoredRawFile(path)
    fields = await asyncio.to_thread(raw_file.read_fields)
    if not fields["scan_streams"]:
        raise UnreadableCensus(
            "its scan streams could not be read, and its census would be lost"
        )
    records_ms1 = await asyncio.to_thread(raw_file.records_survey_scans)
    props = await asyncio.to_thread(m_io.read_props, row.filename)
    samples = await samples_of(sample_file_id)
    return Reading(
        sample_file_id=sample_file_id,
        filename=row.filename,
        instrument_function_id=row.instrument_function_id,
        hash_checked=row.sha256 is not None,
        calibrated=_is_calibrated(props),
        records_ms1=records_ms1,
        stored=Described(
            row.polarity, row.range, row.length, _keys(props.get("scan_streams"))
        ),
        read=Described(
            fields["polarity"],
            fields["range"],
            fields["length"],
            _keys(fields["scan_streams"]),
        ),
        fields=fields,
        samples=samples,
        lost=lost_samples(
            samples, fields["polarity"], expected_streams(fields["scan_streams"])
        ),
    )


def _raw_file(row: SampleFile) -> str:
    """The path of a file's raw file, once it is known to be convertible.

    :raises NotConvertible: See :func:`read_again`.
    """
    if row.instrument_type != ORBITRAP:
        raise NotConvertible("it is not a raw Orbitrap file")
    path = os.path.join(m_name.parse_path_from_item_filename(row.filename), "data.raw")
    if not os.path.isfile(path):
        raise NotConvertible("its raw file (data.raw) is not in the filestore")
    if row.sha256 is not None and file_sha256(path) != row.sha256:
        raise NotConvertible(
            "its raw file (data.raw) does not match the SHA-256 stored for it"
        )
    return path


def _is_calibrated(props: dict) -> bool:
    return bool(props.get("mz_calibration"))


def _keys(streams: object) -> list[str]:
    return [str(stream.get("key")) for stream in usable_streams(streams)]


async def samples_of(sample_file_id: str) -> list[FileSample]:
    """Every sample of a file, in every batch and workspace."""
    async with async_session() as session:
        rows = await session.execute(
            select(
                SampleItem.sample_item_id,
                SampleItem.sample_item_name,
                SampleItem.sample_batch_id,
                SampleBatch.sample_batch_name,
                SampleItem.polarity,
                AcquisitionStream.stream_key,
            )
            .join(
                SampleBatch, SampleBatch.sample_batch_id == SampleItem.sample_batch_id
            )
            .outerjoin(
                AcquisitionStream, AcquisitionStream.stream_id == SampleItem.stream_id
            )
            .where(SampleItem.sample_file_id == sample_file_id)
            .order_by(SampleItem.sample_batch_id, SampleItem.sample_item_id)
        )
        return [FileSample(*row) for row in rows]


def expected_streams(census: list[dict]) -> StoreStreams:
    """A file's streams as its peak store will hold them, from its census
    alone: those the detection takes apart as the server is set now, and the
    map it stitches them by."""
    apart = peak_streams(census) if composites_scan_streams() else []
    return StoreStreams(
        streams=census,
        per_stream=[stream["key"] for stream in apart],
        stitch=stitch_map(apart) if apart else {},
    )


def _has_polarity(polarity: str, read: str | None) -> bool:
    """Whether a file of ``polarity`` holds all a sample reads of it."""
    return all(sign in polarity for sign in read or "")


def lost_samples(
    samples: list[FileSample], polarity: str, found: StoreStreams
) -> list[LostSample]:
    """The samples that read a polarity or a stream a file does not have.

    :param samples: The file's samples.
    :param polarity: The polarities the file has.
    :param found: Its streams. A sample can read one of the census, or the
        composite of a stitched polarity.
    """
    keys = {stream["key"] for stream in found.streams}
    keys.update(composite_key(stitched) for stitched in found.segments())
    lost = []
    for sample in samples:
        reads = []
        if not _has_polarity(polarity, sample.polarity):
            reads.append(f"polarity '{sample.polarity}'")
        if sample.stream_key is not None and sample.stream_key not in keys:
            reads.append(f"scan stream '{sample.stream_key}'")
        if reads:
            lost.append(LostSample(sample, " and ".join(reads)))
    return lost


# --- converting it -------------------------------------------------------------


async def reconvert(sample_file_id: str) -> Converted:
    """Convert a stored raw Orbitrap file again, in place.

    Runs to its end once started: a cancelled caller waits for it. The peak
    detection is in a thread nothing can stop, so a conversion cancelled
    around it would put back rows the thread then writes a store for.

    :param sample_file_id: The file.
    :return: What was done.
    :raises NotConvertible: See :func:`read_again`, and when the file's
        processing claim cannot be taken (:data:`BUSY`). Nothing changed.
    :raises NotPutBack: When it failed, and what it had changed could not
        all be put back.
    :raises NotFollowed: When it failed after writing the peak store.
    :raises Exception: Any other failure, with everything put back.
    """
    return await _to_its_end(sample_file_id, _reconvert(sample_file_id))


async def _to_its_end(sample_file_id: str, work: Coroutine[Any, Any, T]) -> T:
    """Await the conversion of a file, and when cancelled wait for it to end
    all the same.

    A cancelled caller reports nothing, so the log says which file it was,
    and whether it has to be converted again.
    """
    task = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        what = f"The conversion of file {sample_file_id}"
        runtime.logger.info(
            f"{what} was cancelled, but it cannot be stopped: waiting for its end"
        )
        await asyncio.wait([task])
        if not task.cancelled() and (error := task.exception()) is not None:
            ended = (
                "has to be run again"
                if isinstance(error, (NotPutBack, NotFollowed))
                else "left the file as it was"
            )
            runtime.logger.opt(exception=error).error(
                f"{what} failed after it was cancelled, and {ended}: {error}"
            )
        else:
            runtime.logger.info(f"{what} ran to its end")
        raise


async def _reconvert(sample_file_id: str) -> Converted:
    reading = await read_again(sample_file_id)
    with _only_conversion(reading.filename):
        claim = await claim_keeping_status(sample_file_id, CLAIM_DETAIL)
        if claim is None:
            raise NotConvertible(BUSY)
        try:
            converted = await _convert(reading)
        except asyncio.CancelledError:
            # Cancelled itself, by a second SIGINT (a first one waits for it,
            # ``_to_its_end``): its detection may go on writing in its thread,
            # so the file stays claimed, as a run that is killed leaves it
            raise
        except BaseException:
            await _release(claim)
            raise
        await _release(claim)
        return converted


async def _release(claim: HeldClaim) -> None:
    """Give a file back the status it had before its conversion claimed it,
    or say why it was not."""
    if not await release_claim(claim):
        runtime.logger.info(
            f"The processing status of file {claim.sample_file_id} was not put "
            "back after its conversion: another writer set one meanwhile, or it "
            "could not be written"
        )


@contextmanager
def _only_conversion(filename: str) -> Iterator[None]:
    """Hold a file for one conversion at a time, in whichever process.

    The detection lock does not cover it: a conversion drops the cached sum
    signals before its detection takes that, and writes the stream rows and
    the TIC after its detection has let go of it.

    :raises NotConvertible: When another conversion holds the file. It is not
        waited for, as it does the same work.
    """
    path = os.path.join(m_name.parse_path_from_item_filename(filename), "reconvert")
    # As ``mascope_file.io.zarr_write_lock``: a file lock tells processes
    # apart, and not the threads of one
    thread_lock = m_io.get_zarr_write_lock(path)
    if not thread_lock.acquire(blocking=False):
        raise NotConvertible("it is being converted again already")
    try:
        process_lock = m_io.get_zarr_process_lock(path)
        if not process_lock.acquire(blocking=False):
            raise NotConvertible("it is being converted again already")
        try:
            yield
        finally:
            process_lock.release()
    finally:
        thread_lock.release()


async def _convert(reading: Reading) -> Converted:
    sample_file_id, filename = reading.sample_file_id, reading.filename
    await asyncio.to_thread(drop_sum_signals, filename)
    outcome, functions, fitted = await _instrument_functions(reading)

    change = _Change(reading, outcome, fitted)
    await _write_store(filename, outcome, functions, change.make, change.put_back)
    await change.settle()

    try:
        found = await read_store_streams(filename)
        await sync_stream_rows(sample_file_id, found)
        # Whichever of the two stores is stitched: the TIC read before went
        # by the old one
        await change.refresh_tic()
        lost = lost_samples(
            await samples_of(sample_file_id), reading.read.polarity, found
        )
    except Exception as error:
        raise NotFollowed(
            "its peak store is written, but its stream rows or its samples' "
            f"TIC are not up to date: {error}"
        ) from error
    return Converted(reading, outcome, change.samples, lost)


def drop_sum_signals(filename: str) -> None:
    """Drop a file's cached sum signals, which are made again on request.

    Under the file's detection lock, which an m/z calibration holds while it
    moves them.
    """
    sample_path = m_name.parse_path_from_item_filename(filename)
    with m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)):
        for var in m_io.get_file_data_vars(sample_path):
            if not var.startswith("sum_signal"):
                continue
            path = m_name.filename_to_zarr_path(filename, var)
            with m_io.zarr_write_lock(path):
                m_io.remove_path(path)


async def _instrument_functions(
    reading: Reading,
) -> tuple[str, tuple | None, tuple | None]:
    """How a file is converted, and by which instrument functions.

    :return: :data:`PEAKS`, :data:`BLANK` or :data:`NO_MS1_SCANS`; the
        functions the peaks are detected with, None for a file without
        peaks; and the peak shape and resolution coefficients to record,
        None where no function was fitted.
    """
    if not reading.records_ms1:
        return NO_MS1_SCANS, None, None
    if reading.instrument_function_id is not None:
        return PEAKS, await read_instrument_functions(filename=reading.filename), None
    try:
        peakshape, coefficients, *functions = await asyncio.to_thread(
            fit_raw_instrument_config, reading.filename
        )
    except InsufficientPeaksError:
        return BLANK, None, None
    return PEAKS, tuple(functions), (peakshape, coefficients)


async def _write_store(
    filename: str,
    outcome: str,
    functions: tuple | None,
    before_write: Callable[[], Awaitable[None]],
    on_failure: Callable[[Exception], Awaitable[None]],
) -> None:
    """Write a file's peak store as its conversion does, and await
    ``before_write`` first, once its peaks are detected. When that or the
    write fails, await ``on_failure`` with the error. Both run under the
    file's detection lock."""
    if outcome == PEAKS:
        await rebuild._detect_and_write(
            filename,
            functions,
            before_write,
            per_stream=composites_scan_streams(),
            on_failure=on_failure,
        )
        return

    loop = asyncio.get_running_loop()
    # With no MS1 scan, the store's axis is that of every scan there is
    scan_type = None if outcome == NO_MS1_SCANS else "Ms"

    def write_empty() -> None:
        # Under the lock a detection holds, as an m/z calibration waits for it
        with m_io.zarr_write_lock(m_io.peak_detection_lock_path(filename)):
            try:
                asyncio.run_coroutine_threadsafe(before_write(), loop).result()
                write_empty_peak_timeseries(filename, scan_type=scan_type)
            except Exception as error:
                asyncio.run_coroutine_threadsafe(on_failure(error), loop).result()
                raise

    await asyncio.to_thread(write_empty)


# --- what is changed before the store is written, and put back -----------------


@dataclass(frozen=True)
class _Before:
    """What is changed before the store is written, as it was."""

    props: dict
    #: The row's columns, :data:`ROW_FIELDS` and ``instrument_function_id``.
    row: dict[str, Any]
    #: The TIC of every sample that stores one, by its id.
    tics: dict[str, float]
    #: The status of every batch holding a sample, by its id.
    statuses: dict[str, str]
    #: Every match of the samples, by table.
    matches: list[tuple[Any, list[dict]]]
    ms2_groups: list[dict]
    #: Whether the file had an MS2 store, which is then copied beside it.
    had_ms2_store: bool


class PutBack:
    """What is changed of a file before its new peak store is written, and how
    it is put back when one of the steps, or the write, fails.

    For a conversion of the file (:class:`_Change`) and for a rebuild of its
    peak store (``db.scripts.rebuild_stale_peak_stores``). Recorded, changed
    and put back under the file's detection lock.

    :param sample_file_id: The file.
    :param filename: Its stored name.
    """

    def __init__(self, sample_file_id: str, filename: str):
        self.sample_file_id = sample_file_id
        self.filename = filename
        self._item_ids: list[str] = []
        self._batch_ids: list[str] = []
        self._before: _Before | None = None
        # What was written, and the steps begun: only those are put back. One
        # not begun has changed nothing, and what differs is someone else's.
        self._props: dict[str, Any] = {}
        self._row: dict[str, Any] = {}
        self._function_id: str | None = None
        self._begun: set[str] = set()

    async def record(self, item_ids: list[str], batch_ids: list[str]) -> None:
        """Record the file as it is, before the first step.

        :param item_ids: The samples whose matches will be removed.
        :param batch_ids: The batches that will be set to ``rematch``.
        """
        self._item_ids, self._batch_ids = item_ids, batch_ids
        self._before = await self._record()

    def begin(self, step: str) -> None:
        """Say that a step begins: ``tic``, ``ms2``, ``statuses`` or
        ``matches``."""
        self._begun.add(step)

    async def _record(self) -> _Before:
        file_id, filename = self.sample_file_id, self.filename
        async with async_session() as session:
            row = await session.get(SampleFile, file_id)
            if row is None:
                raise NotConvertible("it was deleted while its peaks were detected")
            columns = {
                name: getattr(row, name)
                for name in (*ROW_FIELDS, "instrument_function_id")
            }
            tics = dict(
                (
                    await session.execute(
                        select(SampleItem.sample_item_id, SampleItem.tic).where(
                            SampleItem.sample_file_id == file_id,
                            SampleItem.tic.is_not(None),
                        )
                    )
                ).all()
            )
            statuses = dict(
                (
                    await session.execute(
                        select(SampleBatch.sample_batch_id, SampleBatch.status).where(
                            SampleBatch.sample_batch_id.in_(self._batch_ids)
                        )
                    )
                ).all()
            )
            matches = [
                (
                    table,
                    await _rows(
                        session, table, table.c.sample_item_id.in_(self._item_ids)
                    ),
                )
                for table in _MATCH_TABLES
            ]
            groups = Ms2Group.__table__
            ms2_groups = await _rows(
                session, groups, groups.c.sample_file_id == file_id
            )
        return _Before(
            props=await asyncio.to_thread(m_io.read_props, filename),
            row=columns,
            tics=tics,
            statuses=statuses,
            matches=matches,
            ms2_groups=ms2_groups,
            had_ms2_store=await asyncio.to_thread(_copy_ms2_store, filename),
        )

    async def put_back(self, error: Exception) -> None:
        """Put back what the steps changed, after ``error`` stopped them or
        the write of the store. Under the file's detection lock, which the
        caller holds and nothing here may take.

        :raises NotPutBack: When not all of it could be.
        """
        before = self._before
        if before is None:  # nothing was changed yet
            await self.settle()
            return
        # Each on its own: a full disk is no reason to leave the samples
        # without their matches
        failures = []
        for what, put_back in (
            ("rows", self._put_back_rows(before)),
            ("files", asyncio.to_thread(self._put_back_files, before)),
        ):
            try:
                await put_back
            except Exception as failure:
                runtime.logger.opt(exception=failure).info(
                    f"Could not put back the {what} of {self.filename}"
                )
                failures.append(f"its {what} ({failure})")
        if failures:
            raise NotPutBack(
                f"it failed ({error}), and what it had changed could not all "
                f"be put back: {' and '.join(failures)}"
            ) from error
        await self.settle()

    def _put_back_files(self, before: _Before) -> None:
        """Put back the MS2 store and the props."""
        filename = self.filename
        if "ms2" in self._begun:
            path = m_ms2_store.store_path(filename)
            with m_io.zarr_write_lock(path):
                m_io.remove_path(path)
                if before.had_ms2_store:
                    os.replace(_ms2_copy(filename), path)

        # ``compute_peaks`` puts back the decision it recorded, except in a
        # file with no store, whose first store is to follow it. That one is
        # not written, so the decision goes back here.
        names = [*self._props, PER_STREAM_PROP]
        if "ms2" in self._begun:
            names.append("ms2_store")
        _put_back_props(filename, before.props, names)

    async def _put_back_rows(self, before: _Before) -> None:
        """Put back the rows, in one transaction."""
        file_id = self.sample_file_id
        async with async_session() as session:
            if "matches" in self._begun:
                await acquire_match_write_locks(session, self._item_ids)
            row = await session.get(SampleFile, file_id, with_for_update=True)
            if row is None:
                return  # deleted since, and all of this with it
            for name, value in self._row.items():
                if getattr(row, name) == value:
                    setattr(row, name, before.row[name])
            # Before the function goes, which would clear the column itself
            await session.flush()
            if self._function_id is not None:
                await session.execute(
                    delete(InstrumentFunction).where(
                        InstrumentFunction.instrument_function_id == self._function_id
                    )
                )
            if "tic" in self._begun:
                for item_id, tic in before.tics.items():
                    await session.execute(
                        update(SampleItem)
                        .where(SampleItem.sample_item_id == item_id)
                        .values(tic=tic)
                    )
            if "ms2" in self._begun:
                await session.execute(
                    delete(Ms2Group).where(Ms2Group.sample_file_id == file_id)
                )
                if before.ms2_groups:
                    await session.execute(insert(Ms2Group.__table__), before.ms2_groups)
            if "statuses" in self._begun:
                for batch_id, status in before.statuses.items():
                    if status == "processing":
                        # The run that held the batch may have ended since,
                        # and a rematch refuses a batch at this status.
                        # ``reset_stuck_processing_batches`` leaves it at
                        # ``rematch`` too.
                        continue
                    await session.execute(
                        update(SampleBatch)
                        .where(
                            SampleBatch.sample_batch_id == batch_id,
                            SampleBatch.status == "rematch",
                        )
                        .values(status=status)
                    )
            if "matches" in self._begun:
                for table, rows in before.matches:
                    if rows:
                        await session.execute(
                            pg_insert(table).on_conflict_do_nothing(), rows
                        )
            await session.commit()

    async def settle(self) -> None:
        """Drop the copy of the MS2 store, once it is not to be put back."""
        copy = _ms2_copy(self.filename)
        try:
            await asyncio.to_thread(m_io.remove_path, copy)
        except OSError:
            # Nothing reads it, and the file's next conversion removes it
            runtime.logger.opt(exception=True).info(f"Could not remove {copy}")


class _Change(PutBack):
    """The steps between a file's detected peaks and its new peak store.

    :param reading: The file as it was read again.
    :param outcome: How it is converted.
    :param fitted: The peak shape and resolution coefficients of an
        instrument function fitted for it, None where none was.
    """

    def __init__(self, reading: Reading, outcome: str, fitted: tuple | None):
        super().__init__(reading.sample_file_id, reading.filename)
        self.reading = reading
        self.outcome = outcome
        self.fitted = fitted
        #: The file's samples when the steps ran: a copy can have been made
        #: while its peaks were detected.
        self.samples: list[FileSample] = []

    async def make(self) -> None:
        """Take every step, after recording what each of them changes."""
        self.samples = await samples_of(self.sample_file_id)
        item_ids = [sample.sample_item_id for sample in self.samples]
        batch_ids = batches_of(self.samples)
        await self.record(item_ids, batch_ids)

        # Read under the detection lock, so no calibration comes between
        calibrated = _is_calibrated(self._before.props)
        kept = CALIBRATED_FIELDS if calibrated else ()
        props = {**self.reading.fields, "instrument_type": ORBITRAP}
        self._props = {name: value for name, value in props.items() if name not in kept}
        await asyncio.to_thread(m_io.update_props, self.filename, self._props)
        await self._write_row(
            {name: props[name] for name in ROW_FIELDS if name not in kept}
        )
        self.begin("tic")
        await self.refresh_tic()
        self.begin("ms2")
        await self._write_ms2()
        if self.samples:
            self.begin("statuses")
            await rebuild._queue_rematch(batch_ids)
            self.begin("matches")
            await rebuild._remove_matches(item_ids)

    async def refresh_tic(self) -> None:
        """Read the samples' TIC again, but for a polarity the file no
        longer has: it holds no scan to read one from."""
        gone = {
            sample.polarity
            for sample in self.samples
            if not _has_polarity(self.reading.read.polarity, sample.polarity)
        }
        await rebuild._refresh_tic(
            self.reading.sample_file_id, self.reading.filename, skip=gone
        )

    async def _write_row(self, columns: dict[str, Any]) -> None:
        """Write the row's columns, with the id of a function fitted for the
        file. One with no MS1 scan has none, as at conversion."""
        async with async_session() as session:
            row = await session.get(SampleFile, self.reading.sample_file_id)
            if row is None:
                raise NotConvertible("it was deleted while it was being converted")
            function_id = None
            if self.fitted is not None:
                peakshape, coefficients = self.fitted
                function_id = gen_id(32)
                session.add(
                    InstrumentFunction(
                        instrument_function_id=function_id,
                        instrument=row.instrument,
                        instrument_id=await instrument_id_for(session, row.instrument),
                        method_file=columns["method_file"],
                        datetime_utc=row.datetime_utc,
                        peakshape=peakshape.model_dump(),
                        resolution_function=coefficients,
                    )
                )
                await session.flush()
            if self.fitted is not None or self.outcome == NO_MS1_SCANS:
                columns = {**columns, "instrument_function_id": function_id}
            # Through the ORM: assigning the range sets the row's m/z bounds
            for name, value in columns.items():
                setattr(row, name, value)
            await session.commit()
        self._row, self._function_id = columns, function_id

    async def _write_ms2(self) -> None:
        """Write the file's MS2 store by its new census, or remove it, and
        list its groups."""
        filename = self.reading.filename
        try:
            await asyncio.to_thread(m_ms2_store.refresh_ms2_store, filename)
        except Exception:
            # As at conversion. The store it has is the old conversion's.
            runtime.logger.exception(
                f"Could not write the MS2 store of {filename}; its MS2 routes "
                "read the raw file"
            )
            await asyncio.to_thread(m_ms2_store.remove_ms2_store, filename)
        await write_ms2_inventory(self.reading.sample_file_id, filename)


def _put_back_props(filename: str, before: dict, names: list[str]) -> None:
    """Put entries of a file's props back to what ``before`` held of them, but
    for those of an m/z calibration applied since."""
    written = m_io.read_props(filename)
    now = dict(written)
    for name in names:
        if name in CALIBRATED_FIELDS and _is_calibrated(written):
            continue
        if name in before:
            now[name] = before[name]
        else:
            now.pop(name, None)
    if now != written:
        m_io.write_props(filename, now)


async def _rows(session, table, condition) -> list[dict]:
    """The rows of a table that meet a condition, each as a dict."""
    result = await session.execute(select(table).where(condition))
    return [dict(row) for row in result.mappings()]


def _ms2_copy(filename: str) -> str:
    """Where a file's MS2 store is copied to."""
    return m_ms2_store.store_path(filename) + _KEPT_SUFFIX


def _copy_ms2_store(filename: str) -> bool:
    """Copy a file's MS2 store beside it, so that it can be put back.

    :return: Whether the file has one.
    """
    path = m_ms2_store.store_path(filename)
    with m_io.zarr_write_lock(path):
        m_io.remove_path(_ms2_copy(filename))  # a stopped conversion's
        if not os.path.exists(path):
            return False
        shutil.copytree(path, _ms2_copy(filename))
    return True
