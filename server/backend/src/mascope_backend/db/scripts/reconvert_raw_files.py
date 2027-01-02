"""
Maintenance script to convert stored raw Orbitrap files again, in place,
keeping every sample.

Conversion is the only step that reads what a raw Orbitrap file's scan events
say: its polarity, range and length, its scan-stream census, its MS2 store
and its peaks. Nothing reads them again, so a file converted before a fix to
the reader keeps what the old reader made of it. Re-processing cannot repair
such a file: it stops at a polarity no mode matches, or runs on the stored
peaks. Deleting it and uploading it again loses its uploader, and takes its
samples out of every batch they were copied into.

This converts a file again from the raw file kept beside its stores, with the
reader of the release it runs in (``mascope_backend.file_converter.reconvert``
says what is written and in which order):

- **What is written.** The file's polarity, range, length and method, its
  census and the rest of its ``.props``, its MS2 store, its peaks and its
  stream rows. A blank gets an instrument function fitted first. One with too
  few peaks for that stays blank, and is reported so. A calibrated file keeps
  its m/z calibration and the range that came with it.
- **What is kept.** The file's id, name, acquisition time and time zone,
  SHA-256, source name, acquisition record and uploader, and every sample of
  it, in every batch and workspace.
- **What follows for the samples.** Their TIC is read again, every match of
  them is removed, and every batch holding one is set to ``rematch``. One
  already waiting on ``recalibrate`` keeps it. Rematch those batches
  afterwards: their status icon, **Refresh matches**, or a dataset's rematch.
- **A sample that reads a polarity or a scan stream the file no longer has**
  is kept as it is, and named with its batch. It is neither deleted nor bound
  to anything else: that is for a person to decide.
- **A file with no samples** is named too. It has most likely been waiting
  for a chemistry, and is left for a person to re-process: the script runs no
  pipeline and binds no chemistry.

**Which files.** One of the two, and the script refuses to run with neither
or both:

- ``SAMPLE_FILE_IDS=<id>,<id>``: these files, in this order;
- ``BLANK_CENTROID=1``: every file with an empty peak store whose census
  holds a centroid MS1 stream, newest first. A reader that found no profile
  in such a file stored it as a blank. A file with no census is not among
  them: ``backfill_scan_stream_census`` writes it one.

A file is refused, and nothing of it changes, when it is not a raw Orbitrap
file, when its raw file (``data.raw``) is missing or does not match the
SHA-256 stored for it, or when its processing is queued or under way. A file
with no stored SHA-256 is converted, and the report says it was not checked.

**The file's processing claim.** A conversion holds it, as Re-process and the
pipeline do, so neither starts on the file meanwhile, and the file shows as
queued. Once the conversion ends, whichever way, the file gets back the
status it had, unless another writer has set one since. A run that is killed
leaves the file queued: the next start of the backend marks it failed, and a
later claim takes it over after a day. A dry run takes no claim, and names a
file whose processing is queued or under way as refused all the same.

``RECONVERT_LIMIT`` caps how many files one run converts. A file that is
refused, fails or stays blank does not count, so such files never hold back
the ones after them. A capped run says what it left.

A file that fails is named and left as it was, and the run goes on. Only a
batch that was ``processing`` is not put back: it stays at ``rematch``, since
its run may have ended meanwhile. Two kinds of failure are not left so, and
each is named as what it is: one whose changes could not all be put back, and
one that failed after its peak store was written. Convert both again: a
conversion starts from the raw file whatever state the rest is in.

**Stopping.** On a production server, Ctrl+C does not stop a run. The runner
starts the script in the backend container through ``docker exec``, which
passes no signal on: Ctrl+C, or the terminal or SSH session going away, only
ends the command. The run goes on through every file that is left, and its
report still goes to the backend's log file. ``RECONVERT_LIMIT`` keeps a run
short. To stop one, send it one SIGINT in the container (``docker exec
<backend container> pkill -INT -f reconvert_raw_files``). It finishes the
file under way and starts no other, without a summary. The log names that
file at once, and at its end says how it went and whether to convert it
again. A second SIGINT still waits for the peak detection under way, but the
file is then neither finished nor put back. It can be left partly changed,
and the log does not say so: convert it again.

``DRY_RUN=1`` reads the same files and writes nothing. For each it prints the
stored and the newly read polarity, range, length and census streams, the ids
of the samples and batches a run would touch, and the samples that read what
the file no longer has.

**Undoing it.** The pre-script ``pg_dump`` covers the rows, the matches, the
TICs and the batch statuses. The stores and ``.props`` are in the filestore,
and are made from the raw file, which the script only reads.

Usage:
    SAMPLE_FILE_IDS=<id>,<id> DRY_RUN=1 mascope prod db script run reconvert_raw_files
    SAMPLE_FILE_IDS=<id>,<id> mascope prod db script run reconvert_raw_files

    BLANK_CENTROID=1 DRY_RUN=1 mascope prod db script run reconvert_raw_files
    BLANK_CENTROID=1 RECONVERT_LIMIT=50 mascope prod db script run reconvert_raw_files

    python -m mascope_backend.db.scripts.reconvert_raw_files

Date: 2026-12-01
"""

