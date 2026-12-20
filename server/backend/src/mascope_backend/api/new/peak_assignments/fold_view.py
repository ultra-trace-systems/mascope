"""The Sample view of a sample the batch ledger knows but no run describes.

A sample's peaks can be in the batch ledger without a per-sample run behind
them: its runs deleted outright or pruned after the fold, or - once ingest
folds a sample without writing a run (``docs/dev/peak_assignment_batch_primary.md``)
- never written at all. Each member row carries formula, tier, fit, intensity,
P(correct), role and family link, and names its ion formula and mechanism in
its anchor's candidate registry. That is enough to serve the Sample view, and
this module does so in the shape the run-backed reads use, so the ledger table,
the spectrum colouring, the inspector and the SDK need no second code path:

- the runs listing carries one synthetic, always-completed run per folded
  sample, engine :data:`FOLD_ENGINE`, listed after the real runs so a client
  that takes the first completed run still gets a real one where one exists;
- the ledger and detail reads answer for that run's id, and for its rows' ids,
  which name the anchor the member sits in (``fold-<batch_peak_id>``);
- a verdict can be recorded against a derived row - the verification is keyed
  on the peak, and the member carries the identity and score to snapshot;
- curation cannot: there is no row to edit, and the caller is told so with a
  409 rather than a 404 that would read as a stale id.

Derived rows are a lossy view of a run: no mass or abundance error, no isotope
label, no target ids, no evidence (the source is the registry entry's, where
the member that brought the identity recorded one). Those are per-sample numbers a
run computes and a member does not carry; the design note leaves them to an
on-demand re-score. The target compound is the one the member's own sample
matched (``BatchPeakOccurrence.target_compound_id``), None included where the
fold read it (``target_read``), else, for a member folded before the member
kept one or re-pointed since, its registry entry's
(``batch_peaks.candidate_index``), shared by every member of that identity. Neither is a claim the batch makes
about the row, so it stays out of ``target_compound_id``: the ledger and detail
reads only put what that compound declares on ``reference_listing``
(:func:`member_target_id`), as the batch ledger does for its consensus.

The engine tier and level are the anchor's: an import's verdict
(``engine_tier``, ``engine_level``) is kept on the batch peak, about the
identity its consensus names. A member shows them where the member is that
reading in its sample - an M0 member whose registry entry names the consensus
formula through the consensus mechanism - and no other row does: an isotope
line, a reagent, or a sample that dissents from the batch is not what the
engine judged (:func:`member_engine_tier`, :func:`member_engine_level`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import status
from sqlalchemy import and_, case, func, select

from mascope_backend.api.lib.exceptions.api_exceptions import CodedHTTPException
from mascope_backend.api.new.peak_assignments.batch_level import (
    standing_batch_level_record,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_M0,
    TIER_CODES,
    is_stale,
    mz_from_delta,
    resolve_candidate,
    role_code,
    role_name,
    tier_code,
    tier_name,
)
from mascope_backend.api.new.peak_assignments.confidence_served import served_detail
from mascope_backend.api.new.peak_assignments.config import (
    FOLD_ENGINE,
    PEAK_ASSIGNMENT_ENGINE_VERSION,
)
from mascope_backend.api.new.peak_assignments.engine import evidence_for
from mascope_backend.api.new.peak_assignments.member_levels import (
    SOURCE_BATCH,
    SOURCE_RUN,
    StatedLevel,
    member_level,
    member_p_correct,
    run_rows_of,
    states_level,
)
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_UNASSIGNED
from mascope_backend.api.new.peak_assignments.target_listing import with_target_listings
from mascope_backend.api.new.peak_assignments.tiers import TIER_UNASSIGNED
from mascope_backend.api.new.peak_assignments.unexplained import (
    LEDGER_COLUMNS,
    UNEXPLAINED,
    reason_of_code,
    record,
)
from mascope_backend.db import BatchPeak, BatchPeakOccurrence


#: Prefix of every identifier this module mints. A stored id never carries it:
#: ``gen_id`` draws from letters and digits only, so the hyphen alone tells a
#: derived id from a row's or a run's.
FOLD_ID_PREFIX = "fold-"

#: What a derived row's ``batch_level`` is of (:func:`member_batch_level`).
ABOUT_MEMBER = "member"
ABOUT_BATCH_PEAK = "batch_peak"

#: Error code of the 409 a write against a derived row answers with.
DERIVED_READ_ONLY_CODE = "derived_assignment_read_only"


# --- identifiers --------------------------------------------------------------


def fold_run_id(sample_item_id: str) -> str:
    """The id of the derived run of ``sample_item_id``: one per sample, stable."""
    return f"{FOLD_ID_PREFIX}{sample_item_id}"


def fold_assignment_id(batch_peak_id: str) -> str:
    """The id of a derived row: the anchor the member sits in. Unique within a
    sample because an anchor has at most one member per sample, and the routes
    that take it also take the sample."""
    return f"{FOLD_ID_PREFIX}{batch_peak_id}"


def is_fold_id(value: Optional[str]) -> bool:
    """Whether ``value`` is an id this module minted (a run's or a row's)."""
    return bool(value) and value.startswith(FOLD_ID_PREFIX)


def fold_id_target(value: str) -> str:
    """The sample or anchor id a derived id names."""
    return value[len(FOLD_ID_PREFIX) :]


class DerivedAssignmentReadOnlyException(CodedHTTPException):
    """A write named a derived row (409).

    There is no ``peak_assignment`` row behind a derived id, so the edit has
    nothing to land on. A 409 rather than a 404: the id is not stale, the sample
    simply has no run, and the remedy is to assign it.

    :param peak_assignment_id: The derived id that was addressed.
    :param sample_item_name: The sample, for the message.
    :param action: What was attempted, as a past participle ("curated").
    """

    error_code = DERIVED_READ_ONLY_CODE

    def __init__(self, peak_assignment_id: str, sample_item_name: str, action: str):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Assignment '{peak_assignment_id}' of sample '{sample_item_name}' "
                "is derived from the batch ledger rather than a row of an "
                f"assignment run, so it cannot be {action}. Assign the sample to "
                "get a ledger of its own."
            ),
        )


# --- the row shape ------------------------------------------------------------


def member_engine_tier(member: Any, anchor: Any, identity: dict) -> Optional[str]:
    """The importing engine's tier a member's row shows: the anchor's, on an M0
    member that reads the anchor's consensus identity; ``None`` on every other.

    The verdict is about the formula and mechanism the consensus named when the
    import wrote it (``batch_import.verdict_on_anchor``), so it reaches the
    member that is that reading in its sample and no other. ``derived_ledger``
    filters by the same rule (:func:`_engine_verdict_shown`).

    :param member: The sample's ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` it sits in.
    :param identity: The registry entry the member's index names.
    """
    return (
        anchor.engine_tier if _reads_engine_verdict(member, anchor, identity) else None
    )


def member_engine_level(member: Any, anchor: Any, identity: dict) -> Optional[str]:
    """The importing engine's level a member's row shows: the anchor's
    ``engine_level``, under :func:`member_engine_tier`'s rule. The level is the
    same verdict's, about the same identity, so it reaches the same row and no
    other.

    :param member: The sample's ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` it sits in.
    :param identity: The registry entry the member's index names.
    """
    return (
        anchor.engine_level if _reads_engine_verdict(member, anchor, identity) else None
    )


def member_batch_level(
    member: Any, anchor: Any, identity: dict, stated: StatedLevel
) -> Optional[dict]:
    """The batch's level on a member's row: ``level``, ``evidence`` and
    ``lift``, the batch peak's id, ``batch_level``, the batch peak's own level
    (the names a run's row carries the batch's overlay under,
    ``batch_level.row_batch_level``), and ``about``, what the level is of:

    - ``member``: the level the batch stated of this sample's peak, where no
      run's row stands behind it (``member_levels``), on a monoisotopic row; an
      isotope line shows its M0's.
    - ``batch_peak``: else the batch peak's own (step 5.8c), on the member that
      is the consensus reading in its sample, under
      :func:`member_engine_tier`'s rule, where the sample's run states none.

    None on every other row, and where no level of the batch stands for the
    consensus (``batch_level.standing_batch_level_record``). Neither is a run's
    of this sample, so the row's ``level`` stays None and a reader shows this
    one marked as the batch's. Not marked ``borrowed``: that is the batch's
    facts read on a run's own record, beside the run's level.

    :param member: The sample's ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` it sits in.
    :param identity: The registry entry the member's index names.
    :param stated: What is stated of the member (``member_levels.member_level``).
    """
    record = (
        standing_batch_level_record(anchor)
        if _reads_engine_verdict(member, anchor, identity)
        else None
    )
    own = record["level"] if record is not None else None
    if stated.source == SOURCE_BATCH and stated.level is not None:
        if role_name(member.role) != ROLE_M0:
            return None
        lines = {"evidence": stated.evidence, "lift": stated.lift}
        level, about = stated.level, ABOUT_MEMBER
    elif record is not None:
        lines = {"evidence": record.get("evidence"), "lift": record.get("lift")}
        level, about = own, ABOUT_BATCH_PEAK
    else:
        return None
    return {
        "level": level,
        **lines,
        "batch_peak_id": anchor.batch_peak_id,
        "batch_level": own,
        "about": about,
    }


def _reads_engine_verdict(member: Any, anchor: Any, identity: dict) -> bool:
    """Whether the member is the reading an import's verdict on its anchor is
    about: an M0 member whose registry entry names the consensus formula
    through the consensus mechanism."""
    formula = identity.get("formula")
    return (
        role_name(member.role) == ROLE_M0
        and bool(formula)
        and formula == anchor.consensus_formula
        and identity.get("ionization_mechanism_id") == anchor.ionization_mechanism_id
    )


def _engine_verdict_shown():
    """SQL for :func:`member_engine_tier`'s rule: the member's row shows its
    anchor's engine tier. No IS NOT NULL on the tier beside it: the filters
    that use this compare the tier, and a comparison with a NULL one is NULL,
    which a WHERE drops."""
    entry = BatchPeak.candidates[BatchPeakOccurrence.candidate]
    return and_(
        BatchPeakOccurrence.role == role_code(ROLE_M0),
        entry["formula"].as_string() == BatchPeak.consensus_formula,
        entry["ionization_mechanism_id"]
        .as_string()
        .is_not_distinct_from(BatchPeak.ionization_mechanism_id),
    )


def member_row(member: Any, anchor: Any, run_row: Any = None) -> dict:
    """One derived ledger row, in the shape of ``schemas.PeakAssignmentRecord``.

    Everything a member carries is passed through - its m/z recovered from the
    offset it stores, its tier and role from their codes, its formula from the
    registry entry it names; everything only a run computes is ``None``. A
    member with no tier or role reads as unassigned, which is what a member
    with no assignment is. The level is the member's (``member_levels``): the
    sample's run's, where its row reads the formula the member carries, is the
    row's own; the batch's goes under ``batch_level``.

    :param member: The sample's ``BatchPeakOccurrence`` (or anything carrying
        its attributes).
    :param anchor: The ``BatchPeak`` the member sits in.
    :param run_row: The run row the member was folded from, where it still
        exists (``member_levels.run_rows_of``).
    :return: The row, ready to validate as a ledger record.
    """
    identity = resolve_candidate(anchor.candidates, member.candidate)
    stated = member_level(member, identity.get("formula"), run_row)
    by_run = stated.source == SOURCE_RUN and (
        stated.level is not None and stated.formula == identity.get("formula")
    )
    owner = member.owner_batch_peak_id
    return {
        "peak_assignment_id": fold_assignment_id(member.batch_peak_id),
        "peak_assignment_run_id": fold_run_id(member.sample_item_id),
        "sample_item_id": member.sample_item_id,
        "sample_peak_id": member.sample_peak_id,
        "sample_peak_mz": mz_from_delta(anchor.mz, member.mz_delta_ppm),
        "sample_peak_intensity": (
            member.intensity if member.intensity is not None else 0.0
        ),
        "sample_peak_tof": None,
        "role": role_name(member.role) or ROLE_UNASSIGNED,
        "assigned_formula": identity.get("formula"),
        "ion_formula": identity.get("ion_formula"),
        "ionization_mechanism_id": identity.get("ionization_mechanism_id"),
        "isotope_label": None,
        "isotope_formula": None,
        "source": identity.get("source"),
        "fit_score": member.fit_score,
        "mz_error_ppm": None,
        "abundance_error": None,
        "tier": tier_name(member.tier) or TIER_UNASSIGNED,
        "engine_tier": member_engine_tier(member, anchor, identity),
        "engine_level": member_engine_level(member, anchor, identity),
        "level": stated.level if by_run else None,
        "level_evidence": stated.evidence if by_run else None,
        "level_lift": stated.lift if by_run else None,
        # The batch's level, beside the row's own: what a reader shows where
        # the sample's run states none, marked as the batch's.
        "batch_level": member_batch_level(member, anchor, identity, stated),
        "target_compound_id": None,
        "target_ion_id": None,
        "owner_peak_assignment_id": fold_assignment_id(owner) if owner else None,
        "evidence": None,
        # Served off the curve of the run row the member was folded from,
        # None while it is provisional (member_levels.member_p_correct).
        "p_correct": member_p_correct(member, run_row),
        "p_correct_provisional": None,
        "corroboration_adducts": None,
        "corroboration_channels": None,
        "candidate_density": None,
        # What a list calls the formula, as the member's registry entry
        # recorded it when a member matched it from one.
        "reference_listing": identity.get("listing"),
        "batch_peak_id": member.batch_peak_id,
        **_member_unexplained(member, identity),
    }


def _member_unexplained(member: Any, identity: dict) -> dict:
    """The ledger's record columns (``unexplained.LEDGER_COLUMNS``) of a
    derived row: the reason its member keeps as a code
    (``batch_peak_occurrence.unexplained``), where it reads no formula, and
    nothing more - the step, the count and the refused candidates stay on the
    run's row."""
    columns = dict.fromkeys(LEDGER_COLUMNS)
    if not identity.get("formula"):
        columns["unexplained"] = reason_of_code(getattr(member, "unexplained", None))
    return columns


