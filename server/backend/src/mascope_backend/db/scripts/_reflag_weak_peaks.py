"""
What the scripts that flag stored peaks weak again, in place, share.

``reflag_orbitrap_weak_peaks`` and ``reflag_tof_weak_peaks`` each compute the
weak flag of the stores written before a rule changed, as a detection would
set it now. How they compute it is theirs. How a run goes is the same, and is
here:

* **Which files.** The instrument class's files, newest first, whose store
  has not been read under the rule's parameters (:func:`is_current`), of the
  kind the script reads, with a peak store (:func:`survey`). A run reads at
  most ``REFLAG_LIMIT`` of them (:func:`limit`).
* **The record.** Every file read is recorded in its ``.props`` under the
  script's own field, with the rule's parameters and what came of it:
  changed, current, unreadable, or refused with the reason. A later run
  moves past it; ``REFLAG_RETRY=1`` reads again the files that could not be
  read or were refused.
* **The order of the writes** (:func:`reflag`). A file whose flag changes has
  every batch holding one of its samples set to ``rematch``, then every match
  of those samples removed, then its store written, under its detection lock
  and only where it still holds what the flag was computed from (``Moved``
  otherwise). A run that stops before the write leaves nothing worse than a
  rematch on the same peaks, and the file is read again.
* **The dry run** passes no writer, and writes nothing.

No ``main``: the script runners list only modules that have one, and this
name's leading underscore keeps it out of the container's listing too.
"""

import asyncio
import math
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

import numpy as np
from sqlalchemy import text

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_backend.db import async_session
from mascope_backend.runtime import runtime


#: What a file's read came to, as its record says it.
CHANGED = "changed"
CURRENT = "current"
UNREADABLE = "unreadable"
REFUSED = "refused"

#: Props read at once while surveying: small local JSON loads.
_PROPS_CONCURRENCY = 16

#: Stores read at once. A store's flag is seconds to a minute of numpy, so
#: this is about the load a run puts on a server that is also ingesting.
_READ_CONCURRENCY = 2

#: Files surveyed, and read, per gathered batch.
_SURVEY_BATCH = 2000
_READ_BATCH = 50

#: A progress line every this many files read.
_PROGRESS_EVERY = 200

#: Read failures logged with a traceback.
_TRACEBACK_LIMIT = 3

#: Every file of an instrument class, newest first: a bounded run reaches the
#: files a person is most likely to be looking at.
_CANDIDATES_SQL = """
    SELECT sf.sample_file_id AS sample_file_id, sf.filename AS filename,
           sf.instrument AS instrument
    FROM sample_file sf
    WHERE sf.instrument_type = :instrument_type
    ORDER BY sf.datetime_utc DESC, sf.filename DESC
"""


class BadLimit(ValueError):
    """``REFLAG_LIMIT`` was set to something that is not a bound."""


class Moved(RuntimeError):
    """The store changed between the read and the write."""


@dataclass(frozen=True)
class Refused:
    """A store the script will not flag, and why: what a run counts by its
    ``reason`` and logs with its ``detail``."""

    reason: str
    detail: str


def same(first: dict, second: dict) -> bool:
    """Whether two snapshots of a store hold the same: arrays element by
    element, a NaN equal to a NaN, and anything else by ``==``."""
    if first.keys() != second.keys():
        return False
    for name, a in first.items():
        b = second[name]
        if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
            if not (
                isinstance(a, np.ndarray)
                and isinstance(b, np.ndarray)
                and np.array_equal(a, b, equal_nan=a.dtype.kind in "fc")
            ):
                return False
        elif a != b:
            return False
    return True


def record_of(
    parameters: dict, result: str, found=None, extra: dict | None = None
) -> dict:
    """A file's record: when it was read, under which parameters, what came of
    it, and for a changed or refused one, how or why."""
    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "rule": parameters,
        "result": result,
    }
    if isinstance(found, Refused):
        record["reason"] = found.reason
        record["detail"] = found.detail
    elif found is not None:
        record["turned_weak"] = found.turned_weak
        record["turned_kept"] = found.turned_kept
    if extra:
        record.update(extra)
    return record


def is_current(props: dict, field: str, parameters: dict, retry: bool) -> bool:
    """Whether a file was read under the rule of this build already.

    :param props: Its ``.props``.
    :param field: The props field the script records in.
    :param parameters: The rule's parameters, as a record holds them.
    :param retry: Whether a file that could not be read, or was refused, is
        read again.
    """
    record = props.get(field)
    if not isinstance(record, dict) or record.get("rule") != parameters:
        return False
    return not (retry and record.get("result") in (UNREADABLE, REFUSED))


def load_store(filename: str):
    """A file's whole peak store, or None where it has none."""
    try:
        return m_io.load_array(filename, var="peak_timeseries")
    except FileNotFoundError:
        return None


