"""Stage B once per anchor: the untargeted search over a batch's unassigned peaks.

The untargeted composition search is the expensive stage of assignment, and a
per-sample run pays for it once per sample - which is why it is off for batches.
In the batch ledger a species is one anchor whatever the sample count, so the
search can run once per anchor instead: on the anchor's **brightest member's
real spectrum** (never a synthetic consensus one), enumerating compositions for
that one peak while the isotope pattern is scored against the sample's whole
peak list. On a 32-sample batch that is about nineteen times fewer enumerations
than a per-sample pass, and the factor grows with the batch.

Every sample's search is collected before any is written, and the readings are
merged across samples (:func:`merge_search_rows`). Within one sample the finder
never enumerates a line an elected envelope has claimed; across samples it
cannot know, because an anchor and its M+1 are often represented in different
samples. So a line one sample's search reads as an isotopologue of another
searched anchor's committed ion takes that reading, its standalone reading from
its own sample is dropped, and that sample is searched again without it.

Which anchors are searched is decided twice. A representative is taken where
its height clears the run's intensity floor and the run's cap reaches it, as a
run's own search takes peaks, and also where its anchor is **persistent**: its
peak is present in more of its partition's spectra than the batch's own split
of their occurrence distribution (:func:`occurrence_split`), however faint.
Noise does not come back at one m/z in most of a batch's spectra; ions do. An
anchor searched on persistence alone carries that admission on the record
(``batch_peaks.PERSISTENCE_KEY``), and the reading the search elects there is
held at candidate until a second observation corroborates it
(``batch_peaks.hold_persistence_only``): persistence says the ion is there,
not which formula it is. Design: ``docs/dev/assignment_quality_plan.md``, step
4.2b.

What the search decides for an anchor is then **propagated** to the anchor's
other members: each sample that holds one is measured against the winning
formula through the shared seeded scoring chain (one peak read, one
match pass per sample), so every member carries a fit of its own and the
sample's derived view agrees with the batch. A member whose peak the seeded
envelope does not reach stays unassigned rather than inheriting a number.

An anchor the last search found nothing for is not searched again while
nothing that search read of it has changed (``batch_search_records``).

Nothing here writes a per-sample run: results live on the members and, through
the consensus, on the anchors. An explicit run on a sample still supersedes
them for that sample. Design: ``docs/dev/peak_assignment_batch_primary.md``,
section 5.3.

The module is split, and re-exports the names of the two below it, so no
caller changed. Lowest first: ``batch_search_plan`` (the pure helpers: the
occurrence split, the representatives, the readings and their merge), then
``batch_propagation`` (the propagation of a decision to the anchor's other
members). This module keeps the search. Neither imports it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Optional

from sqlalchemy import func, or_, select

from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.lib.api_features import api_controller_background_task
from mascope_backend.api.new.peak_assignments.batch_library import (
    chemistry_read,
    library_read,
)
from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    MARK_SEARCH,
    REASON_PERSISTENCE_ONLY,
    ROLE_ISO_CHILD,
    ROLE_UNASSIGNED,
    TIER_REASONS_KEY,
    batch_mark_of,
    candidate_index,
    mark_member,
    resolve_candidate,
    role_code,
    tier_code,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    recompute_batch_consensus,
)
from mascope_backend.api.new.peak_assignments.batch_propagation import (
    _propagate_to_sample,
    _takes_the_member,
    measure_on_sample,
    reads_annotation,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    ACTION_SEARCH,
    in_batch_run,
    touch_ledger,
)
from mascope_backend.api.new.peak_assignments.batch_search_plan import (
    CLAIMED_ROLE_CODES,
    MIN_PERSISTENCE_SPECTRA,
    SPLIT_BOUNDS,
    Annotation,
    Occurrence,
    Reading,
    SearchMerge,
    choose_representatives,
    group_by_sample,
    merge_search_rows,
    occurrence_split,
    owner_anchor_of,
    persistent_anchors,
    search_readings,
)
from mascope_backend.api.new.peak_assignments.batch_search_records import (
    search_key,
    searched_before_note,
    searched_empty_record_of,
    searched_in_vain,
    write_search_records,
)
from mascope_backend.api.new.peak_assignments.batch_staleness import count_unread
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.fold_view import fold_run_id
from mascope_backend.api.new.peak_assignments.pipeline import (
    BATCH_SEARCH,
    RunContext,
    keep_search_rows,
    run_stages,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_M0,
    SOURCE_UNTARGETED,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_CANDIDATE,
    TIER_UNASSIGNED,
)
from mascope_backend.db import BatchPeak, BatchPeakOccurrence, async_session
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import (
    UserNotification,
    send_progress_user_notification,
)


#: The notification channel the search reports on, start to finish.
NOTIFICATION_TYPE = "search_batch_untargeted"

#: How many times a sample is searched again after the merge dropped one of its
#: representatives' standalone readings. Each round withholds more peaks and
#: never fewer, so the walk ends; a round can only free lines a dropped reading
#: had claimed, which may then be enumerated and read as some other anchor's
#: line in turn. The cap is a guard, not a budget: one round settles the case
#: the merge exists for, a parent and its M+1 represented in two samples.
MAX_RESEARCH_ROUNDS = 3


# --- the search ---------------------------------------------------------------------


async def _unassigned_anchors_and_members(
    session, sample_batch_id: str
) -> tuple[dict[str, BatchPeak], list[BatchPeakOccurrence]]:
    """The batch's anchors that carry no assignment, with every member of theirs."""
    anchors = (
        (
            await session.execute(
                select(BatchPeak).where(
                    BatchPeak.sample_batch_id == sample_batch_id,
                    BatchPeak.consensus_tier == TIER_UNASSIGNED,
                )
            )
        )
        .scalars()
        .all()
    )
    members = (
        (
            await session.execute(
                select(BatchPeakOccurrence)
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(
                    BatchPeak.sample_batch_id == sample_batch_id,
                    BatchPeak.consensus_tier == TIER_UNASSIGNED,
                )
            )
        )
        .scalars()
        .all()
    )
    return {anchor.batch_peak_id: anchor for anchor in anchors}, list(members)