def member_target_id(member: Any, anchor: Any) -> str | None:
    """The target compound this member's sample matched its identity to, or
    None.

    The member's own (``BatchPeakOccurrence.target_compound_id``), which the
    fold writes: two members that matched two isomeric compounds through one
    ion share a registry entry, and the entry keeps the first compound only.
    A member the fold wrote (``target_read``) reads its own and nothing else:
    one whose peak matched no target names none, though an earlier member
    brought a compound to its entry (MAS-1218). Where the fold did not read
    it - folded before the flag, or re-pointed by a batch stage, a pin or an
    import (``batch_peaks.mark_member``) - its own answers where set, else its
    registry entry, as it did for every member before, until the sample folds
    again.

    Only for the display (``reference_listing.target``, through
    :func:`~mascope_backend.api.new.peak_assignments.target_listing.with_target_listings`'s
    ``target_of``): the entry is every member's of that identity, a later
    member's target is added to an entry an earlier one made without, and a
    deleted compound is not cleared from it, so the row's own
    ``target_compound_id`` stays None. A compound that is gone names no
    listing, since ``target_candidates`` finds none for it.

    :param member: The sample's ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` the member sits in.
    :return: The compound id, or None.
    """
    own = getattr(member, "target_compound_id", None)
    if own or getattr(member, "target_read", False):
        return own or None
    identity = resolve_candidate(anchor.candidates, member.candidate)
    return identity.get("target_compound_id") or None


