"""
How far auto-processing got with a sample file.

A converted file is registered as a ``sample_file`` row, and auto-processing
then binds it to ionization modes, calibrates it and matches it. Each stage
records a status on the row. A file that ends with no samples, or with samples
that were never matched, then says why: it needs a chemistry, its calibration
failed, or processing stopped on an error. The Raw files view shows the
status, and an agent that uploaded the file can read it back from the file
list.

The detail is one or two plain sentences for a person: what the status means
for this file, and, for a file whose MS1 scans of one polarity come from more
than one scan stream, that peak detection pools them. A PTR file whose
instrument switched its reagent ion says that its spectrum pools the reagents.
A file stitched from its streams says more of them: what two scan ranges read where they overlap,
which ranges have no fit of their own and run on a neighbour's m/z
calibration, and how wide each range's peaks are. Its ranges are named as
the views name them, by scan range, so that what is said of them has room
inside the detail's bound, and by resolution as well where two of them run
one range.
"""

import asyncio
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import or_, select, update

import mascope_signal.compute as m_compute
import mascope_signal.instrument_func.streams as m_stream_functions
import mascope_signal.mz_factor as m_factor
import mascope_signal.stitch as m_stitch
from mascope_backend.api.controllers.samples.lib.samples_segments import (
    segment_label,
)
from mascope_backend.api.models.sample.files.config import (
    IN_PROGRESS,
    STALLED_AFTER,
    ProcessingStatus,
)
from mascope_backend.api.new.notifications.service import (
    emit_notification_changes,
    keep_processing_outcome,
)
from mascope_backend.db import SampleFile, async_session
from mascope_backend.method_keys import usable_streams
from mascope_backend.runtime import runtime
from mascope_backend.socket.records.service import emit_record_updated
from mascope_file.io import read_props
from mascope_thermo.scan_filter import parse_stream_key


#: Upper bound on a stored detail. An error's text can carry a whole SQL
#: statement or traceback summary; the detail is for a person to read. The
#: detail of a stitched file says the most a file's does: what bound it, why
#: its calibration is below the bar and which ranges run on a neighbour's,
#: its streams, and what they read where they overlap - over 1,100
#: characters for a four-range layout, the overlap readings last. The column
#: is ``Text``, so the bound is this module's alone.
_DETAIL_LIMIT = 2000


def _clip(detail: str | None) -> str | None:
    """The detail as stored: stripped, bounded, and None when empty."""
    if detail is None:
        return None
    detail = detail.strip()
    if len(detail) > _DETAIL_LIMIT:
        detail = detail[: _DETAIL_LIMIT - 3].rstrip() + "..."
    return detail or None


def compose_detail(*parts: str | None) -> str | None:
    """Join the sentences of a detail, skipping the ones that are absent."""
    return _clip(" ".join(part.strip() for part in parts if part and part.strip()))


def pooled_streams_note(
    streams: list[dict], stitched: Collection[str] = ()
) -> str | None:
    """Name the polarities whose MS1 scans come from more than one stream,
    and say what peak detection did with them.

    Peak detection pools every MS1 scan of a polarity into one averaged
    spectrum and one peak list, so a file whose method runs more than one
    experiment in a polarity has its streams mixed: alternating scan ranges
    or scan modes, the same scan at another microscan count, or one scan
    definition repeated later in the method. The census that shows it is the
    converter's ``scan_streams`` (``SampleFileProps.scan_streams``).

    Unless the file's peaks were detected per stream and stitched. Its peak
    store then holds a peak list for each and the map that makes one
    spectrum of them, and saying they are pooled would be wrong: the
    sentence says they are stitched instead, and names each stream by its
    scan range, as the sample's views and everything else the detail says
    of a stitched file do (``segment_label``). The full keys are in the
    file's stream rows; four of them alone take a quarter of the detail.

    :param streams: The file's scan stream census, as
        :func:`read_scan_streams` returns it: every entry a dict with a dict
        ``signature``.
    :param stitched: The keys of the streams the file's peak store holds a
        peak list for each of, under a stitch map, as
        :func:`read_store_stitch` reads them. Empty for a file whose store is
        pooled, which is nearly every file.
    :return: One sentence per polarity that holds more than one MS1 stream,
        or None when none does.
    """
    by_polarity: dict[str, list[str]] = {}
    for stream in streams:
        signature = stream.get("signature", {})
        if signature.get("ms_order") == 1:
            # str(): the polarity is only printed here, and a census whose
            # polarity is a list would otherwise be an unhashable key. The
            # grouping is what the sentence counts, so a malformed value
            # reads oddly rather than failing a file's registration.
            by_polarity.setdefault(str(signature.get("polarity")), []).append(
                str(stream.get("key"))
            )
    notes = [
        (
            f"Polarity {polarity} stitches {len(keys)} MS1 scan streams into one "
            f"spectrum: {'; '.join(segment_label(key, keys) for key in keys)}."
            if all(key in stitched for key in keys)
            else f"Polarity {polarity} pools {len(keys)} MS1 scan streams into "
            f"one peak list: {'; '.join(keys)}."
        )
        for polarity, keys in by_polarity.items()
        if len(keys) > 1
    ]
    return " ".join(notes) or None