async def _readings_to_measure_again(
    session, sample_batch_id: str
) -> tuple[dict[str, Annotation], set[str]]:
    """The readings the search assigned that a member of their batch peak
    does not carry: a sample folded in since the search, or folded again from
    a new run of its own, brings a member that reads nothing there.

    A batch peak the search assigned is no unassigned anchor any more, so the
    search never searches it again (:func:`_unassigned_anchors_and_members`),
    and such a member would stay unmeasured. Its batch peak's reading is
    proposed to it instead, as the search's own propagation proposes a found
    composition to every other sample's member (MAS-983, the batch stages'
    design note 4.3). A batch peak is the search's where a member carries the
    search's mark (``batch_peaks.batch_mark``) and reads the batch peak's
    consensus; a member that reads a reading of its own is its file's, and
    is not touched.

    :return: Anchor id -> its reading, an isotope line's naming its owner,
        and the samples whose member of an owner reads nothing.
    """
    rows = (
        await session.execute(
            select(BatchPeak, BatchPeakOccurrence)
            .join(
                BatchPeakOccurrence,
                BatchPeakOccurrence.batch_peak_id == BatchPeak.batch_peak_id,
            )
            .where(
                BatchPeak.sample_batch_id == sample_batch_id,
                BatchPeak.consensus_tier != TIER_UNASSIGNED,
                BatchPeak.consensus_formula.is_not(None),
                BatchPeak.consensus_role.is_(None),
            )
        )
    ).all()
    searched: dict[str, BatchPeak] = {}
    unread: dict[str, set[str]] = defaultdict(set)
    for anchor, member in rows:
        if member.candidate is None and member.role == role_code(ROLE_UNASSIGNED):
            unread[anchor.batch_peak_id].add(member.sample_item_id)
            continue
        mark = batch_mark_of(member)
        if mark is None or mark.get("stage") != MARK_SEARCH:
            continue
        identity = resolve_candidate(anchor.candidates, member.candidate)
        if identity.get("formula") == anchor.consensus_formula and str(
            identity.get("ionization_mechanism_id")
        ) == str(anchor.ionization_mechanism_id):
            searched[anchor.batch_peak_id] = anchor
    # A monoisotopic reading a member lacks, with the search's isotope lines
    # of it, which the measurement reads beside it as the search's own
    # propagation does; a line alone is measured through its owner.
    owners = {
        batch_peak_id
        for batch_peak_id, anchor in searched.items()
        if not anchor.isotopologue_of
        and unread.get(batch_peak_id)
        and anchor.ionization_mechanism_id
    }
    annotations = {
        batch_peak_id: Annotation(
            formula=anchor.consensus_formula,
            ion_formula=anchor.consensus_ion_formula,
            ionization_mechanism_id=anchor.ionization_mechanism_id,
            role=ROLE_ISO_CHILD if anchor.isotopologue_of else ROLE_M0,
            owner_batch_peak_id=anchor.isotopologue_of or None,
        )
        for batch_peak_id, anchor in searched.items()
        if batch_peak_id in owners or anchor.isotopologue_of in owners
    }
    samples = {sample for key in owners for sample in unread[key]}
    return annotations, samples