import asyncio
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import select

import mascope_file.io as m_io
from mascope_backend.db import SampleFile, async_session, configure_database_engine
from mascope_backend.file_converter.reconvert import (
    BLANK,
    NO_MS1_SCANS,
    ORBITRAP,
    Converted,
    Described,
    FileSample,
    LostSample,
    NotConvertible,
    NotFollowed,
    NotPutBack,
    Reading,
    batches_of,
    read_again,
    reconvert,
)
from mascope_backend.method_keys import usable_streams
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import without_audience


#: Files whose props and store are looked at at once, and per gathered batch,
#: to list the files of ``BLANK_CENTROID=1``: small local reads, on a server
#: that keeps serving and can hold six figures of files.
_LOOK_CONCURRENCY = 16
_LOOK_BATCH = 2000


class BadSelection(ValueError):
    """The files to convert were named in no way, or in two."""


class BadLimit(ValueError):
    """``RECONVERT_LIMIT`` was set to something that is not a bound."""


# --- which files ---------------------------------------------------------------


def _file_ids() -> list[str]:
    """The ids ``SAMPLE_FILE_IDS`` names, each once, in its order."""
    named = (os.environ.get("SAMPLE_FILE_IDS") or "").split(",")
    return list(dict.fromkeys(name.strip() for name in named if name.strip()))


def _limit() -> int | None:
    """How many files one run may convert, from ``RECONVERT_LIMIT``.

    :raises BadLimit: The variable is set to something that is not a
        positive whole number: an operator who set it wanted a bounded run.
    """
    raw = os.environ.get("RECONVERT_LIMIT")
    if not raw:
        return None
    try:
        limit = int(raw)
    except ValueError:
        limit = 0
    if limit <= 0:
        raise BadLimit(
            f"RECONVERT_LIMIT={raw!r} is not a positive whole number. Unset it "
            "to convert every file."
        )
    return limit


def _is_centroid_ms1(stream: dict) -> bool:
    signature = stream["signature"]
    return signature.get("ms_order") == 1 and signature.get("data_type") == "c"


def is_blank_centroid(filename: str) -> bool:
    """Whether a file has an empty peak store and a census that holds a
    centroid MS1 stream (``BLANK_CENTROID=1``).

    :param filename: The sample file's stored name.
    :raises Exception: If its props or its store cannot be read.
    """
    streams = usable_streams(m_io.read_props(filename).get("scan_streams"))
    # The store is opened for these few alone
    if not any(_is_centroid_ms1(stream) for stream in streams):
        return False
    try:
        store = m_io.load_array(filename, "peak_timeseries")
    except FileNotFoundError:
        return False
    return store.mz.size == 0


async def _orbitrap_files() -> list[tuple[str, str]]:
    """Every Orbitrap file's id and name, newest first."""
    async with async_session() as session:
        rows = await session.execute(
            select(SampleFile.sample_file_id, SampleFile.filename)
            .where(SampleFile.instrument_type == ORBITRAP)
            .order_by(SampleFile.datetime_utc.desc(), SampleFile.filename.desc())
        )
        return [tuple(row) for row in rows]


async def blank_centroid_files(
    files: list[tuple[str, str]],
    is_one: Callable[[str], bool] = is_blank_centroid,
) -> tuple[list[str], int]:
    """The files of ``BLANK_CENTROID=1`` among these, in their order.

    :param files: Ids and names, as :func:`_orbitrap_files` gives them.
    :param is_one: :func:`is_blank_centroid`, or a stand-in.
    :return: Their ids, and how many files could not be read.
    """
    gate = asyncio.Semaphore(_LOOK_CONCURRENCY)

    async def look(filename: str) -> bool | None:
        async with gate:
            try:
                return await asyncio.to_thread(is_one, filename)
            except Exception as exc:  # noqa: BLE001 - one file, never the run
                runtime.logger.info(f"  {filename}: could not be read: {exc}")
                return None

    ids: list[str] = []
    unreadable = 0
    for start in range(0, len(files), _LOOK_BATCH):
        batch = files[start : start + _LOOK_BATCH]
        found = await asyncio.gather(*(look(filename) for _, filename in batch))
        unreadable += found.count(None)
        ids += [file_id for (file_id, _), one in zip(batch, found) if one]
    return ids, unreadable