def pooled_reagents_note(acquisition_params: dict) -> str | None:
    """Name the reagent ions of a PTR file measured with more than one.

    An instrument with switchable reagents can change its reagent ion between
    two cycles. Mascope sums a file's cycles into one spectrum, so such a file's
    holds what every one of its reagents made.

    A switch is between two reagent indices the file records. A cycle the index
    was not written for is none.

    :param acquisition_params: The file's ``SampleFileProps.acquisition_params``.
        Only IoniTOF's has a ``reagent``
        (``mascope_ionicon.metadata.get_acquisition_params``).
    :return: One sentence, or None for a file with one reagent or none recorded.
    """
    # Of the whole file: the summary's segments are only the first ones
    reagents = (acquisition_params.get("reagent") or {}).get("reagents") or []
    if len(reagents) < 2:
        return None
    names = [reagent["reagent"] for reagent in reagents]
    labels = [
        name
        if name and names.count(name) == 1
        else f"{name or 'unnamed'} ({reagent['index']})"
        for name, reagent in zip(names, reagents, strict=True)
    ]
    return (
        "The instrument switched its reagent ion during the file, and the file's "
        f"spectrum pools them: {', '.join(labels)}."
    )


async def read_pooled_reagents_note(filename: str) -> str | None:
    """:func:`pooled_reagents_note` for a stored file, read from its ``.props``.

    As with the census (:func:`read_scan_streams`), nothing that reads this may
    cost the file its processing.

    :param filename: The sample file's stored name.
    :return: The note, or None, also where the ``.props`` cannot be read.
    """
    try:
        props = await asyncio.to_thread(read_props, filename)
        return pooled_reagents_note(props.get("acquisition_params") or {})
    except Exception:  # noqa: BLE001 - a missing note is not a processing error
        runtime.logger.opt(exception=True).debug(
            f"Could not read the reagents of {filename} from its .props"
        )
        return None


async def read_scan_streams(filename: str) -> list[dict] | None:
    """A stored file's scan-stream census, from its ``.props``.

    **``[]`` and ``None`` mean different things.** ``[]`` is a file that
    records no census: one converted before the census existed, or by a reader
    that takes none. Both are ordinary, and nearly every Orbitrap file
    predating the census is re-processed sooner or later. ``None`` is a
    ``.props`` that could not be read at all, which is an anomaly worth a line
    in the log - so the caller can tell the two apart instead of treating
    every old file as a fault.

    Nothing that reads this may cost the file its processing - registration
    reads it too, and so does the pipeline - so an unreadable props answers
    ``None`` rather than raising.

    **The shape is checked here, not by each caller.** Every entry that comes
    back is a dict whose ``signature`` is a dict, so a caller may walk
    ``stream["signature"].get(...)`` without guarding each field. A census of
    another shape is a `.props` file nothing in Mascope wrote; the streams
    that do not fit are dropped rather than failing the file.

    :param filename: The sample file's stored name.
    :return: The census, ``[]`` when the file records none, or ``None`` when
        its ``.props`` could not be read.
    """
    try:
        props = await asyncio.to_thread(read_props, filename)
        return usable_streams(props.get("scan_streams"))
    except Exception:  # noqa: BLE001 - a missing census is not a processing error
        runtime.logger.opt(exception=True).debug(
            f"Could not read the .props of {filename}"
        )
        return None