async def partition_sample_counts(
    session, sample_batch_id: str, partition: tuple | None = None
) -> dict[tuple, int]:
    """How many samples each of the batch's partitions holds in the fold:
    the distinct samples among its anchors' members.

    A partition is the fold's: the ionization mode and the instrument type an
    anchor was minted under (``BatchPeak.ionization_mode_id``,
    ``intensity_variable``), whose samples are the spectra its peaks can be
    in. A sample of the batch that was never folded, or not into that
    partition, is in no count. The search splits on it
    (:func:`_occurrence_table`) and the batch ledger serves it as each row's
    N (``batch_peaks_records.get_batch_peak_ledger``): one statement, so the
    two cannot drift.

    Each (partition, sample) pair is made distinct first and then counted,
    rather than ``count(DISTINCT sample)`` per partition: Postgres sorts every
    member for the latter, and hashes the pairs for the former, about six
    times faster on a batch of 1.5M members for the same count (MAS-1205).

    A sample's detail row reads its batch peak's own partition only
    (``partition``), so its N is the ledger's for that partition.

    :param partition: (ionization mode id, intensity variable) to count alone;
        None for every partition of the batch.
    :return: (ionization mode id, intensity variable) -> its folded samples.
    """
    pairs = (
        select(
            BatchPeak.ionization_mode_id,
            BatchPeak.intensity_variable,
            BatchPeakOccurrence.sample_item_id,
        )
        .join(
            BatchPeakOccurrence,
            BatchPeakOccurrence.batch_peak_id == BatchPeak.batch_peak_id,
        )
        .where(BatchPeak.sample_batch_id == sample_batch_id)
        .distinct()
    )
    if partition is not None:
        mode, unit = partition
        pairs = pairs.where(
            BatchPeak.ionization_mode_id.is_not_distinct_from(mode),
            BatchPeak.intensity_variable.is_not_distinct_from(unit),
        )
    pairs = pairs.subquery()
    rows = (
        await session.execute(
            select(
                pairs.c.ionization_mode_id, pairs.c.intensity_variable, func.count()
            ).group_by(pairs.c.ionization_mode_id, pairs.c.intensity_variable)
        )
    ).all()
    return {(mode, unit): int(n) for mode, unit, n in rows}


async def _occurrence_table(
    session, sample_batch_id: str
) -> tuple[dict[str, Occurrence], dict[tuple, Optional[float]]]:
    """The batch's persistent anchors and each partition's split, read off the
    fold: every anchor's members and every partition's samples, counted.

    A partition is the fold's: the ionization mode and the instrument type an
    anchor was minted under, whose samples are the spectra its peaks can be
    in. Counted off the members rather than read off ``n_present``, which is
    as fresh as the anchor's last consensus.

    :return: :func:`persistent_anchors`' answer.
    """
    partition = (BatchPeak.ionization_mode_id, BatchPeak.intensity_variable)
    joined = BatchPeakOccurrence.batch_peak_id == BatchPeak.batch_peak_id
    counts = (
        await session.execute(
            select(BatchPeak.batch_peak_id, *partition, func.count())
            .join(BatchPeakOccurrence, joined)
            .where(BatchPeak.sample_batch_id == sample_batch_id)
            .group_by(BatchPeak.batch_peak_id, *partition)
        )
    ).all()
    return persistent_anchors(
        ((anchor, (mode, unit), int(n)) for anchor, mode, unit, n in counts),
        await partition_sample_counts(session, sample_batch_id),
    )


async def _held_by_persistence(sample_batch_id: str, anchor_ids: set[str]) -> int:
    """How many of ``anchor_ids`` the persistence rule holds at candidate:
    their reading is the one elected on persistence alone, nothing
    corroborates it, and the samples' vote did not already put it lower."""
    if not anchor_ids:
        return 0
    async with async_session() as session:
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.sample_batch_id == sample_batch_id,
                        BatchPeak.batch_peak_id.in_(sorted(anchor_ids)),
                    )
                )
            )
            .scalars()
            .all()
        )
    return sum(
        anchor.consensus_tier == TIER_CANDIDATE
        and any(
            isinstance(reason, dict) and reason.get("rule") == REASON_PERSISTENCE_ONLY
            for reason in (anchor.provenance or {}).get(TIER_REASONS_KEY) or []
        )
        for anchor in anchors
    )