# --- the report, file by file --------------------------------------------------


def _sample_line(lost: LostSample) -> str:
    sample: FileSample = lost.sample
    return (
        f"    sample {sample.sample_item_id} ('{sample.sample_item_name}') in batch "
        f"{sample.sample_batch_id} ('{sample.sample_batch_name}') reads {lost.reads}, "
        "which the file does not have now: it is kept as it is"
    )


def _change_lines(stored: Described, read: Described) -> list[str]:
    def streams(described: Described) -> str:
        return "; ".join(described.streams) or "none"

    return [
        f"    polarity: {stored.polarity} stored, {read.polarity} read",
        f"    range: {list(stored.range)} stored, {list(read.range)} read",
        f"    length: {stored.length} s stored, {read.length} s read",
        f"    census streams stored: {streams(stored)}",
        f"    census streams read: {streams(read)}",
    ]


def report_lines(
    reading: Reading,
    samples: list[FileSample],
    lost: list[LostSample],
    outcome: str | None = None,
) -> list[str]:
    """What a run says of one file, under the line that names it.

    :param reading: The file as it was read again.
    :param samples: Its samples.
    :param lost: Those that read what it does not have now.
    :param outcome: How it was converted; None in a dry run.
    """
    done = outcome is not None
    lines = _change_lines(reading.stored, reading.read)
    if reading.calibrated:
        lines.append(
            "    it has an m/z calibration, which is kept with the range that "
            "came with it"
        )
    if not reading.hash_checked:
        lines.append("    no SHA-256 is stored for it, so its raw file is unchecked")
    if outcome == BLANK:
        lines.append(
            "    it has too few peaks to fit an instrument function and stays blank"
        )
    elif outcome == NO_MS1_SCANS or not reading.records_ms1:
        lines.append("    it holds no MS1 scans, so it has no peaks")
    elif reading.instrument_function_id is None:
        lines.append(
            "    it was a blank: an instrument function "
            + ("was fitted" if done else "would be fitted")
        )
    if samples:
        item_ids = [sample.sample_item_id for sample in samples]
        batch_ids = batches_of(samples)
        lines += [
            f"    {len(item_ids)} sample(s) {'had' if done else 'would have'} "
            f"their matches removed: {', '.join(item_ids)}",
            f"    {len(batch_ids)} batch(es) {'were' if done else 'would be'} "
            f"set to rematch: {', '.join(batch_ids)}",
        ]
    else:
        lines.append("    it has no samples: re-process it to bind its chemistry")
    return lines + [_sample_line(one) for one in lost]


# --- the run -------------------------------------------------------------------


@dataclass
class Outcome:
    """What a run did, file by file."""

    #: Files converted, or to be converted in a dry run. A file that stays
    #: blank is in :attr:`blank` instead.
    converted: list[str] = field(default_factory=list)
    blank: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    #: Files that failed and were left as they were.
    failed: list[str] = field(default_factory=list)
    #: Files that failed and were not: see :class:`NotPutBack` and
    #: :class:`NotFollowed`.
    changed: list[str] = field(default_factory=list)
    #: Files a capped run did not come to.
    left: list[str] = field(default_factory=list)
    #: Converted files with no samples, for a person to re-process.
    unsampled: list[str] = field(default_factory=list)
    samples: set[str] = field(default_factory=set)
    batches: set[str] = field(default_factory=set)
    lost: list[LostSample] = field(default_factory=list)


async def convert_all(
    file_ids: list[str],
    read: Callable[[str], Awaitable[Reading]],
    convert: Callable[[str], Awaitable[Converted]] | None,
    limit: int | None = None,
) -> Outcome:
    """Convert files again, one at a time, or only read them.

    One at a time: a detection reads the whole raw file, on a server that
    keeps serving and ingesting.

    :param file_ids: The files, in the order they are taken.
    :param read: :func:`read_again`, or a stand-in: what a dry run does.
    :param convert: :func:`reconvert`, or a stand-in; None for a dry run.
    :param limit: Stop once this many files are converted, or would be.
    :return: What was done.
    """
    outcome = Outcome()
    for position, file_id in enumerate(file_ids):
        if limit is not None and len(outcome.converted) >= limit:
            outcome.left = file_ids[position:]
            break
        head = f"[{position + 1}/{len(file_ids)}]  {file_id}"
        kind = None
        try:
            if convert is None:
                reading = await read(file_id)
                samples, lost = reading.samples, reading.lost
            else:
                done = await convert(file_id)
                reading, samples, lost = done.reading, done.samples, done.lost
                kind = done.outcome
        except NotConvertible as exc:
            outcome.refused.append(file_id)
            runtime.logger.info(f"{head}: refused: {exc}")
            continue
        except (NotPutBack, NotFollowed) as exc:
            outcome.changed.append(file_id)
            runtime.logger.opt(exception=exc).error(
                f"{head}: FAILED, and not left as it was: {exc}"
            )
            continue
        except Exception as exc:  # noqa: BLE001 - one file, never the run
            outcome.failed.append(file_id)
            runtime.logger.opt(exception=exc).info(
                f"{head}: failed, and left as it was: {exc}"
            )
            continue

        said = "would be converted again" if convert is None else "converted again"
        runtime.logger.info(f"{head}  {reading.filename}: {said}")
        for line in report_lines(reading, samples, lost, kind):
            runtime.logger.info(line)
        (outcome.blank if kind == BLANK else outcome.converted).append(file_id)
        if not samples:
            outcome.unsampled.append(file_id)
        outcome.samples.update(sample.sample_item_id for sample in samples)
        outcome.batches.update(batches_of(samples))
        outcome.lost += lost
    return outcome


