"""The persistence record, the hold it asks for, and the flat-series flag.

An anchor the batch search took because its peak is persistent rather than
bright carries that admission (:func:`persistence_record_of`). The reading the
search elected on it alone is held at candidate until a second observation
corroborates it (:func:`hold_persistence_only`), and so are its members. The
flat-series flag (:func:`flat_series_record_of`) is display-only.

Split from ``batch_peaks``, which re-exports every public name here, so
``from ...batch_peaks import hold_persistence_only`` keeps working. Of its five
modules this one imports the three below it: ``batch_peak_terms``,
``batch_marks`` and ``batch_stage_records``. The consensus the hold reads comes
from ``batch_peaks.compute_consensus``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from mascope_backend.api.new.peak_assignments.batch_marks import member_state
from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    ROLE_M0,
    Consensus,
    _member,
    resolve_candidate,
    role_name,
    tier_code,
    tier_name,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    SERIES_KEY,
    _reads,
    is_stale,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_ASSIGNED, TIER_CANDIDATE


# --- persistence: the batch search's second admission (step 4.2b) ---------------

#: The anchor's provenance key the batch's untargeted search
#: (``batch_untargeted.py``) writes its record under where it searched the
#: anchor because its peak is persistent and not because of its height: the
#: share of its partition's spectra the peak is present in, the counts behind
#: it, the partition's split, the reading the search elected (``formula``,
#: ``ion_formula``, ``ionization_mechanism_id``; None where it elected no
#: monoisotopic reading), and the run.
PERSISTENCE_KEY = "persistence"

#: The anchor's provenance key for the reasons its batch-level rules record
#: about its reading, in the shape a run's rows carry theirs
#: (``tiering.py``: ``rule``, ``detail``, ``caps``), so a reader names them
#: with the same labels.
TIER_REASONS_KEY = "tier_reasons"

#: The rule names the persistence rule records, spelled again from
#: ``tiering.py`` for the reason :data:`ROLE_ISO_CHILD` is; a unit test holds
#: the spellings in step. The cap, and the three second observations that
#: lift it: a line of the reading's isotope pattern, another channel, a series.
REASON_PERSISTENCE_ONLY = "persistence_only"
REASON_SECOND_LINE = "second_line"
REASON_CORROBORATED = "corroborated"
REASON_SERIES_ANCHOR = "series_anchor"


def persistence_record_of(anchor: Any) -> Optional[dict]:
    """The persistence record an anchor carries under
    ``provenance.persistence``, or None.

    A record names the share its admission rested on; anything else under that
    key is not one. It is about the anchor's peak, so it stays whatever the
    anchor reads (:func:`compute_consensus`); the rule it feeds asks only the
    reading the search elected (:func:`persistence_asks`).
    """
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(PERSISTENCE_KEY)
    if isinstance(record, dict) and record.get("share") is not None:
        return record
    return None


def tier_reasons_of(anchor: Any) -> Optional[list]:
    """The reasons the anchor's batch-level rules recorded about its reading
    (:data:`TIER_REASONS_KEY`), or None where none did."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    reasons = provenance.get(TIER_REASONS_KEY)
    return reasons if isinstance(reasons, list) and reasons else None


def persistence_asks(consensus: "Consensus") -> Optional[dict]:
    """The persistence record the rule asks a consensus about, or None.

    Asked where the anchor carries a record whose search elected a
    monoisotopic reading, and the consensus still reads the peak so: that
    formula through that mechanism, on its own peak, as no source's ion and no
    other row's line. A pinned reading is a person's word and is not asked,
    nor is any other reading a later vote moved the anchor to: it was not
    elected on the persistence admission.

    :param consensus: A freshly computed consensus (:func:`compute_consensus`).
    """
    record = consensus.provenance.get(PERSISTENCE_KEY)
    if not isinstance(record, dict):
        return None
    if (
        consensus.isotopologue_of is not None
        or "manual" in consensus.provenance
        or not _reads(
            record, consensus.consensus_formula, consensus.ionization_mechanism_id
        )
    ):
        return None
    return record