def member_detail(member: Any, anchor: Any, run_row: Any = None) -> dict:
    """The derived row plus the inspector detail, from the anchor.

    The alternatives are the other identities the anchor's members have carried
    - what the batch saw this m/z as elsewhere - each with the evidence share
    the consensus gave that formula when it has one. The provenance is the
    anchor's consensus record with the anchor's own summary under
    ``batch_peak``, and this member's P(correct) in place of the anchor's.

    :param member: The sample's ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` the member sits in.
    :param run_row: As for :func:`member_row`.
    :return: The full row, ready to validate as a detail record.
    """
    row = member_row(member, anchor, run_row)
    shares = {
        entry.get("formula"): entry
        for entry in anchor.alternatives or []
        if isinstance(entry, dict)
    }
    alternatives = []
    for index, entry in enumerate(anchor.candidates or []):
        # A source ion's entry names no formula: it is what a claimed member
        # was, not a reading this peak could take.
        if (
            index == member.candidate
            or not isinstance(entry, dict)
            or not entry.get("formula")
        ):
            continue
        share = shares.get(entry.get("formula"), {})
        alternatives.append(
            {
                "assigned_formula": entry.get("formula"),
                "ion_formula": entry.get("ion_formula"),
                "ionization_mechanism_id": entry.get("ionization_mechanism_id"),
                "source": FOLD_ENGINE,
                "evidence_share": share.get("evidence_share"),
                "n_members": share.get("n"),
                # The registry index: what a batch-level curation names.
                "candidate": index,
            }
        )
    provenance = anchor.provenance if isinstance(anchor.provenance, dict) else {}
    # A record the consensus keeps marked stale stands for no reading the row
    # could carry (``batch_peaks.kept_record``). The rest is served as a run
    # row's archives are, with no run: the members a batch record displaced
    # keep the p_correct they were read at, and no curve answers for it here.
    served = served_detail(
        {
            "alternatives": alternatives,
            "provenance": {k: v for k, v in provenance.items() if not is_stale(v)},
        },
        None,
    )
    row["alternatives"] = served["alternatives"]
    row["provenance"] = {
        **served["provenance"],
        "batch_peak": {
            "batch_peak_id": anchor.batch_peak_id,
            "mz": anchor.mz,
            "consensus_formula": anchor.consensus_formula,
            "consensus_ion_formula": anchor.consensus_ion_formula,
            "consensus_tier": anchor.consensus_tier,
            "consensus_role": anchor.consensus_role,
            "support_fraction": anchor.support_fraction,
            "n_present": anchor.n_present,
            "is_ambiguous": bool(anchor.is_ambiguous),
            "best_fit_score": anchor.best_fit_score,
        },
        # The member's own, served as the row's is (member_p_correct): it
        # stands over the anchor's member maximum spread in above.
        "p_correct": member_p_correct(member, run_row),
    }
    # Why this member reads nothing is its own record, not the batch peak's:
    # the anchor's speaks for all its samples (``batch_unexplained``).
    row["provenance"].pop(UNEXPLAINED, None)
    if row["unexplained"] is not None:
        row["provenance"][UNEXPLAINED] = record(row["unexplained"])
    return row