@dataclass(frozen=True)
class StoreStitch:
    """What a stored file's peak store says of its stitch."""

    #: The keys of the streams the file's peaks were detected per and
    #: stitched by; ``[]`` for a store that holds one peak list per
    #: polarity, which is nearly every store
    keys: list[str] = field(default_factory=list)
    #: What two of those streams read where they overlap, as the store
    #: recorded it at detection (``mascope_signal.stitch.overlap_readings``)
    overlaps: list[dict] = field(default_factory=list)
    #: The instrument function of each of those streams, and of the file,
    #: as the store recorded them at detection
    #: (``mascope_signal.instrument_func.streams``); empty for a store
    #: detected before its streams were fitted apart
    instrument_functions: dict = field(default_factory=dict)


def _store_stitch(filename: str) -> StoreStitch:
    """Synchronous body of :func:`read_store_stitch`."""
    try:
        store = m_compute.read_peak_store_header(filename)
        if not store.streams:
            return StoreStitch()
        # A per-stream store without a map is not stitched; every read of it
        # is refused as stale, and so is this one
        store.stitch_map()
        return StoreStitch(
            store.streams,
            store.attrs.get(m_stitch.STITCH_OVERLAPS_ATTR) or [],
            store.attrs.get(m_stream_functions.INSTRUMENT_FUNCTIONS_ATTR) or {},
        )
    except Exception:  # noqa: BLE001 - a missing store is not a processing error
        runtime.logger.opt(exception=True).debug(
            f"Could not read the peak store's stitch of {filename}"
        )
        return StoreStitch()


async def read_store_stitch(filename: str) -> StoreStitch:
    """The streams a stored file's peaks were detected per and stitched by,
    and what they read where they overlap, from its peak store.

    Off the store's metadata alone (``mascope_signal.compute.read_peak_store_header``),
    and once for both: this runs at every registration and every run, of
    every file, and nearly every store is pooled and has nothing to say.
    Empty for such a store, for one with no map, and for none at all or an
    unreadable one: like the census, nothing that reads this may cost a file
    its processing.

    :param filename: The sample file's stored name.
    :return: The store's stitch, empty where it has none.
    """
    return await asyncio.to_thread(_store_stitch, filename)


async def read_pooled_streams_note(filename: str) -> str | None:
    """:func:`pooled_streams_note` for a stored file, read from its ``.props``
    and its peak store, with what a stitched file's ranges read where they
    overlap (:func:`overlap_readings_note`), and for a PTR file with the
    reagents its spectrum pools (:func:`pooled_reagents_note`), which has no
    streams.

    :param filename: The sample file's stored name.
    :return: The note, or None.
    """
    streams = await read_scan_streams(filename)
    if not streams:
        return await read_pooled_reagents_note(filename)
    stitch = await read_store_stitch(filename)
    return compose_detail(
        pooled_streams_note(streams, stitch.keys),
        overlap_readings_note(stitch.keys, stitch.overlaps),
        stream_widths_note(stitch.keys, stitch.instrument_functions),
    )