def has_store(filename: str) -> bool:
    """Whether a file has a peak store, asked without opening it."""
    return os.path.exists(m_name.filename_to_zarr_path(filename, "peak_timeseries"))


def read_props(filename: str) -> dict | None:
    try:
        return m_io.read_props(filename)
    except Exception:  # noqa: BLE001
        return None


async def candidates(instrument_type: str) -> list[dict]:
    """Every file of an instrument class, newest first."""
    async with async_session() as session:
        result = await session.execute(
            text(_CANDIDATES_SQL), {"instrument_type": instrument_type}
        )
        return [dict(row._mapping) for row in result]


async def samples_of(sample_file_id: str) -> tuple[list[str], list[str]]:
    """The samples of one file, and the batches holding them."""
    from mascope_backend.api.controllers.sample.lib.fetch_affected_sample_data import (
        fetch_affected_sample_data,
    )

    affected = await fetch_affected_sample_data(sample_file_ids=[sample_file_id])
    return affected.affected_sample_item_ids, affected.affected_sample_batch_ids


async def remove_matches(sample_item_ids: list[str]) -> None:
    """Remove every match of the samples, as a calibration apply removes
    those of its file's samples: a rematch of a batch in ``rematch``
    (its status icon, **Refresh matches**) computes only the matches a
    sample lacks, and would keep those made on the peaks now weak."""
    from mascope_backend.api.controllers.match.match_controller import (
        match_remove_sample,
    )

    for sample_item_id in sample_item_ids:
        await match_remove_sample(
            sample_item_id=sample_item_id,
            full_remove=True,
            independent_transaction=False,
        )


async def queue_rematch(sample_batch_ids: list[str]) -> None:
    """Set batches to ``rematch``, as ``set_batches_to_rematch_status``
    does."""
    from mascope_backend.api.controllers.sample.batches.status.service import (
        update_sample_batch_status,
    )

    await update_sample_batch_status(
        sample_batch_ids=sample_batch_ids,
        status="rematch",
        independent_transaction=False,
    )


async def survey(
    candidates: list[dict],
    read_props: Callable[[str], dict | None],
    left_out: Callable[[str], str | None],
    has_store: Callable[[str], bool],
    is_current: Callable[[dict, bool], bool],
    limit: int | None = None,
    retry: bool = False,
) -> tuple[list[dict], Counter]:
    """The files to read, and counts for the candidates left out.

    Stops as soon as ``limit`` files are found, between batches, so repeated
    capped runs do not each read every props on the server.

    :param candidates: Rows from the candidates query, newest first.
    :param read_props: Reads a file's props, or a stand-in.
    :param left_out: What a file is counted as when the script does not read
        its kind, or None for a file it reads.
    :param has_store: Whether a file has a peak store, or a stand-in. One
        without (a detection that failed, or a file still being ingested)
        gets the rule when its peaks are detected, and is not offered.
    :param is_current: Whether a file's props say it was read under the rule
        already, given ``retry``.
    :param limit: Stop once this many are found; None surveys them all.
    :param retry: Read again a file a run could not read or refused.
    :return: The candidates to read, newest first, and the counts:
        ``surveyed``, each of ``left_out``'s answers, ``no_props``,
        ``no_store``, ``current``, ``pending`` and ``beyond_cap``, those the
        cap left for a later run.
    """
    gate = asyncio.Semaphore(_PROPS_CONCURRENCY)

    async def one(candidate: dict) -> tuple[dict, str]:
        async with gate:
            filename = candidate["filename"]
            kind = await asyncio.to_thread(left_out, filename)
            if kind is not None:
                return candidate, kind
            props = await asyncio.to_thread(read_props, filename)
            if props is None:
                return candidate, "no_props"
            if not await asyncio.to_thread(has_store, filename):
                return candidate, "no_store"
            if is_current(props, retry):
                return candidate, "current"
            return candidate, "pending"

    pending: list[dict] = []
    counts: Counter = Counter()
    for start in range(0, len(candidates), _SURVEY_BATCH):
        batch = candidates[start : start + _SURVEY_BATCH]
        for candidate, kind in await asyncio.gather(*(one(c) for c in batch)):
            counts["surveyed"] += 1
            counts[kind] += 1
            if kind == "pending":
                pending.append(candidate)
        if limit is not None and len(pending) >= limit:
            counts["beyond_cap"] = len(pending) - limit
            return pending[:limit], counts
    return pending, counts


@dataclass
class Outcome:
    """What a run did, file by file and in total."""

    counts: Counter
    #: Per instrument: files whose flag changes, rows turned weak, rows
    #: turned kept.
    instruments: dict
    #: Every batch set, or to be set, to rematch.
    batches: set
    #: Every sample whose matches were, or would be, removed.
    samples: set
    #: Files refused, by reason.
    refusals: Counter = field(default_factory=Counter)