@dataclass
class VerificationTarget:
    """What the verification write reads off the judged assignment, for a
    derived row: the peak identity and the score to snapshot, and no row-level
    links - as for a verdict whose run was later pruned."""

    sample_item_id: str
    sample_peak_id: str
    assigned_formula: Optional[str]
    ionization_mechanism_id: Optional[str]
    fit_score: Optional[float]
    provenance: dict = field(default_factory=dict)
    peak_assignment_id: Optional[str] = None
    peak_assignment_run_id: Optional[str] = None


def verification_target(member: Any, anchor: Any) -> VerificationTarget:
    """The verification snapshot of a derived row.

    The evidence is derived here rather than left unset: it is the score the
    confidence calibration fits its curve over, and a verdict that carries none
    is filtered out of the label pool. A member holds the fit the fold measured
    and the anchor names the formula, which is exactly what
    :func:`~mascope_backend.api.new.peak_assignments.engine.evidence_for` takes.

    :param member: The sample's ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` the member sits in.
    """
    identity = resolve_candidate(anchor.candidates, member.candidate)
    formula = identity.get("formula")
    return VerificationTarget(
        sample_item_id=member.sample_item_id,
        sample_peak_id=member.sample_peak_id,
        assigned_formula=formula,
        ionization_mechanism_id=identity.get("ionization_mechanism_id"),
        fit_score=member.fit_score,
        provenance={
            "p_correct": member.p_correct,
            "evidence": evidence_for(member.fit_score, formula),
        },
    )