def overlap_readings_note(keys: list[str], readings: list[dict]) -> str | None:
    """What the scan ranges of a stitched file read where two of them overlap.

    Two ranges that both record an ion read it apart, in m/z and in
    intensity, and the composite takes one of the two readings. The peak
    store records the other as well (``mascope_signal.stitch.overlap_readings``):
    over the ions both hold, how far the second range reads them from the
    first in ppm, as the instrument recorded them, and how high per scan.
    The offset is what a range short of calibrants is calibrated across, and
    the ratio is the layout's factor between two windows; both are steady
    from file to file of one layout, so a file that reads otherwise shows
    here.

    One clause per pair that shares an ion, the medians over the ions
    shared. A pair that shares none says nothing: there is nothing to read.

    A reading pairs two streams of one polarity. A file stitched in both
    polarities can run the same scan ranges in each, which the ranges'
    names do not tell apart, so where the readings are of more than one
    polarity each polarity's have a sentence of their own that names it.

    :param keys: The store's stream keys, as the readings index them.
    :param readings: The store's overlap readings.
    :return: One sentence per polarity read, or None where no pair shares an
        ion.
    """
    by_polarity: dict[str | None, list[str]] = {}
    for reading in readings:
        if not reading.get("shared") or not reading.get("ppm"):
            continue
        first_key, second_key = (keys[index] for index in reading["streams"])
        first = segment_label(first_key, keys)
        second = segment_label(second_key, keys)
        offset, ratio = reading["ppm"][1], reading["ratio"][1]
        shared = reading["shared"]
        polarity = parse_stream_key(first_key).scan_filter.polarity
        by_polarity.setdefault(polarity, []).append(
            f"{second} reads the {shared} ion{'' if shared == 1 else 's'} it shares "
            f"with {first} {abs(offset):.2f} ppm {'lower' if offset < 0 else 'higher'}"
            f", at {ratio:.2f} times the intensity"
        )
    if len(by_polarity) == 1:
        (clauses,) = by_polarity.values()
        return f"Where two scan ranges overlap: {'; '.join(clauses)}."
    return (
        " ".join(
            f"Where two scan ranges{f' of polarity {polarity}' if polarity else ''} "
            f"overlap: {'; '.join(clauses)}."
            for polarity, clauses in by_polarity.items()
        )
        or None
    )


def _resolution(entry: dict | None) -> str | None:
    """The resolution at m/z 200 a recorded fit gives, as a person reads it."""
    resolution = m_stream_functions.resolution_at_reference(
        (entry or {}).get("resolution_function")
    )
    return None if resolution is None else f"{resolution:,.0f}"


def stream_widths_note(keys: list[str], record: dict) -> str | None:
    """How wide the peaks of each scan range of a stitched file are.

    Each range of a stitched file is fitted an instrument function of its
    own, on its own summed signal, and its peaks are read under it
    (``mascope_signal.instrument_func.streams``). The width is said as an
    Orbitrap's resolution is, at m/z 200, for each range and then for the
    fit over the whole file, which is what the ranges would otherwise all be
    read by. A range too thin to fit says whose function it takes, quoting
    the reason its own fit gave.

    Where the ranges are of more than one polarity, each polarity's have a
    sentence of their own that names it, as :func:`overlap_readings_note`
    does.

    :param keys: The store's stream keys.
    :param record: The store's record of the instrument functions.
    :return: The sentences, or None where the store records no function per
        range, or no Orbitrap one.
    """
    by_key = (record or {}).get("streams") or {}
    by_polarity: dict[str | None, list[str]] = {}
    for key in keys:
        entry = by_key.get(key)
        resolution = _resolution(entry)
        if resolution is None:
            continue
        label = segment_label(key, keys)
        source = entry.get("source")
        if source == m_stream_functions.FITTED:
            clause = f"{label} reads {resolution}"
        else:
            note = (entry.get("note") or "").strip().rstrip(".")
            reason = f" ({note[0].lower()}{note[1:]})" if note else ""
            origin = entry.get("origin")
            taken = (
                f"that of {segment_label(origin, keys)}"
                if source == m_stream_functions.SIBLING and origin
                else "the whole file's"
            )
            clause = (
                f"{label} has no fit of its own{reason} and takes {taken}, {resolution}"
            )
        polarity = parse_stream_key(key).scan_filter.polarity
        by_polarity.setdefault(polarity, []).append(clause)
    if not by_polarity:
        return None
    sentences = [
        "Peak widths per scan range"
        + (
            f" of polarity {polarity}"
            if len(by_polarity) > 1 and polarity is not None
            else ""
        )
        + f", as the resolution at m/z 200: {'; '.join(clauses)}."
        for polarity, clauses in by_polarity.items()
    ]
    pooled = _resolution(record.get("file"))
    if pooled is not None:
        sentences.append(f"The fit over the whole file reads {pooled}.")
    return " ".join(sentences)