async def reflag(
    pending: list[dict],
    read_store: Callable[[dict], Awaitable[Any]],
    write_store: Callable[[str, Any], None] | None,
    record: Callable[..., None] | None,
    samples_of: Callable[[str], Awaitable[tuple[list[str], list[str]]]],
    queue_rematch: Callable[[list[str]], Awaitable[None]] | None,
    remove_matches: Callable[[list[str]], Awaitable[None]] | None,
    describe: Callable[[Any], str] = lambda found: "",
    tally: Callable[[Any, Counter], None] = lambda found, counts: None,
) -> Outcome:
    """Read each pending file's store, and write what changed.

    A file whose flag changes has its batches set to rematch first, then its
    samples' matches removed, then its store written and recorded by
    ``write_store``, so an interrupted run leaves nothing a later one does
    not do again: the file is read again until its record is written. The
    dry run passes None for the four writers and writes nothing.

    :param pending: Candidates from :func:`survey`.
    :param read_store: The new flag of a candidate's store: an object with
        ``is_weak``, ``turned_weak``, ``turned_kept`` and ``changed``; a
        :class:`Refused`; or None for a file with no store.
    :param write_store: Writes a changed store and records it, or None.
        Raises :class:`Moved` where the store changed since it was read.
    :param record: Records a file left as it was, ``(filename, result)``, or
        one refused, ``(filename, result, refused)``; or None.
    :param samples_of: The samples of a file, and the batches holding them,
        by its id.
    :param queue_rematch: Sets batches to rematch, or None.
    :param remove_matches: Removes every match of samples, or None.
    :param describe: What a changed file's line adds about it.
    :param tally: Counts what a changed file adds to the run's counts.
    :return: What was done.
    """
    gate = asyncio.Semaphore(_READ_CONCURRENCY)
    outcome = Outcome(
        counts=Counter(),
        instruments=defaultdict(lambda: [0, 0, 0]),
        batches=set(),
        samples=set(),
    )
    counts = outcome.counts
    dry_run = write_store is None
    traced = 0
    done = 0

    async def note(filename: str, *result):
        if record is None:
            return
        try:
            await asyncio.to_thread(record, filename, *result)
        except Exception as exc:  # noqa: BLE001
            counts["unrecorded"] += 1
            runtime.logger.info(f"  Cannot record {filename}: {exc}")

    async def one(candidate: dict) -> None:
        nonlocal traced, done
        filename = candidate["filename"]
        async with gate:
            try:
                found = await read_store(candidate)
            except Exception as exc:  # noqa: BLE001
                counts["unreadable"] += 1
                if traced < _TRACEBACK_LIMIT:
                    traced += 1
                    runtime.logger.opt(exception=exc).info(
                        f"  Cannot read the store of {filename}"
                    )
                else:
                    runtime.logger.info(f"  Cannot read the store of {filename}: {exc}")
                await note(filename, UNREADABLE)
                return
            finally:
                done += 1
                if done % _PROGRESS_EVERY == 0:
                    runtime.logger.info(f"  ... {done} of {len(pending)} files read")
            if found is None:
                # Nothing recorded: a file with no store yet gets the rule
                # when its peaks are detected
                counts["no_store"] += 1
                return
            if isinstance(found, Refused):
                counts["refused"] += 1
                outcome.refusals[found.reason] += 1
                runtime.logger.info(f"  {filename}: not flagged, {found.detail}")
                await note(filename, REFUSED, found)
                return
            if not found.changed:
                counts["current"] += 1
                await note(filename, CURRENT)
                return

            samples, batches = await samples_of(candidate["sample_file_id"])
            line = (
                f"  {filename}: {found.is_weak.size} peaks, "
                f"{found.turned_weak} turn weak"
                + (f", {found.turned_kept} turn kept" if found.turned_kept else "")
                + describe(found)
                + f", matches of {len(samples)} sample(s) removed"
                + f", {len(batches)} batch(es) to rematch"
            )
            if not dry_run:
                try:
                    if batches and queue_rematch is not None:
                        await queue_rematch(batches)
                    if samples and remove_matches is not None:
                        await remove_matches(samples)
                    await asyncio.to_thread(write_store, filename, found)
                except Moved:
                    counts["moved"] += 1
                    runtime.logger.info(
                        f"  {filename}: its store changed while it was read; "
                        "the next run reads it again"
                    )
                    return
                except Exception as exc:  # noqa: BLE001
                    counts["unwritable"] += 1
                    runtime.logger.info(f"  Cannot write {filename}: {exc}")
                    return
            runtime.logger.info(line)
            counts["changed"] += 1
            counts["turned_weak"] += found.turned_weak
            counts["turned_kept"] += found.turned_kept
            tally(found, counts)
            totals = outcome.instruments[candidate.get("instrument") or "unknown"]
            totals[0] += 1
            totals[1] += found.turned_weak
            totals[2] += found.turned_kept
            outcome.batches.update(batches)
            outcome.samples.update(samples)

    for start in range(0, len(pending), _READ_BATCH):
        await asyncio.gather(*(one(c) for c in pending[start : start + _READ_BATCH]))
    return outcome