# --- reads --------------------------------------------------------------------


def _members_of(sample_item_id: str):
    return (
        select(BatchPeakOccurrence, BatchPeak)
        .join(BatchPeak, BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id)
        .where(BatchPeakOccurrence.sample_item_id == sample_item_id)
    )


async def member_count(session, sample_item_id: str) -> int:
    """How many anchors of its batch the sample is a member of."""
    return (
        await session.execute(
            select(func.count())
            .select_from(BatchPeakOccurrence)
            .where(BatchPeakOccurrence.sample_item_id == sample_item_id)
        )
    ).scalar_one()


async def fold_run_record(session, sample: Any) -> Optional[dict]:
    """The derived run of ``sample``, or ``None`` when the batch ledger does not
    know it.

    Shaped as ``schemas.PeakAssignmentRunRecord``. It carries no creation time,
    so a client ordering completed runs by it sorts this one last - the same
    place the runs listing puts it - and a completion time that is the last
    write to any anchor the sample sits in, the nearest thing to when its
    ledger was last derived.

    :param session: An open session.
    :param sample: The sample view row.
    """
    members = await member_count(session, sample.sample_item_id)
    if not members:
        return None
    last_written = (
        await session.execute(
            select(func.max(BatchPeak.batch_peak_utc_modified))
            .join(
                BatchPeakOccurrence,
                BatchPeakOccurrence.batch_peak_id == BatchPeak.batch_peak_id,
            )
            .where(BatchPeakOccurrence.sample_item_id == sample.sample_item_id)
        )
    ).scalar_one()
    return {
        "peak_assignment_run_id": fold_run_id(sample.sample_item_id),
        "sample_item_id": sample.sample_item_id,
        "engine": FOLD_ENGINE,
        "engine_version": PEAK_ASSIGNMENT_ENGINE_VERSION,
        "status": "completed",
        "config": {
            "derived_from": "batch_peaks",
            "sample_batch_id": sample.sample_batch_id,
            "ionization_mode_id": sample.ionization_mode_id,
            "n_members": members,
        },
        "tier_bands": None,
        "calibration": None,
        "confidence_calibration": None,
        "sigma_ppm": None,
        "sigma_source": None,
        "mu_ppm": None,
        "mu_source": None,
        "decoy": None,
        "peaks_current": None,
        "error": None,
        "peak_assignment_run_utc_created": None,
        "peak_assignment_run_utc_completed": last_written,
    }