def row_persistence(row: dict, anchor: Any) -> Optional[dict]:
    """The persistence record of the anchor a sample's row sits in, for the
    inspector; None where the anchor carries none.

    The record is about the peak - the share of its partition's spectra it
    was in, which is why the batch search took it - so every row on the peak
    is served it. The anchor's reasons ride with it (``tier_reasons``) only
    on a monoisotopic row that reads what the search elected there: they are
    about that reading. So does the anchor's tier (``consensus_tier``), which
    says what the reasons did to the reading - held at candidate, or already
    below it - where the row's own tier may be its run's.

    :param row: The sample's row, with ``role``, ``assigned_formula`` and
        ``ionization_mechanism_id``.
    :param anchor: The anchor its peak sits in, or None.
    """
    if anchor is None:
        return None
    record = persistence_summary(anchor)
    if record is None:
        return None
    reads = row.get("role") == ROLE_M0 and _reads(
        record, row.get("assigned_formula"), row.get("ionization_mechanism_id")
    )
    return {
        **record,
        "tier_reasons": tier_reasons_of(anchor) if reads else None,
        "consensus_tier": _member(anchor, "consensus_tier") if reads else None,
    }


@dataclass(frozen=True)
class PersistenceFacts:
    """What the batch holds beside an anchor's reading that the reading's own
    peak did not show: the second observations the persistence rule reads.

    Read by the controller rather than here, since both are facts about other
    batch peaks: :attr:`line_samples`, the samples that hold a committed line
    of the reading's isotope pattern (a member of another batch peak read as
    the reading's isotopologue, under the reading's formula), and
    :attr:`channels`, the other mechanisms through which the partition's
    batch peaks commit the same neutral.
    """

    line_samples: int = 0
    channels: tuple[str, ...] = ()


def _reason(rule: str, detail: str, *, caps: bool) -> dict:
    """One reason, in the shape ``tiering.py`` writes a run's row's."""
    return {"rule": rule, "detail": detail, "caps": caps}


def _percent(share: Any) -> str:
    try:
        return f"{100.0 * float(share):.0f} %"
    except (TypeError, ValueError):
        return "an unknown share"


def _plural(count: int, one: str, many: str) -> str:
    return one if count == 1 else many


def hold_persistence_only(consensus: "Consensus", facts: PersistenceFacts) -> bool:
    """Cap a reading the batch search elected on persistence alone, unless a
    second observation corroborates it; in place.

    A peak present in more of its partition's spectra than the batch's split
    of their occurrence distribution is a real ion whatever its height, which
    is why the search took it. It does not say which formula the ion is: at a
    few counts its isotope lines are under the picker and nothing in its own
    peak separates the elected formula from the others the window holds. So
    the reading is held at ``candidate`` (:data:`REASON_PERSISTENCE_ONLY`)
    until something besides the peak saw it - the second observations
    ``tiering.lone_peak_reason`` reads in a run: a line of its isotope pattern
    committed in a sample, the same neutral through another channel of the
    batch, a homologous series of the batch anchoring the formula. One lifts
    it, and each that holds is named instead (``second_line``,
    ``corroborated``, ``series_anchor``). The fit never does.

    Never promotes: an uncorroborated reading the vote put under ``assigned``
    keeps its tier, and the reason still says what the rule would take, as a
    run's reasons do (``caps``). The members are the controller's to hold
    with it (:func:`held_member_tiers`).

    :param consensus: The anchor's fresh consensus, carrying its persistence
        record (:func:`persistence_asks`); left as it is where the rule does
        not ask it.
    :param facts: What the batch holds beside the reading.
    :return: Whether the rule holds the reading: asked, and nothing
        corroborates it.
    """
    record = persistence_asks(consensus)
    if record is None:
        return False
    formula = consensus.consensus_formula
    standing: list[dict] = []
    if facts.line_samples > 0:
        standing.append(
            _reason(
                REASON_SECOND_LINE,
                "a line of its isotope pattern is committed with it in "
                f"{facts.line_samples} "
                f"{_plural(facts.line_samples, 'sample', 'samples')} of the batch",
                caps=False,
            )
        )
    if facts.channels:
        count = len(facts.channels)
        standing.append(
            _reason(
                REASON_CORROBORATED,
                f"the batch commits the same neutral through {count} other "
                f"{_plural(count, 'channel', 'channels')}",
                caps=False,
            )
        )
    series = consensus.provenance.get(SERIES_KEY)
    if (
        isinstance(series, dict)
        and series.get("has_anchor")
        and _reads(series, formula, consensus.ionization_mechanism_id)
    ):
        standing.append(
            _reason(
                REASON_SERIES_ANCHOR,
                "a homologous series of its batch anchors it, in "
                f"{series.get('unit') or 'its repeat unit'}",
                caps=False,
            )
        )
    if standing:
        consensus.provenance[TIER_REASONS_KEY] = standing
        return False
    consensus.provenance[TIER_REASONS_KEY] = [
        _reason(
            REASON_PERSISTENCE_ONLY,
            f"searched because its peak is in {record.get('n_present')} of its "
            f"partition's {record.get('n_samples')} spectra "
            f"({_percent(record.get('share'))}, above the batch's split at "
            f"{_percent(record.get('split'))}), not because of its height: "
            f"persistence says an ion is there, not that it is {formula}. No "
            "line of its isotope pattern is committed, no other channel of the "
            "batch commits its neutral and no series of the batch anchors it",
            caps=True,
        )
    ]
    if consensus.consensus_tier == TIER_ASSIGNED:
        consensus.consensus_tier = TIER_CANDIDATE
    return True