def _summarise(
    outcome: Outcome, dry_run: bool, limit: int | None, listed: bool
) -> None:
    """Say what the run did.

    :param listed: Whether the files were found by ``BLANK_CENTROID=1``,
        which finds the ones left again by itself.
    """

    def ids(file_ids: list[str]) -> str:
        return ",".join(file_ids)

    log = runtime.logger
    log.info("=" * 80)
    log.info("CONVERT RAW FILES AGAIN COMPLETE" + (" (DRY RUN)" if dry_run else ""))
    log.info(
        f"{'Would convert' if dry_run else 'Converted'}: {len(outcome.converted)}, "
        f"still blank: {len(outcome.blank)}, refused: {len(outcome.refused)}, "
        f"failed: {len(outcome.failed) + len(outcome.changed)}"
    )
    log.info(
        f"Samples {'to have' if dry_run else 'that had'} their matches removed: "
        f"{len(outcome.samples)}; batches {'to set' if dry_run else 'set'} to "
        f"rematch: {len(outcome.batches)}"
    )
    if outcome.batches and not dry_run:
        log.info(
            "  Rematch them (their status icon, Refresh matches, or a "
            "dataset's rematch) to match their samples on the new peaks."
        )
    if outcome.lost:
        log.info(
            f"Samples that read what their file does not have now: "
            f"{len(outcome.lost)}. They are kept as they are, and are named above."
        )
    if outcome.unsampled:
        log.info(
            f"Files with no samples, to re-process: {len(outcome.unsampled)}: "
            f"{ids(outcome.unsampled)}"
        )
    if outcome.refused:
        log.warning(f"Refused, and unchanged: {ids(outcome.refused)}")
    if outcome.failed:
        log.warning(
            "Failed, and left as they were; each names its cause above: "
            f"{ids(outcome.failed)}"
        )
    if outcome.changed:
        log.error(
            "Failed, and NOT left as they were. Convert them again: "
            f"SAMPLE_FILE_IDS={ids(outcome.changed)}"
        )
    if outcome.left:
        log.info(
            f"RECONVERT_LIMIT={limit} left {len(outcome.left)} file(s) for later: "
            + (
                "run this again"
                if listed and not dry_run
                else f"SAMPLE_FILE_IDS={ids(outcome.left)}"
            )
        )
    log.info("=" * 80)


async def run() -> None:
    """Convert the files asked for again, or say what that would do."""
    dry_run = os.environ.get("DRY_RUN") == "1"
    file_ids = _file_ids()
    listed = os.environ.get("BLANK_CENTROID") == "1"
    if listed == bool(file_ids):
        raise BadSelection(
            "Name the files to convert again in one way: SAMPLE_FILE_IDS=<id>,<id>, "
            "or BLANK_CENTROID=1 for the blanks whose MS1 scans store centroids."
        )
    limit = _limit()
    await configure_database_engine()

    if listed:
        files = await _orbitrap_files()
        file_ids, unreadable = await blank_centroid_files(files)
        runtime.logger.info(
            f"Orbitrap files: {len(files)}, with an empty peak store and a "
            f"centroid MS1 stream: {len(file_ids)}, unreadable: {unreadable}"
        )
    if not file_ids:
        runtime.logger.info("No file to convert again.")
        return
    if dry_run:
        runtime.logger.info("DRY_RUN=1: nothing is written")

    outcome = await convert_all(
        file_ids, read_again, None if dry_run else reconvert, limit
    )
    _summarise(outcome, dry_run, limit, listed)


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    # Importing the converter's code made this process's log the converter's.
    # It is the backend's, as every script's is.
    runtime.logging.configure()
    try:
        # Nobody asked for this run in the app, so nobody is told: the match
        # removals have no user to report to, and say so at DEBUG
        with without_audience():
            asyncio.run(run())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