async def _search_sample(
    sample_item_id: str,
    target_peak_ids: set[str],
    config: PeakAssignmentConfig,
    persistent_peak_ids: frozenset[str] = frozenset(),
    explained: dict[str, dict] | None = None,
) -> tuple[list[dict], int, set[str]]:
    """The search over one sample's representative peaks, in the context of its
    whole spectrum: the stage list's BATCH_SEARCH path (``pipeline.py``).

    The run's stages, every one of them, with the search on the representatives
    proposed and the sample's recorded measurement: its chemistry resolved and
    its source's peaks claimed as a run's are, the search and the halogen-twin
    re-read after it, the seeded re-score, and the judging a run's rows get
    (the mass gate at the sample's recorded calibration, the partner gate told
    what the lists name, the cross-channel pass, the tiering rules and the
    claims), then the identification level. What the judging weighs a reading
    against is what the search read in this sample: the batch ledger holds
    the sample's other readings.

    :param persistent_peak_ids: The representatives whose anchors are
        persistent, which the search takes however faint.
    :param explained: Filled, where given, with why each representative it
        left without a formula has none, by its peak
        (``pipeline.keep_search_rows``).
    :return: The judged rows on the peaks it explained - the representatives
        and any isotopologue peaks it paired to them, shaped as ledger rows
        that will never be written - the number of this sample's
        representatives the cap left unsearched, and the representatives
        persistence alone admitted. A batch run has one config for many
        samples and no per-sample run row to stamp, so the count is carried
        out to the batch's own result instead: an anchor nobody searched is not
        an anchor nothing could explain, and the counts are otherwise
        indistinguishable.
    """
    sample = await fetch_sample(sample_item_id)
    ctx = await run_stages(
        RunContext(
            path=BATCH_SEARCH,
            sample=sample,
            config=config,
            run_id=fold_run_id(sample_item_id),
            keep=keep_search_rows,
            targets=frozenset(target_peak_ids),
            persistent_peak_ids=frozenset(persistent_peak_ids),
            explained_peak_ids=await _explained_peaks(sample),
        )
    )
    if explained is not None:
        explained.update(ctx.unexplained_peaks)
    return ctx.result