def carried_calibration_note(mz_calibration: dict | None) -> str | None:
    """Which scan ranges of a stitched file run on a neighbour's m/z calibration.

    A stitched file is calibrated range by range, and a range with no fit
    of its own takes the calibration of a neighbouring range: across their
    overlap where they share enough ions, else as it is. The file's
    calibration record lists the ranges with how each came by its own
    (``quality.segments``).

    Why a range has no fit is the fit's to say, and it is quoted where it
    was recorded (``note``): a range can hold no calibrant of the
    collection, or hold ones too weak for the fit, or ones that disagree,
    and only the first is a collection that falls short of the window. The
    sentence says the range has no fit of its own and nothing it does not
    know. A note can go on after a ``;`` to say what the range's own fit did
    next ("skipping calibration"), which the sentence says in its own words -
    what the range was given instead - so it is quoted up to there, as the
    calibration dialog quotes it.

    It says what the record the run matched on says. A later calibration
    from the dialog writes another record, and the sample's badge follows
    it; this detail is the run's, and stays as the run left it until the
    file is processed again.

    :param mz_calibration: The file's calibration record.
    :return: One sentence per range that was not fitted on calibrants of its
        own, or None: every range was, the file is not stitched, or it holds
        no applied fit.
    """
    segments = ((mz_calibration or {}).get("quality") or {}).get("segments") or []
    sentences = []
    for segment in segments:
        source, label, origin = (
            segment.get("source"),
            segment.get("label"),
            segment.get("origin"),
        )
        note = (segment.get("note") or "").split(";")[0].strip().rstrip(".")
        unfitted = f"{label} has no fit of its own" + (
            f" ({note[0].lower()}{note[1:]})" if note else ""
        )
        if source == m_factor.OVERLAP:
            shared = segment.get("shared_ions")
            sentences.append(
                f"{unfitted}: calibrated from {origin} across the "
                f"{shared} ion{'' if shared == 1 else 's'} both measure."
            )
        elif source == m_factor.BORROWED:
            sentences.append(f"{unfitted}: given the calibration of {origin} as it is.")
    return " ".join(sentences) or None


def _claim(sample_file_ids: list[str], detail: str, now: datetime):
    """The one conditional update of a claim (:func:`claim_for_processing`),
    returning the rows it claimed."""
    return (
        update(SampleFile)
        .where(
            SampleFile.sample_file_id.in_(sample_file_ids),
            or_(
                SampleFile.processing_status.is_(None),
                SampleFile.processing_status.not_in(
                    [status.value for status in IN_PROGRESS]
                ),
                SampleFile.processing_updated_utc < now - STALLED_AFTER,
            ),
        )
        .values(
            processing_status=ProcessingStatus.QUEUED.value,
            processing_detail=_clip(detail),
            processing_updated_utc=now,
        )
        .returning(SampleFile)
    )


def is_claimable(status: str | None, updated_utc: datetime | None) -> bool:
    """Whether a file whose status is this could be claimed now, as
    :func:`claim_for_processing` would: asked of a row read, and changing
    nothing. Only the claim itself says for sure.

    :param status: The file's ``processing_status``.
    :param updated_utc: Its ``processing_updated_utc``.
    """
    if status not in {in_progress.value for in_progress in IN_PROGRESS}:
        return True
    return updated_utc is not None and updated_utc < (
        datetime.now(timezone.utc) - STALLED_AFTER
    )


async def _emit_file(record: dict) -> None:
    """Send a file's row to its instrument's room, as the Raw files view
    puts it in place of the one it shows."""
    await emit_record_updated(
        record_type="acquisition",
        record_id=record["sample_file_id"],
        record=record,
        room=record["instrument"],
    )


async def claim_for_processing(sample_file_ids: list[str], detail: str) -> list[str]:
    """Mark files ``queued`` for a run, unless one has them already.

    One conditional update, so of two requests for the same file only one
    claims it; the other finds it in progress. A file whose run is still
    queued, or going, is left alone - unless the run has recorded nothing for
    ``STALLED_AFTER``. Such a row has no run behind it, and would otherwise
    hold the file until a full restart marked it failed.

    Not best effort, unlike :func:`record_processing_status`: a run must not
    start on a file it could not claim.

    :param sample_file_ids: The files to claim.
    :param detail: What the file is queued for, for a person to read.
    :return: The ids of the files claimed.
    """
    if not sample_file_ids:
        return []
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        rows = (await session.scalars(_claim(sample_file_ids, detail, now))).all()
        records = [row.to_dict() for row in rows]
        await session.commit()
    for record in records:
        await _emit_file(record)
    return [record["sample_file_id"] for record in records]