#: The key of a persistence record under which the members the rule holds
#: are kept, sample id -> the fit the member was measured at: the rule
#: stores each at ``candidate``, and the record is how a lift knows which to
#: put back at ``assigned``.
HELD_MEMBERS_KEY = "held_members"


def _held_member(member: dict, record: Optional[dict]) -> bool:
    """Whether the persistence rule holds this member: kept on the record
    (:data:`HELD_MEMBERS_KEY`) and still the one it held - the elected reading,
    monoisotopic, at ``candidate``, at the fit it was held at. A member a
    fold, a pin or a series has since re-measured is its own, even at an
    equal fit.

    :param member: A member as the recompute reads it, with
        ``sample_item_id``, ``tier``, ``fit_score``, ``role``,
        ``assigned_formula`` and ``ionization_mechanism_id`` (names, not
        codes).
    :param record: The anchor's persistence record, or None.
    """
    if record is None:
        return False
    held = record.get(HELD_MEMBERS_KEY) or {}
    sample = member.get("sample_item_id")
    return (
        sample in held
        and member.get("tier") == TIER_CANDIDATE
        and member.get("fit_score") == held[sample]
        and member.get("role") == ROLE_M0
        and _reads(
            record,
            member.get("assigned_formula"),
            member.get("ionization_mechanism_id"),
        )
    )


def measured_members(members: list[dict], record: Optional[dict]) -> list[dict]:
    """The members as they were measured, for the vote.

    Where the persistence rule holds a reading, its members are stored at
    ``candidate`` (:func:`held_member_tiers`), so a sample's own view reads
    the batch's cap. The vote still reads each at the tier its measurement
    gave it - otherwise a held reading could never vote its way back once a
    second observation arrives. A held member is read so while it is the one
    the rule held (:func:`_held_member`). One a fold has since replaced reads
    as stored.

    :param members: The anchor's members as the recompute reads them, with
        ``sample_item_id``, ``tier``, ``fit_score``, ``role``,
        ``assigned_formula`` and ``ionization_mechanism_id``.
    :param record: The anchor's persistence record, or None.
    :return: The members, each with ``stored_tier`` (its stored tier) and
        ``tier`` (as measured).
    """
    measured = []
    for member in members:
        tier = TIER_ASSIGNED if _held_member(member, record) else member.get("tier")
        measured.append({**member, "stored_tier": member.get("tier"), "tier": tier})
    return measured


def measured_state(member: Any, anchor: Any) -> dict:
    """:func:`member_state`, at the tier the member was measured at where the
    persistence rule holds it on ``anchor`` (:func:`measured_members`).

    What a pin archives of a member it re-points, for its release to put
    back. The pin lets go of the hold, and its recompute drops the record of
    the members held, so a release that put back the stored ``candidate``
    would put back a measurement nobody made, one no later lift could reach.
    Put back as measured, the member is held again by the release's own
    recompute where the rule still asks.

    :param member: The member as loaded: codes, and its anchor's registry
        index.
    :param anchor: Its anchor, for the registry and the persistence record.
    """
    state = member_state(member)
    identity = resolve_candidate(_member(anchor, "candidates"), state["candidate"])
    if _held_member(
        {
            "sample_item_id": state["sample_item_id"],
            "tier": tier_name(state["tier"]),
            "fit_score": state["fit_score"],
            "role": role_name(state["role"]),
            "assigned_formula": identity.get("formula"),
            "ionization_mechanism_id": identity.get("ionization_mechanism_id"),
        },
        persistence_record_of(anchor),
    ):
        state["tier"] = tier_code(TIER_ASSIGNED)
    return state