def in_thread(read: Callable[[str], Any]) -> Callable[[dict], Awaitable[Any]]:
    """A reader of a filename, run in a worker thread, as :func:`reflag`
    reads a candidate."""

    def read_store(candidate: dict) -> Awaitable[Any]:
        return asyncio.to_thread(read, candidate["filename"])

    return read_store


def limit() -> int | None:
    """How many files one run may read, from ``REFLAG_LIMIT``.

    :raises BadLimit: The variable is set to something that is not a
        positive whole number: an operator who set it wanted a bounded run.
    """
    raw = os.environ.get("REFLAG_LIMIT")
    if not raw:
        return None
    try:
        bound = int(raw)
    except ValueError as exc:
        raise BadLimit(
            f"REFLAG_LIMIT={raw!r} is not a whole number. Unset it to read "
            f"every file not yet read under the rule."
        ) from exc
    if bound <= 0:
        raise BadLimit(
            f"REFLAG_LIMIT={raw!r} is not a positive number. Unset it to read "
            f"every file not yet read under the rule."
        )
    return bound


def log_survey(
    surveyed: Counter, candidates: int, pending: int, left_out: str, dry_run: bool
) -> None:
    """What the survey found, in one line."""
    runtime.logger.info(
        f"Surveyed {surveyed['surveyed']} of {candidates}: "
        f"{pending + surveyed['beyond_cap']} to read, "
        f"read under the rule already {surveyed['current']}, "
        f"{left_out}, no props {surveyed['no_props']}, no peak store yet "
        f"{surveyed['no_store']}; reading {pending} this run"
        + (" (DRY_RUN=1: nothing is written)" if dry_run else "")
    )


def log_outcome(
    title: str,
    read: int,
    outcome: Outcome,
    dry_run: bool,
    retry: bool,
    bound: int | None,
    capped: bool,
    changed_also: str = "",
) -> None:
    """What a run did, as its closing report.

    :param title: The report's heading.
    :param read: How many files the run read.
    :param changed_also: What the changed files' count adds, in brackets.
    """
    counts = outcome.counts
    runtime.logger.info("=" * 80)
    runtime.logger.info(title + (" (DRY RUN)" if dry_run else ""))
    verb = "would change" if dry_run else "changed"
    runtime.logger.info(
        f"Read {read}: {verb} {counts['changed']} "
        f"({counts['turned_weak']} peaks turn weak, {counts['turned_kept']} "
        f"turn kept{changed_also}), "
        f"already flagged by the rule {counts['current']}, "
        + (f"refused {counts['refused']}, " if counts["refused"] else "")
        + f"no peak store {counts['no_store']}, unreadable {counts['unreadable']}"
        + (
            ""
            if dry_run
            else f", changed while read {counts['moved']}, could not be "
            f"written {counts['unwritable']}, could not be recorded "
            f"{counts['unrecorded']}"
        )
    )
    for reason, files in outcome.refusals.most_common():
        runtime.logger.info(f"  refused, {reason}: {files} file(s)")
    for instrument, (files, weak, kept) in sorted(
        outcome.instruments.items(), key=lambda item: -item[1][1]
    ):
        runtime.logger.info(
            f"  {instrument}: {files} file(s), {weak} peaks turn weak"
            + (f", {kept} turn kept" if kept else "")
        )
    runtime.logger.info(
        f"Samples {'to have' if dry_run else 'that had'} their matches removed: "
        f"{len(outcome.samples)}; batches {'to set' if dry_run else 'set'} to "
        f"rematch: {len(outcome.batches)}"
    )
    if outcome.batches and not dry_run:
        runtime.logger.info(
            "  Rematch them (their status icon, or Refresh matches) to match "
            "their samples on the new flag."
        )
    if capped:
        runtime.logger.info(
            f"REFLAG_LIMIT={bound} left files for later runs, so run this again "
            f"until it reports nothing left to do."
        )
    if (counts["unreadable"] or counts["refused"]) and not retry:
        runtime.logger.info(
            "  Files that could not be read, or were refused, are recorded; "
            "REFLAG_RETRY=1 reads them again."
        )
    runtime.logger.info("=" * 80)


def share_at_most(mismatched: int, judged: int, share: float) -> bool:
    """Whether ``mismatched`` of ``judged`` is at most ``share`` of them,
    rounded up to a whole one: of 40, one is at most one per cent."""
    return mismatched <= math.ceil(share * judged)