@dataclass(frozen=True)
class HeldClaim:
    """A file's claim, taken by a step that is no run of the pipeline, and
    the status the file had before it (:func:`claim_keeping_status`)."""

    sample_file_id: str
    #: The file's ``processing_status``, ``processing_detail`` and
    #: ``processing_updated_utc`` before the claim.
    status: str | None
    detail: str | None
    updated_utc: datetime | None
    #: The claim's detail, and when it was taken. The row holds this claim
    #: while it is ``queued`` with both.
    claim_detail: str | None
    claimed_utc: datetime


async def claim_keeping_status(sample_file_id: str, detail: str) -> HeldClaim | None:
    """Claim a file as :func:`claim_for_processing` does, for a step that is
    no run of the pipeline, and keep the status the file had, to be put back
    once the step ends (:func:`release_claim`).

    A conversion of the file again, or a rebuild of its peak store, changes
    what a run of the file would read and write: its samples, their matches,
    its stores and its stream rows. Re-processing and the pipeline's own
    starts take the claim, so while such a step holds it, neither starts on
    the file. And the step does not start on a file whose run is queued or
    going. Such a step ends no processing of the file, so it leaves the file
    the status it had: a ``done`` file stays ``done``, and one parked as
    ``needs_chemistry`` stays parked.

    The status is read and the claim taken in one transaction, the row held
    between the two: a run that ends meanwhile writes its status before the
    read or after the claim, and so is neither put back over nor lost.

    No notification is kept or settled: the claim is no outcome, as
    :func:`claim_for_processing`'s is none. Not best effort: a step must not
    start on a file it could not claim.

    :param sample_file_id: The file.
    :param detail: What the file is queued for, for a person to read.
    :return: The claim and the status it put aside, or None when the file
        could not be claimed, or is gone.
    """
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        before = (
            await session.execute(
                select(
                    SampleFile.processing_status,
                    SampleFile.processing_detail,
                    SampleFile.processing_updated_utc,
                )
                .where(SampleFile.sample_file_id == sample_file_id)
                .with_for_update()
            )
        ).one_or_none()
        if before is None:
            return None
        row = (
            await session.scalars(_claim([sample_file_id], detail, now))
        ).one_or_none()
        if row is None:
            await session.rollback()
            return None
        record = row.to_dict()
        await session.commit()
    await _emit_file(record)
    return HeldClaim(
        sample_file_id=sample_file_id,
        status=before.processing_status,
        detail=before.processing_detail,
        updated_utc=before.processing_updated_utc,
        claim_detail=record["processing_detail"],
        claimed_utc=now,
    )


async def release_claim(claim: HeldClaim) -> bool:
    """Put back the status a file had before :func:`claim_keeping_status`
    claimed it, as it was, and tell the file's viewers.

    Only while the row still holds that claim: ``queued``, with the claim's
    detail and time. A status another writer set since stays: a restart
    that marked the file failed (``reset_interrupted_processing``), or a run
    that took a claim older than ``STALLED_AFTER`` over. No notification is
    kept or settled: the status put back is the one the file had, and its
    notifications were kept or settled when it was written.

    Best effort, as :func:`record_processing_status` is: the step it ends
    has done its work, whether or not this can be written. A file left
    ``queued`` is taken over by the next claim after ``STALLED_AFTER``, or
    marked failed by the next start of the backend.

    :param claim: The claim.
    :return: Whether the status was put back: False when the row no longer
        holds the claim, the file is gone, or the write failed.
    """
    try:
        async with async_session() as session:
            row = (
                await session.scalars(
                    update(SampleFile)
                    .where(
                        SampleFile.sample_file_id == claim.sample_file_id,
                        SampleFile.processing_status == ProcessingStatus.QUEUED.value,
                        SampleFile.processing_detail.is_not_distinct_from(
                            claim.claim_detail
                        ),
                        SampleFile.processing_updated_utc == claim.claimed_utc,
                    )
                    .values(
                        processing_status=claim.status,
                        processing_detail=claim.detail,
                        processing_updated_utc=claim.updated_utc,
                    )
                    .returning(SampleFile)
                )
            ).one_or_none()
            record = row.to_dict() if row is not None else None
            await session.commit()
    except Exception:  # noqa: BLE001 - the step's work matters more than its status
        runtime.logger.info(
            f"Could not put back the processing status of sample file "
            f"{claim.sample_file_id}; it stays queued"
        )
        runtime.logger.opt(exception=True).warning(
            "Could not put back a sample file's processing status after a claim"
        )
        return False
    if record is None:
        return False
    await _emit_file(record)
    return True