def held_member_tiers(
    members: list[dict], record: dict, holds: bool
) -> tuple[dict[str, str], dict[str, Any]]:
    """The tier each member is stored at under the persistence rule.

    Where the rule holds the reading the search elected, a member that reads
    it in its sample - monoisotopic, that formula through that mechanism -
    and was measured at ``assigned`` is stored at ``candidate``, so no
    sample's row of the reading stands above the batch's. Every other member,
    and every member once the rule lets go (a second observation, a pin,
    another reading), is stored at its measured tier.

    :param members: The members as measured (:func:`measured_members`).
    :param record: The anchor's persistence record.
    :param holds: Whether the rule holds the reading
        (:func:`hold_persistence_only`).
    :return: Sample id -> the tier to store, for the members whose stored
        tier moves; and the members now held, sample id -> fit, for the
        record's :data:`HELD_MEMBERS_KEY`.
    """
    moves: dict[str, str] = {}
    held: dict[str, Any] = {}
    for member in members:
        sample = member.get("sample_item_id")
        tier = member.get("tier")
        if (
            holds
            and tier == TIER_ASSIGNED
            and member.get("role") == ROLE_M0
            and _reads(
                record,
                member.get("assigned_formula"),
                member.get("ionization_mechanism_id"),
            )
        ):
            held[sample] = member.get("fit_score")
            tier = TIER_CANDIDATE
        if tier != member.get("stored_tier"):
            moves[sample] = tier
    return moves, held


def persistence_summary(anchor: Any) -> Optional[dict]:
    """What a reader is served of an anchor's persistence record: all but the
    members the rule holds, which the recompute alone reads."""
    record = persistence_record_of(anchor)
    if record is None:
        return None
    return {key: value for key, value in record.items() if key != HELD_MEMBERS_KEY}


# --- a flat series: a display-only origin flag (step 4.2e) ------------------

#: The anchor's provenance key for what *Read co-variation* found of its trace
#: against its partition's normaliser (``batch_coherence.flat_series_record``):
#: the verdict (``flat``, ``varying``, ``untestable`` with its ``reason``),
#: the trace's ``cv`` over the normaliser, ``n_present`` of the partition's
#: ``n_spectra`` and their ``share``, the normaliser (``normaliser``,
#: ``normaliser_cv``, ``normalised``), the partition's ``varying_share``, the
#: reading it was read on (``formula``, ``ion_formula``,
#: ``ionization_mechanism_id``), on a flat reading the ion of the batch's own
#: source list that its ion is (``source_ion``), the bar it was read at
#: (``flat_cv``, ``min_share``) and the run.
#:
#: Display-only, as the co-variation reading is (decision 35, and the plan
#: owner's call on 4.2e): a flat trace says where an ion comes from, not
#: whether its formula is right, so no tier, role, member or run reads it.
FLAT_SERIES_KEY = "flat_series"


def flat_series_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The flat-series record an anchor carries under
    ``provenance.flat_series``, or None. A record names its verdict; anything
    else under the key is not one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(FLAT_SERIES_KEY)
    if isinstance(record, dict) and record.get("verdict"):
        return record if stale or not is_stale(record) else None
    return None


def standing_flat_series_record(anchor: Any) -> Optional[dict]:
    """The anchor's flat-series record, for a reader: while the anchor reads
    the reading the record was read on."""
    record = flat_series_record_of(anchor)
    if record is None or not _reads(
        record,
        _member(anchor, "consensus_formula"),
        _member(anchor, "ionization_mechanism_id"),
    ):
        return None
    return record


def row_flat_series(row: dict, anchor: Any) -> Optional[dict]:
    """The flat-series record of the anchor a sample's row sits in, for the
    inspector: on a monoisotopic row that reads the reading the record was
    read on; None otherwise, or where the anchor carries none.

    :param row: The sample's row, with ``role``, ``assigned_formula`` and
        ``ionization_mechanism_id``.
    :param anchor: The anchor its peak sits in, or None.
    """
    if anchor is None or row.get("role") != ROLE_M0:
        return None
    record = standing_flat_series_record(anchor)
    if record is None or not _reads(
        record, row.get("assigned_formula"), row.get("ionization_mechanism_id")
    ):
        return None
    return record