async def fold_member(session, sample_item_id: str, batch_peak_id: str):
    """The sample's member of ``batch_peak_id`` with its anchor, or ``None``."""
    row = (
        await session.execute(
            _members_of(sample_item_id).where(
                BatchPeakOccurrence.batch_peak_id == batch_peak_id
            )
        )
    ).first()
    return (row[0], row[1]) if row is not None else None


async def fold_detail(session, member: Any, anchor: Any) -> dict:
    """:func:`member_detail`, with the run row behind the member read."""
    run_rows = await run_rows_of(session, [member])
    return member_detail(member, anchor, run_rows.get(member.peak_assignment_id))


async def _derived_rows(session, members) -> list[dict]:
    """The rows of a page of members, each with the run row behind its member
    read for its level, and its target's listing."""
    run_rows = await run_rows_of(session, [member for member, _ in members])
    rows = [
        member_row(member, anchor, run_rows.get(member.peak_assignment_id))
        for member, anchor in members
    ]
    # What the target the batch matched each identity to declares, without
    # naming it as the row's own target (member_target_id). Keyed by the row
    # object: nothing on a derived row is unique to it.
    target_of = {
        id(row): member_target_id(member, anchor)
        for row, (member, anchor) in zip(rows, members, strict=True)
    }
    await with_target_listings(session, rows, lambda row: target_of.get(id(row)))
    return rows


def _plain(value: Any) -> Any:
    """A filter value as it was named: an enum member's value, else itself."""
    return getattr(value, "value", value)