async def record_processing_status(
    sample_file_id: str,
    status: ProcessingStatus,
    detail: str | None = None,
) -> None:
    """Record how far a sample file's processing got, and tell its viewers.

    The row is updated in a session of its own, so the status stands whatever
    the caller's transaction does next. The file's instrument room then gets
    the updated row, which the Raw files view puts in place of the one it
    shows. The whole row is sent rather than the changed fields alone: a view
    that replaces rows would otherwise blank every column but these.

    An outcome that needs someone is also kept as a notification for the
    people answerable for the instrument, and any outcome may settle the
    instrument's open ones (``api/new/notifications/service.py``). Both are
    written in the status's transaction, so neither stands without the other.

    Best effort: a status is a report on the processing, and failing to write
    one must never be the reason the processing fails. An error is logged and
    swallowed.

    :param sample_file_id: The file whose status this is.
    :param status: The stage reached.
    :param detail: What the stage means for this file, for a person to read.
    """
    await _write_processing_status(
        sample_file_id, status, _clip(detail), datetime.now(timezone.utc)
    )


async def restore_processing_status(
    sample_file_id: str,
    status: str | None,
    detail: str | None,
    updated_utc: datetime | None,
) -> bool:
    """Write back a processing status a file had, as it was.

    For a maintenance script that put back what a file had before it changed
    it: the TOF re-calibration runner's rollback
    (``db/scripts/recalibrate_tof.py``). Unlike :func:`record_processing_status`
    it writes the row as given - no status at all, a detail as stored, and
    the time the status was recorded then, so that a stalled run's status
    stays stalled - and it says whether it did. The row reaches the file's
    instrument room, and the instrument's notifications are kept or settled
    as that function keeps and settles them: no status settles as any
    finished one does.

    Best effort, as :func:`record_processing_status` is.

    :param sample_file_id: The file whose status this is.
    :param status: The status, a :class:`ProcessingStatus` value, or None.
    :param detail: The detail, as stored.
    :param updated_utc: When the status was recorded.
    :return: Whether the row was written: False when the write failed, or
        the file is gone.
    """
    return await _write_processing_status(
        sample_file_id,
        None if status is None else ProcessingStatus(status),
        detail,
        updated_utc,
    )


async def _write_processing_status(
    sample_file_id: str,
    status: ProcessingStatus | None,
    detail: str | None,
    updated_utc: datetime | None,
) -> bool:
    """The body of :func:`record_processing_status` and
    :func:`restore_processing_status`: the row written as given, sent to the
    instrument's room, and its notifications kept or settled.

    :return: Whether the row was written.
    """
    label = "none" if status is None else status.value
    try:
        async with async_session() as session:
            sample_file = (
                await session.execute(
                    update(SampleFile)
                    .where(SampleFile.sample_file_id == sample_file_id)
                    .values(
                        processing_status=None if status is None else status.value,
                        processing_detail=detail,
                        processing_updated_utc=updated_utc,
                    )
                    .returning(SampleFile)
                )
            ).scalar_one_or_none()
            record = sample_file.to_dict() if sample_file is not None else None
            changes = (
                await keep_processing_outcome(session, record, status, detail)
                if record is not None
                else []
            )
            await session.commit()
    except Exception:  # noqa: BLE001 - the processing matters more than its report
        # The WARNING names no file: error monitoring groups issues by the
        # message, and an outage fails this write for every file in flight.
        runtime.logger.info(
            f"Could not record processing status '{label}' for sample "
            f"file {sample_file_id}"
        )
        runtime.logger.opt(exception=True).warning(
            f"Could not record a sample file's processing status '{label}'"
        )
        return False

    if record is None:
        # The file was deleted while it was being processed.
        return False
    await _emit_file(record)
    await emit_notification_changes(changes)
    return True
