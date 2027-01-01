"""The propagation of a batch decision to the anchor's other members.

Each sample that holds a member of a decided anchor is measured against the
decided formula through the shared seeded scoring chain
(:func:`measure_on_sample`, one peak read and one match pass per sample), and
the members the seeded envelope reaches take the reading
(:func:`_write_measured_members`, :func:`_takes_the_member`). A member it does
not reach stays unassigned rather than inheriting a number. The untargeted
search (``batch_untargeted``), *Detect series*, a pin (``batch_curation``) and
a batch import run it, and read it through ``batch_untargeted``. It reads the
search's records from ``batch_search_plan`` and nothing of the search itself.
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select

from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_ISO_CHILD,
    candidate_index,
    mark_member,
    measured_state,
    resolve_candidate,
    role_code,
    tier_code,
)
from mascope_backend.api.new.peak_assignments.batch_runs import touch_ledger
from mascope_backend.api.new.peak_assignments.batch_search_plan import (
    CLAIMED_ROLE_CODES,
    Annotation,
)
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.engine import (
    evidence_for,
    formula_identity,
)
from mascope_backend.api.new.peak_assignments.fold_view import fold_run_id
from mascope_backend.api.new.peak_assignments.kept_measurement import PASS_KEPT
from mascope_backend.api.new.peak_assignments.pipeline import (
    PROPAGATION,
    AssignmentPath,
    RunContext,
    run_stages,
)
from mascope_backend.api.new.peak_assignments.row_terms import SOURCE_UNTARGETED
from mascope_backend.db import BatchPeak, BatchPeakOccurrence, async_session


async def _held_peaks(conditions: list) -> list:
    """The (anchor, sample peak) pairs of the members ``conditions`` select."""
    async with async_session() as session:
        return (
            await session.execute(
                select(
                    BatchPeakOccurrence.batch_peak_id,
                    BatchPeakOccurrence.sample_peak_id,
                ).where(*conditions)
            )
        ).all()


async def _propagate_to_sample(
    sample_batch_id: str,
    sample_item_id: str,
    annotations: dict[str, Annotation],
    config: PeakAssignmentConfig,
    *,
    only_unassigned: bool = True,
    source: str = SOURCE_UNTARGETED,
    skip_candidate: Optional[dict[str, int]] = None,
    displaced: Optional[list] = None,
    prefer_better: bool = False,
    path: AssignmentPath = PROPAGATION,
    series: Optional[dict[str, dict]] = None,
    mark: Optional[str] = None,
    engine: Optional[str] = None,
) -> int:
    """Measure the annotated anchors' readings on one sample and write the
    result onto its members of those anchors.

    The stage list's PROPAGATION path (``pipeline.py``): every stage of a run,
    with one given reading proposed per member and the sample's recorded
    measurement. Each annotated anchor's reading is proposed to its member as
    a list proposes its formula to a peak, measured as an ion in one seeded
    pass over the sample's peaks, elected as Stage A elects a list's reading,
    read as the row a run of the sample makes of it - a list's where the
    sample's lists hold its ion, the search's otherwise - and judged as a run
    judges that row - the mass gate at the sample's recorded calibration, the
    partner gate, the cross-channel pass, the tiering rules, the claims - so a
    member takes the tier a run of its sample gives the same reading
    (MAS-858). A member the reading's envelope did not take, or whose reading
    the judging read another way, keeps what it reads. A reagent member names
    its ion's registry entry, so it is not an unassigned member here, and the
    search does not write over the claim. Runs outside the fold lock, writes
    inside; in a pass, measures through its store (``kept_measurement``).

    The batch curation measures a pinned identity the same way, over every
    member rather than the unassigned ones (``only_unassigned=False``),
    skipping members that already carry it (``skip_candidate``, anchor id ->
    registry index) and archiving what each re-pointed member read before
    (``displaced``, appended to): a member the persistence rule holds at
    candidate at the tier it was measured at (``batch_peaks.measured_state``).
    ``source`` is recorded on a registry entry this write creates. A pin is a
    person's choice (``path=pipeline.PERSONS_CHOICE``): its reading is asked
    the spectrum's rules alone, as a hand assignment on a sample's row is.

    The series detection measures its proposals over every member too, and
    with ``prefer_better``: a member that already reads its peak another way
    takes the new reading only where its evidence is at least the member's
    own, one that already reads the same formula is left as it is, and one a
    pre-pass claimed or read as another peak's isotope line is not touched: a
    homologue is a reason to measure a formula, not to overrule a better one.
    It hands over its records (``series``, anchor id -> the record of the
    series that proposed the reading): a member's row that reads its anchor's
    proposal carries the record, as a run of the sample reads it off the batch
    once the anchor's consensus names the formula (``batch_lines.stamp_series``),
    the series being the second observation a proposal rests on. Meanwhile the
    batch serves no reader the record (``batch_peaks.standing_series_record``).

    A batch import names its engine (``engine``): a member it re-points is
    counted as that engine's on its batch peak, as a member folded from a run
    the engine published is (MAS-1438). Its fit is still this server's. With
    none, a batch stage's member names the in-app engine (``mark_member``),
    and a pin's keeps the engine it had.

    :return: How many members were assigned.
    """
    conditions = [
        BatchPeakOccurrence.sample_item_id == sample_item_id,
        BatchPeakOccurrence.batch_peak_id.in_(list(annotations)),
    ]
    if only_unassigned:
        conditions.append(BatchPeakOccurrence.candidate.is_(None))
    held = await _held_peaks(conditions)
    held_anchors = {anchor for anchor, _ in held}
    given = {
        anchor: annotation
        for anchor, annotation in annotations.items()
        if anchor in held_anchors
        and annotation.formula
        and annotation.ionization_mechanism_id
    }
    if not given:
        return 0
    records = series or {}

    async def keep(ctx: RunContext) -> int:
        return await _write_measured_members(
            sample_batch_id,
            sample_item_id,
            given,
            ctx.judged.rows,
            conditions,
            source=source,
            skip_candidate=skip_candidate,
            displaced=displaced,
            prefer_better=prefer_better,
            mark=mark,
            engine=engine,
        )

    ctx = await run_stages(
        RunContext(
            path=path,
            sample=await fetch_sample(sample_item_id),
            config=config,
            run_id=fold_run_id(sample_item_id),
            keep=keep,
            given=given,
            series_by_peak={
                str(peak): records[anchor] for anchor, peak in held if anchor in records
            },
            kept=PASS_KEPT.get(),
        )
    )
    return ctx.result


async def measure_on_sample(
    sample_item_id: str,
    annotations: dict[str, Annotation],
    config: PeakAssignmentConfig,
    path: AssignmentPath,
) -> RunContext:
    """Run a path's stages for annotated readings on one sample and keep
    nothing: what a propagation or a pin would write there, read back off the
    judged ledger (``batch_curation.measure_batch_peak_candidate``).

    :return: The pass, its judged rows on :attr:`RunContext.judged`.
    """

    async def keep(ctx: RunContext) -> RunContext:
        return ctx

    return await run_stages(
        RunContext(
            path=path,
            sample=await fetch_sample(sample_item_id),
            config=config,
            run_id=fold_run_id(sample_item_id),
            keep=keep,
            given=annotations,
        )
    )


def reads_annotation(row: dict, annotation: Annotation) -> bool:
    """Whether a judged row reads an annotated anchor's reading: its formula,
    through its mechanism, in its role."""
    return (
        formula_identity(row.get("assigned_formula"))
        == formula_identity(annotation.formula)
        and str(row.get("ionization_mechanism_id"))
        == str(annotation.ionization_mechanism_id)
        and row.get("role") == annotation.role
    )


async def _write_measured_members(
    sample_batch_id: str,
    sample_item_id: str,
    annotations: dict[str, Annotation],
    rows: list[dict],
    conditions: list,
    *,
    source: str,
    skip_candidate: Optional[dict[str, int]],
    displaced: Optional[list],
    prefer_better: bool,
    mark: Optional[str] = None,
    engine: Optional[str] = None,
) -> int:
    """Write the propagation's judged rows onto the sample's members, under the
    batch's fold lock: each member whose peak the judged ledger reads as its
    anchor's reading takes it, at the judged tier
    (:func:`_propagate_to_sample` says which members are written), and the
    batch's mark of the stage that wrote it (``mark``; none for a person's
    or an import's reading, which takes the batch's mark off), and the
    importing engine's name where one is given (``engine``).

    :return: How many members were assigned.
    """
    by_peak = {str(row["sample_peak_id"]): row for row in rows}
    assigned = 0
    async with async_session() as session:
        await _acquire_batch_fold_lock(session, sample_batch_id)
        members = (
            (await session.execute(select(BatchPeakOccurrence).where(*conditions)))
            .scalars()
            .all()
        )
        if not members:
            return 0
        anchors = {
            anchor.batch_peak_id: anchor
            for anchor in (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.batch_peak_id.in_([m.batch_peak_id for m in members])
                    )
                )
            )
            .scalars()
            .all()
        }
        for member in members:
            annotation = annotations.get(member.batch_peak_id)
            if annotation is None:
                continue
            if (
                skip_candidate
                and skip_candidate.get(member.batch_peak_id) == member.candidate
            ):
                continue
            row = by_peak.get(str(member.sample_peak_id))
            if row is None or not reads_annotation(row, annotation):
                continue
            anchor = anchors[member.batch_peak_id]
            if prefer_better and not _takes_the_member(
                member,
                anchor,
                annotation,
                evidence_for(row.get("fit_score"), annotation.formula) or 0.0,
            ):
                continue
            if displaced is not None:
                displaced.append(measured_state(member, anchor))
            registry = list(anchor.candidates or [])
            index = candidate_index(
                registry,
                annotation.formula,
                annotation.ion_formula,
                annotation.ionization_mechanism_id,
                source=source,
            )
            if len(registry) != len(anchor.candidates or []):
                anchor.candidates = registry
            mark_member(member, mark)
            member.candidate = index
            member.tier = tier_code(row["tier"])
            member.fit_score = row.get("fit_score")
            member.role = role_code(annotation.role)
            member.owner_batch_peak_id = annotation.owner_batch_peak_id
            member.p_correct = None
            if engine is not None:
                member.engine = engine
            assigned += 1
        await touch_ledger(session, sample_batch_id)
        await session.commit()
    return assigned


def _takes_the_member(
    member: Any, anchor: Any, annotation: Annotation, evidence: float
) -> bool:
    """Whether a reading measured at ``evidence`` takes a member that may
    already read its peak (``_propagate_to_sample``'s ``prefer_better``).

    :param member: The member, as loaded.
    :param anchor: Its anchor, for the registry its index names.
    :param annotation: The reading being measured.
    :param evidence: Its evidence on this member.
    :return: True where the member has no reading, or a weaker one of another
        formula; False for a claimed member, an isotope line, the same formula,
        or a reading at least as well measured.
    """
    if member.role in CLAIMED_ROLE_CODES or member.role == role_code(ROLE_ISO_CHILD):
        return False
    if member.candidate is None:
        return True
    current = resolve_candidate(anchor.candidates, member.candidate)
    if current.get("formula") == annotation.formula:
        return False
    held = evidence_for(member.fit_score, current.get("formula"))
    return held is None or evidence >= held