async def derived_ledger(
    session,
    sample: Any,
    *,
    tier: Any = None,
    engine_tier: Any = None,
    tier_disagrees: Optional[bool] = None,
    role: Any = None,
    source: Any = None,
    level: Any = None,
    limit: int,
    offset: int,
) -> Optional[dict]:
    """The sample's ledger read off the batch peaks, as the list route answers it.

    ``None`` when the batch ledger does not know the sample at all - the caller
    then answers as it always has for a sample with no run. The filters on an
    engine's own tier, and on whether it disagreed with the row's, reach only
    the rows that show one (:func:`member_engine_tier`); a row with none matches
    neither answer, as on a run-backed read: absence is not agreement. The
    source is on the identity the member's registry entry names, which is
    where ``member_row`` reads it from and where the export writes it, so a
    row that shows one has to be findable by it. The level is the member's
    (``member_levels``), a run's or the batch's; the batch peak's own, shown
    where a member states none, is not filtered by.

    :param session: An open session.
    :param sample: The sample view row.
    :param limit: Page size.
    :param offset: Rows to skip.
    :return: The response envelope, with ``total`` for paging, or ``None``.
    """
    if not await member_count(session, sample.sample_item_id):
        return None

    conditions = []
    # The member stores codes; a filter names a tier or a role. An unknown
    # name matches nothing, and a member with no code reads as unassigned.
    if tier:
        code = tier_code(_plain(tier))
        conditions.append(
            func.coalesce(BatchPeakOccurrence.tier, tier_code(TIER_UNASSIGNED))
            == (code if code is not None else -1)
        )
    if role:
        code = role_code(_plain(role))
        conditions.append(
            func.coalesce(BatchPeakOccurrence.role, role_code(ROLE_UNASSIGNED))
            == (code if code is not None else -1)
        )
    # The source is on the anchor's registry entry, which the member's
    # `candidate` index names - the same hop `member_row` makes to show it.
    # A member with no entry (unassigned, or an index the registry does not
    # reach) reads as NULL here and so matches no source, which is right:
    # it displays none either.
    if source:
        conditions.append(
            BatchPeak.candidates[BatchPeakOccurrence.candidate]["source"].as_string()
            == _plain(source)
        )
    if level:
        conditions.append(states_level(_plain(level)))
    if engine_tier or tier_disagrees is not None:
        conditions.append(_engine_verdict_shown())
    if engine_tier:
        conditions.append(BatchPeak.engine_tier == _plain(engine_tier))
    if tier_disagrees is not None:
        # The row's tier is the member's code, the engine's a name: compare
        # codes. A name no code reads as is NULL here, so out both ways.
        engine_code = case(TIER_CODES, value=BatchPeak.engine_tier)
        member_code = func.coalesce(
            BatchPeakOccurrence.tier, tier_code(TIER_UNASSIGNED)
        )
        conditions.append(
            engine_code != member_code if tier_disagrees else engine_code == member_code
        )
    count = select(func.count()).select_from(BatchPeakOccurrence)
    if source or level or engine_tier or tier_disagrees is not None:
        # Only these filters reach the anchor, so only they pay for the
        # join; the ordinary read counts the member table alone.
        count = count.join(
            BatchPeak,
            BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
        )
    total = (
        await session.execute(
            count.where(
                BatchPeakOccurrence.sample_item_id == sample.sample_item_id,
                *conditions,
            )
        )
    ).scalar_one()
    # Ordered by the member's m/z - the anchor's plus its offset - with the
    # anchor id as a tiebreak, as the run-backed read orders by m/z and row
    # id: two peaks can share an m/z.
    members = (
        await session.execute(
            _members_of(sample.sample_item_id)
            .where(*conditions)
            .order_by(
                BatchPeak.mz
                * (1 + func.coalesce(BatchPeakOccurrence.mz_delta_ppm, 0) / 1e6),
                BatchPeakOccurrence.batch_peak_id,
            )
            .offset(offset)
            .limit(limit)
        )
    ).all()
    rows = await _derived_rows(session, members)

    return {
        "status": "success",
        "message": (
            f"Retrieved {len(rows)} of {total} batch-derived assignment"
            f"{'s' if total != 1 else ''} for sample '{sample.sample_item_name}'"
        ),
        "results": len(rows),
        "total": total,
        "data": rows,
    }