async def _explained_peaks(sample) -> frozenset[str]:
    """The peaks of a sample its batch ledger already explains: a member that
    reads a formula, and one a pre-pass claimed.

    What a run's Stage A and pre-passes are to its search, the batch ledger is
    to the batch search: a peak it explains is neither a halogen twin's peak
    nor its twin, and the search writes no row onto it.

    :param sample: The sample view row.
    :return: Their sample peak ids.
    """
    async with async_session() as session:
        peaks = (
            (
                await session.execute(
                    select(BatchPeakOccurrence.sample_peak_id)
                    .join(
                        BatchPeak,
                        BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                    )
                    .where(
                        BatchPeak.sample_batch_id == sample.sample_batch_id,
                        BatchPeakOccurrence.sample_item_id == sample.sample_item_id,
                        or_(
                            BatchPeakOccurrence.candidate.is_not(None),
                            BatchPeakOccurrence.role.in_(sorted(CLAIMED_ROLE_CODES)),
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
    return frozenset(str(peak) for peak in peaks)


async def _apply_search_rows(
    sample_batch_id: str,
    sample_item_id: str,
    readings: list[Reading],
) -> int:
    """Write the merged search's readings onto one sample's members and their
    anchors' registries, under the batch's fold lock.

    Only members of searched anchors carry a reading (:func:`search_readings`):
    a row the search produced for a peak that already had an assignment (an
    isotopologue it paired to a Stage-A peak, say) is left alone. The members
    are read again under the lock, and one a pre-pass has claimed since is
    left alone too.

    :return: How many members were written.
    """
    if not readings:
        return 0
    written = 0
    async with async_session() as session:
        await _acquire_batch_fold_lock(session, sample_batch_id)
        members = (
            (
                await session.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.sample_item_id == sample_item_id,
                        BatchPeakOccurrence.batch_peak_id.in_(
                            sorted({reading.batch_peak_id for reading in readings})
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        members_by_peak = {member.sample_peak_id: member for member in members}
        anchors = {
            anchor.batch_peak_id: anchor
            for anchor in (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.batch_peak_id.in_(
                            [member.batch_peak_id for member in members]
                        )
                    )
                )
            )
            .scalars()
            .all()
        }
        for reading in readings:
            row = reading.row
            member = members_by_peak.get(row["sample_peak_id"])
            if member is None or member.role in CLAIMED_ROLE_CODES:
                continue
            anchor = anchors[member.batch_peak_id]
            registry = list(anchor.candidates or [])
            index = candidate_index(
                registry,
                row["assigned_formula"],
                row.get("ion_formula"),
                row.get("ionization_mechanism_id"),
                source=SOURCE_UNTARGETED,
            )
            if len(registry) != len(anchor.candidates or []):
                anchor.candidates = registry
            mark_member(member, MARK_SEARCH)
            member.candidate = index
            member.tier = tier_code(row["tier"])
            member.fit_score = row.get("fit_score")
            member.role = role_code(row["role"])
            member.owner_batch_peak_id = reading.owner_batch_peak_id
            member.p_correct = None  # the untargeted stage is uncalibrated
            written += 1
        await touch_ledger(session, sample_batch_id)
        await session.commit()
    return written


def _new_counts(
    n_searched: int,
    n_searched_before: int,
    again: dict[str, "Annotation"],
    splits: dict[tuple, Optional[float]],
) -> dict:
    """The counts a search reports (:func:`run_batch_untargeted_search`),
    before it searches."""
    return {
        "anchors_searched": n_searched,
        # Unassigned batch peaks the last search searched and found nothing
        # for, left out because nothing that search read of them has changed.
        "anchors_searched_before": n_searched_before,
        # Batch peaks the search assigned before whose reading is measured
        # again on the members that read nothing yet.
        "anchors_measured_again": sum(
            1 for annotation in again.values() if annotation.role == ROLE_M0
        ),
        # Anchors the cap kept out of the search. Zero unless a caller set
        # `max_untargeted_peaks` or a sample carries more representatives than
        # the ceiling; reported because a blank anchor means something different
        # when nothing looked at it.
        "anchors_unsearched": 0,
        # Anchors searched because their peak is persistent, which the floor or
        # the cap would have left out, and how many of their readings the
        # persistence rule holds at candidate after the pass.
        "anchors_admitted_by_persistence": 0,
        "anchors_held_by_persistence": 0,
        # Each partition's split of its occurrence distribution, None where it
        # has none (too few spectra, or no two shares apart).
        "persistence_splits": [
            {
                "ionization_mode_id": mode,
                "intensity_variable": unit,
                "split": None if split is None else round(split, 4),
            }
            for (mode, unit), split in sorted(
                splits.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))
            )
        ],
        "anchors_annotated": 0,
        "members_propagated": 0,
        "samples_searched": 0,
        # Samples searched a second time after the merge dropped one of their
        # representatives' standalone readings (`merge_search_rows`).
        "samples_researched": 0,
        # Anchors a sample's own search read on their own and that took the
        # isotopologue reading another sample's search gave them instead.
        "isotopologues_carried": 0,
        "samples_rescored": 0,
        "samples_failed": 0,
    }


def _progress(
    sample_batch_id: str,
    item_index: int,
    total: int,
    message: str,
    user_id: Optional[int],
    process_id: Optional[str],
    parent_id: Optional[str],
) -> UserNotification:
    return UserNotification(
        process_id=process_id,
        parent_id=parent_id,
        type=NOTIFICATION_TYPE,
        status="pending",
        message=message,
        data={
            "sample_batch_id": sample_batch_id,
            "_room_ids": [sample_batch_id],
            "_user_id": user_id,
            "_total_samples": total,
            "_item_index": item_index,
        },
    )


async def run_batch_untargeted_search(
    sample_batch_id: str,
    config: PeakAssignmentConfig,
    user_id: Optional[int] = None,
    process_id: Optional[str] = None,
    parent_id: Optional[str] = None,
    batch_peak_run_id: Optional[str] = None,
    stop: Optional[Callable[[], Awaitable[None]]] = None,
) -> dict:
    """Search every unassigned anchor of a batch once, then propagate.

    Two passes, one progress bar: the search over each sample that holds a
    representative, then the seeded re-score over each sample that holds a
    member of an annotated anchor. Between them the samples' rows are merged
    into one reading per anchor (:func:`merge_search_rows`), a sample whose
    standalone reading of a peak gave way to an isotopologue reading from
    another sample is searched again without that peak, and only then is
    anything written. Every anchor touched is recomputed once at the end, so
    the consensus - and with it the batch ledger and every derived Sample
    view - reflects the new members.

    An anchor the last search found nothing for is left out while nothing
    that search read of it has changed (:func:`searched_in_vain`), never
    under a cap; a sample left with no representative is not searched.

    Before any search the batch's occurrence table is read
    (:func:`_occurrence_table`): which anchors are persistent, so each
    sample's search takes their representatives however faint. An anchor
    persistence alone admitted is marked once the samples' rows are merged,
    before anything else is written, so the consensus pass at the end - also
    one that runs after a stop - holds the reading the search elected there.

    :param batch_peak_run_id: The batch run the search writes under, named on
        the persistence records.
    :return: Counts: anchors searched, anchors annotated, members assigned by
        propagation, samples searched, searched again and re-scored, the
        anchors that took an isotopologue reading from another sample, the
        anchors persistence alone admitted and those the rule holds at
        candidate, and each partition's split.
    """
    async with async_session() as session:
        anchors, members = await _unassigned_anchors_and_members(
            session, sample_batch_id
        )
        persistent, splits = await _occurrence_table(session, sample_batch_id)
        again, again_samples = await _readings_to_measure_again(
            session, sample_batch_id
        )
        key = (
            search_key(
                config,
                await library_read(session, sample_batch_id),
                await chemistry_read(session, sample_batch_id),
            )
            if anchors and config.max_untargeted_peaks is None
            else None
        )
    representatives = choose_representatives(members)
    # The anchors the last search found nothing for, which this one would
    # read as that one did: left out.
    searched_before = {
        anchor_id: member
        for anchor_id, member in representatives.items()
        if searched_in_vain(
            # .get: the anchors and the members are two reads, and a fold
            # that commits between them can give a member of an anchor the
            # first did not return. No record reads as one to search.
            searched_empty_record_of(anchors.get(anchor_id)),
            key,
            member,
            anchor_id in persistent,
        )
    }
    counts = _new_counts(
        len(anchors) - len(searched_before), len(searched_before), again, splits
    )
    if not anchors and not again:
        return counts

    by_sample = group_by_sample(
        {
            anchor_id: member
            for anchor_id, member in representatives.items()
            if anchor_id not in searched_before
        }
    )
    # The representatives of persistent anchors, per sample: the peaks its
    # search takes however faint.
    persistent_peaks = {
        sample_item_id: frozenset(
            member.sample_peak_id
            for member in sample_representatives
            if member.batch_peak_id in persistent
        )
        for sample_item_id, sample_representatives in by_sample.items()
    }
    members_by_sample: dict[str, list] = defaultdict(list)
    for member in members:
        members_by_sample[member.sample_item_id].append(member)
    for sample_item_id in sorted(again_samples - set(members_by_sample)):
        members_by_sample[sample_item_id] = []

    reports = process_id is not None
    total = len(by_sample) + len(members_by_sample)
    step = 0

    async def report(message: str) -> None:
        # Before each sample: where a person asked the pass to stop, the stop
        # raises here, between two samples, and the finally below still
        # writes the consensus of what the samples before it committed.
        if stop is not None:
            await stop()
        if reports:
            await send_progress_user_notification(
                _progress(
                    sample_batch_id,
                    step,
                    total,
                    message,
                    user_id,
                    process_id,
                    parent_id,
                )
            )

    # Every sample's rows are collected before any is written: which reading an
    # anchor takes is decided over all of them (`merge_search_rows`), never by
    # the sample that happened to be searched last.
    rows_by_sample: dict[str, list[dict]] = {}
    unsearched_by_sample: dict[str, int] = {}
    explained_by_sample: dict[str, dict[str, dict]] = defaultdict(dict)
    # Per sample, the representatives its latest search took on persistence
    # alone.
    admitted_by_sample: dict[str, set[str]] = {}
    marked: set[str] = set()
    withheld: dict[str, set[str]] = defaultdict(set)
    # Samples whose search again failed: their first search stands, and
    # vouches for nothing it found nothing for.
    research_failed: set[str] = set()
    walked_the_batch = False
    try:
        for sample_item_id, sample_representatives in by_sample.items():
            await report(
                f"Searching untargeted compositions, sample {step + 1}/{total}."
            )
            try:
                (
                    rows_by_sample[sample_item_id],
                    unsearched_by_sample[sample_item_id],
                    admitted_by_sample[sample_item_id],
                ) = await _search_sample(
                    sample_item_id,
                    {member.sample_peak_id for member in sample_representatives},
                    config,
                    persistent_peaks[sample_item_id],
                    explained_by_sample[sample_item_id],
                )
                counts["samples_searched"] += 1
            except Exception:  # noqa: BLE001 - one bad sample must not abort the search
                # A sample reaches here for reasons that are about that sample
                # alone - a peak file that has moved, a spectrum that will not
                # read - and the other samples' anchors are still searchable.
                # Logged with the traceback: the caller only ever sees a count.
                count_unread(counts, sample_item_id)
                runtime.logger.exception(
                    f"The untargeted batch search failed for sample '{sample_item_id}'."
                )
            step += 1

        merge = merge_search_rows(rows_by_sample, members)
        for _ in range(MAX_RESEARCH_ROUNDS):
            # A sample whose representative lost its standalone reading to an
            # isotopologue reading from another sample is searched again
            # without that peak: the dropped election may have claimed lines
            # of the sample's other representatives, which now get read.
            fresh = {
                sample_item_id: peaks - withheld[sample_item_id]
                for sample_item_id, peaks in merge.withheld.items()
                if peaks - withheld[sample_item_id]
            }
            if not fresh:
                break
            total += len(fresh)
            for sample_item_id in sorted(fresh):
                withheld[sample_item_id] |= fresh[sample_item_id]
                await report(
                    "Searching again without the isotope lines found in other "
                    f"samples, sample {step + 1}/{total}."
                )
                try:
                    (
                        rows_by_sample[sample_item_id],
                        unsearched_by_sample[sample_item_id],
                        admitted_by_sample[sample_item_id],
                    ) = await _search_sample(
                        sample_item_id,
                        {member.sample_peak_id for member in by_sample[sample_item_id]}
                        - withheld[sample_item_id],
                        config,
                        persistent_peaks[sample_item_id],
                        explained_by_sample[sample_item_id],
                    )
                    counts["samples_researched"] += 1
                except Exception:  # noqa: BLE001 - the first search's rows stand
                    research_failed.add(sample_item_id)
                    # The sample's first search stands. The merge still drops
                    # the readings it would have withheld, and the lines those
                    # claimed, so nothing that contradicts the carried reading
                    # is written; the lines they freed stay unread.
                    runtime.logger.exception(
                        "Searching again failed for sample "
                        f"'{sample_item_id}'; its first search stands."
                    )
                step += 1
            merge = merge_search_rows(rows_by_sample, members)
        counts["anchors_unsearched"] = sum(unsearched_by_sample.values())
        # Marked before anything else is written: the consensus pass below
        # reads the record, also after a stop, and a member written without
        # it would read as a reading the search elected on its height.
        marked, counts["anchors_admitted_by_persistence"] = await write_search_records(
            sample_batch_id,
            key=key,
            persistent=persistent,
            searched_before={a: anchors[a] for a in searched_before},
            by_sample={s: by_sample[s] for s in rows_by_sample},
            read=set(search_readings(rows_by_sample, members)),
            annotations=merge.annotations,
            admitted_by_sample=admitted_by_sample,
            explained=explained_by_sample,
            vouched=lambda sample_item_id: (
                not unsearched_by_sample.get(sample_item_id)
                and sample_item_id not in research_failed
            ),
            batch_peak_run_id=batch_peak_run_id,
        )
        counts["isotopologues_carried"] = len(
            {
                (sample_item_id, peak)
                for dropped in (withheld, merge.withheld)
                for sample_item_id, peaks in dropped.items()
                for peak in peaks
            }
        )

        for sample_item_id, readings in merge.readings.items():
            try:
                await _apply_search_rows(sample_batch_id, sample_item_id, readings)
            except Exception:  # noqa: BLE001 - one bad sample must not abort the search
                count_unread(counts, sample_item_id)
                runtime.logger.exception(
                    "Writing the untargeted batch search failed for sample "
                    f"'{sample_item_id}'."
                )
        counts["anchors_annotated"] = len(merge.annotations)
        # The readings found now, and those the search found before that a
        # member folded in since does not carry yet.
        annotations = {**again, **merge.annotations}

        if annotations:
            for sample_item_id in members_by_sample:
                await report(
                    f"Measuring the found compositions, sample {step + 1}/{total}."
                )
                try:
                    counts["members_propagated"] += await _propagate_to_sample(
                        sample_batch_id,
                        sample_item_id,
                        annotations,
                        config,
                        mark=MARK_SEARCH,
                    )
                    counts["samples_rescored"] += 1
                except Exception:  # noqa: BLE001 - one bad sample must not abort the pass
                    count_unread(counts, sample_item_id)
                    runtime.logger.exception(
                        "Measuring the found compositions failed for sample "
                        f"'{sample_item_id}'."
                    )
                step += 1
        walked_the_batch = True
    finally:
        # In a finally for the reason `backfill_sample_batch_peaks` sets out at
        # length: every sample above has COMMITTED its members while the anchors
        # still describe the members they had before, and nothing else will fix
        # them - a later arriving fold recomputes only the anchors its own sample
        # touched. The vector is cancellation, which walks past the per-sample
        # `except` arms above because it is a BaseException.
        try:
            await recompute_batch_consensus(sample_batch_id, set(anchors) | set(again))
        except Exception:
            if walked_the_batch:
                raise
            # Already unwinding. Raising here would REPLACE the exception that
            # interrupted the loop - a CancelledError above all, which has to
            # reach the caller as a cancellation and not as a database error.
            runtime.logger.exception(
                "The untargeted batch search was interrupted and its deferred "
                "consensus pass then failed for batch "
                f"'{sample_batch_id}'. The anchors its committed samples touched "
                "still describe their previous members; rebuilding the ledger "
                "recomputes them."
            )
    counts["anchors_held_by_persistence"] = await _held_by_persistence(
        sample_batch_id, marked
    )
    return counts


def search_outcome(counts: dict, sample_batch_id: str) -> dict:
    """The controller result the background-task decorator reports from."""
    notification_data = {"sample_batch_id": sample_batch_id}
    before = counts.get("anchors_searched_before", 0)
    if (
        not counts["anchors_searched"]
        and not counts.get("anchors_measured_again")
        and not before
    ):
        return {
            "status": "partial",
            "message": (
                "No untargeted search was run: every batch peak of this batch "
                "already carries an assignment, or the batch has no batch peaks yet."
            ),
            "data": counts,
            "_notification_data": notification_data,
        }
    # A sample that raised is reported rather than left to the log: the counts
    # below are otherwise indistinguishable from a batch that simply had less
    # to find, and the anchors it holds were not searched.
    left = counts.get("anchors_unsearched", 0)
    unsearched = (
        f" {left} anchor{'s' if left != 1 else ''} "
        f"{'were' if left != 1 else 'was'} left unsearched by the peak cap."
        if left
        else ""
    )
    failed = counts.get("samples_failed", 0)
    skipped = (
        f" {failed} sample{'s' if failed != 1 else ''} could not be read and "
        f"{'were' if failed != 1 else 'was'} skipped."
        if failed
        else ""
    )
    # Said because these batch peaks were not searched: their reading stood,
    # and only the members folded in since were measured against it.
    measured_again = counts.get("anchors_measured_again", 0)
    again = (
        f" {measured_again} batch peak{'s' if measured_again != 1 else ''} the "
        "search assigned before "
        f"{'were' if measured_again != 1 else 'was'} measured again on the "
        "members folded in since."
        if measured_again
        else ""
    )
    searched_before = searched_before_note(before)
    # Said because it is the one place a sample's own reading of a peak was
    # overruled, and a user comparing a sample with the batch will see it.
    carried = counts.get("isotopologues_carried", 0)
    lines = (
        f" {carried} batch peak{'s' if carried != 1 else ''} "
        f"{'were' if carried != 1 else 'was'} read as an isotope line of a "
        "composition found in another sample."
        if carried
        else ""
    )
    # Said because the floor and the cap the user set did not decide these,
    # and a reading held at candidate on them needs its reason.
    admitted = counts.get("anchors_admitted_by_persistence", 0)
    held = counts.get("anchors_held_by_persistence", 0)
    if not held:
        holding = ""
    elif admitted == 1:
        holding = "; its reading is held at candidate"
    else:
        holding = f"; {held} of them {'are' if held != 1 else 'is'} held at candidate"
    persistence = (
        f" {admitted} batch peak{'s' if admitted != 1 else ''} under the "
        f"intensity floor or past the peak cap {'were' if admitted != 1 else 'was'} "
        f"searched because the peak recurs across the batch{holding}"
        + (
            " until an isotope line, another channel or a series of the batch "
            "corroborates the reading."
            if held
            else "."
        )
        if admitted
        else ""
    )
    return {
        "status": "partial" if failed else "success",
        "message": (
            f"Searched {counts['anchors_searched']} unassigned batch peak"
            f"{'s' if counts['anchors_searched'] != 1 else ''} across "
            f"{counts['samples_searched']} sample"
            f"{'s' if counts['samples_searched'] != 1 else ''}: "
            f"{counts['anchors_annotated']} assigned a composition, and "
            f"{counts['members_propagated']} member peak"
            f"{'s' if counts['members_propagated'] != 1 else ''} in other samples "
            f"measured against it.{searched_before}{again}{lines}{persistence}"
            f"{skipped}"
            f"{unsearched}"
        ),
        "data": counts,
        "_notification_data": notification_data,
    }


@api_controller_background_task(
    success_notification_rooms=["sample_batch_id"],
    success_reload=[("peak_assignment", "sample_batch_id")],
    error_notification_rooms=["sample_batch_id"],
)
async def search_batch_untargeted(
    sample_batch_id: str,
    config: PeakAssignmentConfig | None = None,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
    batch_peak_run_id: str | None = None,
    stop: Optional[Callable[[], Awaitable[None]]] = None,
) -> dict:
    """Run the untargeted composition search once per unassigned anchor of a
    batch, on each anchor's brightest member, and measure the result against
    the anchor's other members. Writes no per-sample run; emits
    ``peak_assignment_reload`` so the ledgers refresh.

    :param batch_peak_run_id: The run of the pass of the batch stages it runs
        in, which it writes into instead of opening a run of its own.
    :param stop: Awaited before each sample: the pass's cancel check, which
        raises where a person asked the pass to stop.
    """
    search_config = config or PeakAssignmentConfig()
    settings = search_config.model_dump(mode="json")
    # A batch run: the search's parameters go on the record, the current
    # run's state is snapshotted before the first anchor is touched, and the
    # run becomes current on completion - or is marked failed, the live
    # ledger then holding whatever the search wrote before it stopped.
    counts = await in_batch_run(
        sample_batch_id,
        ACTION_SEARCH,
        lambda run_id: run_batch_untargeted_search(
            sample_batch_id,
            search_config,
            user_id=user_id,
            process_id=process_id,
            parent_id=parent_id,
            batch_peak_run_id=run_id,
            stop=stop,
        ),
        batch_peak_run_id=batch_peak_run_id,
        config=settings,
        user_id=user_id,
    )
    return {**search_outcome(counts, sample_batch_id), "config": settings}


__all__ = [
    "Annotation",
    "CLAIMED_ROLE_CODES",
    "MAX_RESEARCH_ROUNDS",
    "MIN_PERSISTENCE_SPECTRA",
    "NOTIFICATION_TYPE",
    "Occurrence",
    "Reading",
    "SPLIT_BOUNDS",
    "SearchMerge",
    "_propagate_to_sample",
    "_takes_the_member",
    "choose_representatives",
    "group_by_sample",
    "measure_on_sample",
    "merge_search_rows",
    "occurrence_split",
    "owner_anchor_of",
    "partition_sample_counts",
    "persistent_anchors",
    "reads_annotation",
    "run_batch_untargeted_search",
    "search_batch_untargeted",
    "search_outcome",
    "search_readings",
]
