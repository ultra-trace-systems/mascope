"""Batch-peak fold-in and consensus -- the batch level of peak-centric assignment.

This module and the four it is split into hold the PURE logic (no DB, no I/O)
behind the batch overview. The consensus is here; the rest is below it, lowest
first, and every public name of it is re-exported from here:
``batch_peak_terms`` (the tolerances, the gates, the codes, the anchors, the
candidates and :class:`Consensus`), ``batch_marks`` (the marks on the members a
stage rewrites), ``batch_stage_records`` (the records the stages keep on a batch
peak) and ``batch_persistence`` (the persistence hold and the flat-series flag).
None of the four imports this module.

- **Fold-in** (:func:`fold_in_sample`): fold one sample's peaks into a frozen,
  append-only set of cross-sample m/z **anchors**. An arriving peak either joins
  the nearest existing anchor within its (frozen, resolution-adaptive) tolerance,
  or mints a new anchor. Existing anchors are never redrawn, so a ``batch_peak_id``
  is a stable cross-sample identity under incremental sample arrival -- the property
  the batch-overview chart needs to draw one durable trace per species.

- **Candidates** (:func:`candidate_index`, :func:`resolve_candidate`): the
  anchor's append-only registry of the assignment identities its members have
  carried - neutral formula, ion formula, ionization mechanism - which a member
  row names by index instead of repeating. What makes the batch ledger stand
  without the per-sample ledger it was folded from.

- **Consensus** (:func:`compute_consensus`): roll the members' *per-sample*
  ``PeakAssignment`` results up into the batch peak's formula/tier. The vote is
  **evidence-weighted** (a high-fit, high-signal member outweighs low-SNR flips),
  confidence is measured over the **assigned** members while prevalence (``n_present``)
  is kept separate, and genuine disagreement/ties are surfaced (``is_ambiguous`` +
  ``alternatives``) rather than hidden. Formula assignment is never done here on a
  synthetic spectrum -- only the members' real per-sample fits are aggregated.
  The same pass rolls up the two ledger aggregates that are properties of the
  members rather than of the formula: the brightest member
  (:func:`max_intensity`) and the isotopologue family link
  (:func:`resolve_isotopologue_of`), which an anchor has no way to carry itself.
  An anchor most of whose members a pre-pass claimed is read by the role they
  carry instead - the source's ion, the detector's ringing - with that ion, as
  the per-sample ledger reads such a peak. A homologous series the batch's
  series detection found for the anchor's formula travels with the consensus
  for as long as the consensus names that formula (:func:`series_record_of`),
  and so do an isotopologue stamping's records: the diagnostic isotopologues
  predicted for the anchor's reading, and on a stamped line the parent it is an
  isotopologue of (:func:`diagnostic_isotopologues_record_of`,
  :func:`stamped_isotopologue_of_record`). So do the records of a row the
  merged-isotopologue reading stripped to a parent's line and of the parent
  that took it (:func:`merged_isotopologue_of_record`,
  :func:`merged_isotopologues_record`), of a known species the batch
  decided once over its files (:func:`known_species_record_of`), and of a
  rung of a reagent ion's water ladder the batch's series passed
  (:func:`water_ladder_record_of`). An anchor the batch search took because
  its peak is persistent rather than bright carries that admission whatever
  it reads (:func:`persistence_record_of`), and the reading the search
  elected on it alone is held at candidate until a second observation
  corroborates it (:func:`hold_persistence_only`).

- **Continuity's gates**: the provisional constants of the ratio-stability
  pass (``continuity.py``), beside the consensus constants, and the test a
  reader marks a grade stale by (:func:`continuity_stale`).

The DB controller (fold-in on arrival, backfill, consensus persistence) calls into
these functions. Design: ``docs/dev/peak_assignment_batch_primary.md`` (section 12: the
anchors and the fold).
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any, Iterable, Optional

from mascope_backend.api.new.peak_assignments.batch_blend import (
    BLEND_KEY,
    BLEND_TIERS,
    blend_of,
)
from mascope_backend.api.new.peak_assignments.batch_marks import (
    MARK_ISOTOPE_LINES,
    MARK_KNOWN_SPECIES,
    MARK_SEARCH,
    MARK_SERIES,
    MARK_WATER_LADDERS,
    STAGE_VERSION,
    batch_mark,
    batch_mark_of,
    mark_member,
    member_state,
    resolution_from_tol_ppm,
    restore_marked,
)
from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    AMBIGUOUS_SUPPORT,
    CANDIDATE_KEYS,
    CONSENSUS_TIE_TOL,
    CONTINUITY_GRADES,
    CONTINUITY_ON_FOLD,
    DEFAULT_DRIFT_MARGIN_PPM,
    DRIFT_LOG_RED,
    GRADE_DRIFT,
    GRADE_INCONCLUSIVE,
    GRADE_INSUFFICIENT,
    GRADE_RED,
    GRADE_STABLE,
    INSTRUMENT_TYPE_BY_INTENSITY_VARIABLE,
    MAX_PAIRS_PER_ANCHOR,
    MAX_PAIRS_PER_BATCH,
    MIN_DISTINCT_TIMES,
    MIN_DRIFT_SAMPLES,
    MIN_PAIRED_SAMPLES,
    PAIR_ADDUCT,
    PAIR_ISOTOPOLOGUE,
    RHO_DRIFT,
    ROLE_ARTIFACT,
    ROLE_CODES,
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_NAMES,
    ROLE_REAGENT,
    ROLE_UNASSIGNED,
    SOURCE_ROLES,
    SPREAD_RED,
    SPREAD_STABLE,
    TIER_CODES,
    TIER_NAMES,
    TIME_ORDER_GAP_FACTOR,
    WEIGHT_FLOOR,
    Anchor,
    AnchorSet,
    Consensus,
    FoldedPeak,
    _member,
    candidate_index,
    fold_in_sample,
    instrument_type_of,
    is_isotope_line,
    is_monoisotopic,
    mz_delta_ppm,
    mz_from_delta,
    resolution_adaptive_tol_ppm,
    resolve_candidate,
    role_code,
    role_name,
    tier_code,
    tier_name,
)
from mascope_backend.api.new.peak_assignments.batch_persistence import (
    FLAT_SERIES_KEY,
    HELD_MEMBERS_KEY,
    PERSISTENCE_KEY,
    REASON_CORROBORATED,
    REASON_PERSISTENCE_ONLY,
    REASON_SECOND_LINE,
    REASON_SERIES_ANCHOR,
    TIER_REASONS_KEY,
    PersistenceFacts,
    flat_series_record_of,
    held_member_tiers,
    hold_persistence_only,
    measured_members,
    measured_state,
    persistence_asks,
    persistence_record_of,
    persistence_summary,
    row_flat_series,
    row_persistence,
    standing_flat_series_record,
    tier_reasons_of,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    BATCH_CHECK_FACTS,
    BATCH_CHECKS_KEY,
    BATCH_LEVEL_KEY,
    CALIBRATED_WINDOW_KEY,
    CHECK_PARTNER_KEYS,
    CO_VARIATION_KEY,
    CONTINUITY_PARTIAL,
    DIAGNOSTIC_ISOTOPOLOGUES_KEY,
    KNOWN_SPECIES_KEY,
    MERGED_ISOTOPOLOGUE_OF_KEY,
    MERGED_ISOTOPOLOGUES_KEY,
    ROUTE_FACT_KEY,
    SERIES_KEY,
    STALE_KEY,
    STAMP_PICKER,
    STAMP_PREDICTED,
    STAMPED_ISOTOPOLOGUE_OF_KEY,
    WATER_LADDER_KEY,
    _reads,
    batch_checks_record_of,
    batch_checks_record_reads,
    co_variation_record_of,
    continuity_reading,
    continuity_stale,
    diagnostic_isotopologues_record_of,
    is_stale,
    kept_record,
    known_species_reads,
    known_species_record_of,
    known_species_summary,
    line_owner_of,
    member_stamp,
    merged_isotopologue_of_reads,
    merged_isotopologue_of_record,
    merged_isotopologue_of_summary,
    merged_isotopologues_record,
    on_the_reading,
    owner_link,
    reading_of,
    route_fact_record_of,
    row_batch_checks,
    row_co_variation,
    row_diagnostic_isotopologues,
    row_stamped_isotopologue_of,
    series_record_of,
    stamped_isotopologue_of_record,
    stamped_isotopologue_of_summary,
    stamped_lines,
    standing_batch_checks_record,
    standing_co_variation_record,
    standing_diagnostic_isotopologues_record,
    standing_known_species_record,
    standing_merged_isotopologue_of_record,
    standing_merged_isotopologues_record,
    standing_route_fact_record,
    standing_series_record,
    standing_water_ladder_record,
    stands_on_ion,
    stands_under_lines,
    water_ladder_reads,
    water_ladder_record_of,
    water_ladder_summary,
    went_stale,
    without_merged_lines,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_ASSIGNED,
    TIER_BELOW_ASSIGNABILITY,
    TIER_CANDIDATE,
    TIER_UNASSIGNED,
)
from mascope_file.name import get_instrument_type


def _vote_weight(fit_score: Optional[float], intensity: Optional[float]) -> float:
    """Evidence weight of one assigned member: its fit (competitor-blind quality),
    scaled by log signal so a bright, well-fit member outweighs weak flips."""
    w = max(fit_score if fit_score is not None else 0.0, WEIGHT_FLOOR)
    if intensity and intensity > 0:
        w *= 1.0 + math.log1p(intensity)
    return w


def max_intensity(members: Iterable[Any]) -> Optional[float]:
    """The brightest member's intensity, or ``None`` when none carries one.

    Taken over EVERY member rather than the assigned ones: how bright a species
    gets is a property of the trace, not of what was assigned to it, and an
    unassigned batch peak has an intensity worth sorting the ledger by. A member
    with no intensity is skipped rather than read as zero, so a batch peak that
    never carried one stays ``None`` and the ledger can say so.
    """
    values = [
        _member(m, "intensity") for m in members if _member(m, "intensity") is not None
    ]
    return max(values) if values else None


def _claimed(members: list) -> list:
    """The members a pre-pass claimed: a source role, and no formula."""
    return [
        m
        for m in members
        if _member(m, "role") in SOURCE_ROLES and not _member(m, "assigned_formula")
    ]


def _reading_population(members: list) -> list:
    """The members an anchor's reading is decided over: those a pre-pass
    claimed where they outnumber the members that carry a formula, else the
    members that carry a formula.

    A member is either assigned a formula, claimed for the source or the
    instrument, or neither, and the two readings compete for the anchor on how
    many members each holds. The claim is the pre-pass's and a formula the
    stages', so they never meet in one sample's row; they meet across samples -
    a dim file where the claim missed and the stages read the reagent's ion as
    a neutral through the reagent's own adduct, or a batch folded from runs of
    two engine versions - and the side most of the batch took is the anchor's.
    A tie stays with the formula, which is how the anchor read before a claim
    could be counted.
    """
    assigned = [m for m in members if _member(m, "assigned_formula")]
    claimed = _claimed(members)
    return claimed if len(claimed) > len(assigned) else assigned


def resolve_isotopologue_of(
    members: Iterable[Any], batch_peak_id: Optional[str] = None
) -> Optional[str]:
    """The batch peak this one is an isotopologue of, or ``None``.

    Batch peaks are bare m/z anchors and carry no family link of their own, so
    the link is derived from the members' per-sample assignments: a member that
    is a line of another row's isotope pattern names the row that owns it, and
    the anchor that owning row folded into in the same sample is the owner
    anchor. The caller resolves that hop and hands each member an
    ``owner_batch_peak_id``. Two kinds of row are lines, as in the sample
    ledger: an analyte's isotopologue (``iso_child``), and a source ion's
    isotope line, which keeps the ``reagent`` role and names its ion's row.

    The members span samples and need not agree - one sample's isotopologue is
    another's M0 - so this is a vote. It is counted over the population
    :func:`compute_consensus` reads the anchor from (:func:`_reading_population`):
    the **assigned** members, or the members a pre-pass claimed where they
    outnumber them. An isotopologue naming no owner anchor is left out: it says
    the peak is a line, not whose. Prevalence is again kept out of it: an
    isotopologue detected in six of ten samples and assigned in none of the
    other four is still an isotopologue. A strict
    majority is required, which is also what makes the winner unique - two owners
    cannot each hold more than half of one set of votes - so no tie-break is
    needed.

    One hop only. An isotopologue whose owner anchor is itself an isotopologue is left
    as it was observed; flattening the chain needs the whole ledger and belongs
    to the reader that has it.

    :param members: The batch peak's occurrences, each optionally carrying
        ``role``, ``owner_batch_peak_id`` and ``assigned_formula``.
    :param batch_peak_id: This batch peak's own id, so a member that somehow
        names it cannot make it its own parent.
    :return: The owner's ``batch_peak_id``, or None.
    """
    population = _reading_population(list(members))
    votes: dict[str, int] = defaultdict(int)
    abstaining = 0
    for m in population:
        if _member(m, "role") not in (ROLE_ISO_CHILD, ROLE_REAGENT):
            continue
        owner = _member(m, "owner_batch_peak_id")
        abstaining += not owner and _member(m, "role") == ROLE_ISO_CHILD
        if not owner or owner == batch_peak_id:
            continue
        votes[owner] += 1
    if not votes:
        return None
    owner, n_votes = max(votes.items(), key=lambda kv: kv[1])
    return owner if 2 * n_votes > len(population) - abstaining else None


def manual_pin_of(anchor: Any) -> Optional[dict]:
    """The manual curation an anchor carries under ``provenance.manual``, or None.

    A pin names a formula; anything else under that key is not one.
    """
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    pin = provenance.get("manual")
    if isinstance(pin, dict) and pin.get("formula"):
        return pin
    return None


def _pinned_without_support(
    manual: dict, n_present: int, brightest: Optional[float]
) -> Consensus:
    """A pinned anchor none of whose members carry the pin: the claim stands, as
    a candidate with no measured support, and says so."""
    return Consensus(
        consensus_formula=manual["formula"],
        consensus_ion_formula=manual.get("ion_formula"),
        ionization_mechanism_id=manual.get("ionization_mechanism_id"),
        consensus_tier=TIER_CANDIDATE,
        best_fit_score=None,
        support_fraction=0.0,
        n_present=n_present,
        is_ambiguous=True,
        max_intensity=brightest,
        isotopologue_of=None,
        alternatives=[],
        provenance={
            "n_assigned": 0,
            "n_winner": 0,
            "winner_evidence_share": 0.0,
            "agreement": 0.0,
            "p_correct": None,
            "manual": manual,
            "vote_winner": None,
        },
    )


def _source_consensus(
    members: list,
    batch_peak_id: Optional[str],
    n_present: int,
    brightest: Optional[float],
) -> Consensus:
    """The consensus of an anchor most of whose members a pre-pass claimed.

    The anchor takes the role - the one most of the claimed members carry, the
    reagent on a tie - with the ion formula and the mechanism most of that
    role's members name, so the batch ledger reads the source's ion as the
    per-sample ledger does rather than as a peak nothing explained, or as the
    neutral a few samples' stages read it as. As the formula is voted over the
    members that carry one, the role is taken over the members that carry a
    role, and prevalence stays ``n_present``: a reagent ion claimed in four
    samples and below the claim in the other six is still the reagent's. The
    tier stays ``unassigned``.

    :param members: The anchor's members, at least one of them claimed.
    """
    claimed = _claimed(members)
    counts = Counter(_member(m, "role") for m in claimed)
    role = max(SOURCE_ROLES, key=lambda candidate: counts[candidate])
    holding = [m for m in claimed if _member(m, "role") == role]
    return Consensus(
        consensus_ion_formula=_mode(_member(m, "ion_formula") for m in holding),
        ionization_mechanism_id=_mode(
            _member(m, "ionization_mechanism_id") for m in holding
        ),
        consensus_role=role,
        n_present=n_present,
        max_intensity=brightest,
        isotopologue_of=resolve_isotopologue_of(members, batch_peak_id),
        provenance={"n_role": len(holding)},
    )


def compute_consensus(
    members: Iterable[Any],
    batch_peak_id: Optional[str] = None,
    manual: Optional[dict] = None,
    series: Optional[dict] = None,
    co_variation: Optional[dict] = None,
    diagnostic_isotopologues: Optional[dict] = None,
    stamped_isotopologue_of: Optional[dict] = None,
    merged_isotopologue_of: Optional[dict] = None,
    merged_isotopologues: Optional[dict] = None,
    batch_checks: Optional[dict] = None,
    known_species: Optional[dict] = None,
    persistence: Optional[dict] = None,
    flat_series: Optional[dict] = None,
    water_ladder: Optional[dict] = None,
    batch_level: Optional[dict] = None,
    calibrated_window: Optional[dict] = None,
    route_fact: Optional[dict] = None,
) -> Consensus:
    """:func:`vote_consensus`, with the anchor's series, co-variation,
    stamping, strip, batch checks, known-species, water-ladder, persistence,
    flat-series and batch level records carried along.

    Each record stands while the consensus names what it was made for, and is
    kept marked stale otherwise (:func:`kept_record`; MAS-983): a reader serves
    a standing record only, while the stage that wrote it reads it again when
    it re-runs, and a reading that comes back to it finds it standing again.
    The series record says a homologous series proposed a formula for this
    anchor, so it stands while the consensus names the formula: a series never
    vouches for a formula it did not propose. The co-variation record is about
    the anchor's reading - its formula through its mechanism, read against the
    neutral's other channels - and stands while the consensus names both. The
    diagnostic isotopologues record and the parent's list of stripped lines
    stand while it reads their ion (:func:`stands_on_ion`), renamed to the
    reading it holds (:func:`on_the_reading`). A stamp record is about the
    line's height against its parent, not what the line's members read, so it
    is kept whatever the line's consensus names; the parent's recompute marks
    it stale when the parent's reading moves to another ion. A row the
    merged-isotopologue reading stripped stands while its members still name
    that parent (:func:`merged_isotopologue_of_reads`); a row whose record
    goes stale comes off the parent's list, which the row's recompute does
    (:func:`without_merged_lines`), as the parent need not be in it. The batch
    checks record states facts of the anchor's reading - its ion, formula and
    mechanism - and stands while the consensus names all three
    (:func:`batch_checks_record_reads`). A known-species record stands while
    the anchor reads what the decision left it reading
    (:func:`known_species_reads`), and a water-ladder record while it reads
    what the pass left it reading (:func:`water_ladder_reads`). A persistence
    record is about the anchor's peak - how many of its partition's spectra
    hold it, which is why the batch search took it - so it is kept whatever
    the anchor reads; the rule it feeds is applied once the facts it reads off
    other batch peaks are in hand (:func:`hold_persistence_only`), and asks
    only the reading the search elected. A flat-series or route-fact record
    stands as a co-variation record does, and a batch level record and a
    calibrated window record as a batch checks record does.

    :param members: The batch peak's occurrences.
    :param batch_peak_id: This batch peak's own id.
    :param manual: A manual curation pinned on the anchor.
    :param series: The series record the anchor carries, or None; and so for
        each record after it, ``co_variation`` to ``route_fact``: each read
        with its stale mark by its own reader (:func:`series_record_of`, the
        other ``*_record_of`` readers here and those of ``batch_level``
        and ``calibrated_window``).
    """
    consensus = vote_consensus(members, batch_peak_id=batch_peak_id, manual=manual)
    formula = consensus.consensus_formula
    mechanism = consensus.ionization_mechanism_id
    # Each record is kept, marked stale where the reading no longer names
    # what it was made for (:func:`kept_record`); the recompute never drops one.

    def reads_reading(record: dict) -> bool:
        return batch_checks_record_reads(
            record, consensus.consensus_ion_formula, formula, mechanism
        )

    readings = (
        (
            SERIES_KEY,
            series,
            lambda r: bool(formula) and r.get("formula") == formula,
        ),
        (CO_VARIATION_KEY, co_variation, lambda r: _reads(r, formula, mechanism)),
        (
            DIAGNOSTIC_ISOTOPOLOGUES_KEY,
            on_the_reading(diagnostic_isotopologues, consensus),
            lambda r: stands_on_ion(r, consensus),
        ),
        (
            MERGED_ISOTOPOLOGUE_OF_KEY,
            merged_isotopologue_of,
            lambda r: merged_isotopologue_of_reads(r, consensus.isotopologue_of),
        ),
        (
            MERGED_ISOTOPOLOGUES_KEY,
            on_the_reading(merged_isotopologues, consensus),
            lambda r: stands_on_ion(r, consensus),
        ),
        (BATCH_CHECKS_KEY, batch_checks, reads_reading),
        (
            KNOWN_SPECIES_KEY,
            known_species,
            lambda r: known_species_reads(r, consensus),
        ),
        (
            WATER_LADDER_KEY,
            water_ladder,
            lambda r: water_ladder_reads(r, consensus),
        ),
        (FLAT_SERIES_KEY, flat_series, lambda r: _reads(r, formula, mechanism)),
        (BATCH_LEVEL_KEY, batch_level, reads_reading),
        (CALIBRATED_WINDOW_KEY, calibrated_window, reads_reading),
        (ROUTE_FACT_KEY, route_fact, lambda r: _reads(r, formula, mechanism)),
    )
    for key, record, reads in readings:
        if isinstance(record, dict):
            consensus.provenance[key] = kept_record(record, reads(record))
    if isinstance(stamped_isotopologue_of, dict) and stamped_isotopologue_of.get(
        "batch_peak_id"
    ):
        consensus.provenance[STAMPED_ISOTOPOLOGUE_OF_KEY] = stamped_isotopologue_of
    if isinstance(persistence, dict):
        consensus.provenance[PERSISTENCE_KEY] = persistence
    return consensus


def vote_consensus(
    members: Iterable[Any],
    batch_peak_id: Optional[str] = None,
    manual: Optional[dict] = None,
) -> Consensus:
    """Evidence-weighted consensus of a batch peak's per-sample members.

    ``members`` is the batch peak's occurrences, each carrying the member's
    per-sample assignment: ``assigned_formula``, ``ion_formula``,
    ``ionization_mechanism_id``, ``tier``, ``fit_score``, ``intensity``,
    ``p_correct``, ``role``, ``owner_batch_peak_id`` (any may be absent/None).
    Members with no ``assigned_formula`` (unassigned peaks) count toward
    prevalence and intensity only. Members a pre-pass claimed (a reagent's ion,
    an artifact) compete with the assigned ones for the anchor: where they
    outnumber them, the anchor is read by their role, with their ion
    (:func:`_source_consensus`), unless a pin names a formula.

    Confidence (formula, tier, support) is decided over the **assigned** members;
    prevalence (``n_present``) is reported separately. Ties and blend-like
    disagreement set ``is_ambiguous`` and populate ``alternatives`` rather than
    inventing a single certain answer. Where the two leading formulas'
    members separate cleanly along intensity or acquisition time, the
    provenance records a probable blend under ``blend``
    (:func:`~mascope_backend.api.new.peak_assignments.batch_blend.blend_of`);
    members carry ``acquired``, ``t0`` and ``sample_item_id`` for its time
    test, and one without ``acquired`` is left out of it.

    :param members: The batch peak's occurrences.
    :param batch_peak_id: This batch peak's own id, used only to keep the
        isotopologue link from pointing at itself.
    :param manual: A manual curation pinned on the anchor (``manual_pin_of``).
        The consensus then claims the pinned formula, ion and mechanism
        whatever the vote says: its tier is rolled up over the members that
        carry the pin (``candidate`` when none do), its support is their
        share of the assigned members, the vote's own winner is kept under
        ``provenance.vote_winner`` and a disagreement reads as ambiguous. The
        pin itself travels in the provenance, so a recompute never drops it.
    """
    members = list(members)
    n_present = len(members)
    brightest = max_intensity(members)
    assigned = [m for m in members if _member(m, "assigned_formula")]

    pin = manual if isinstance(manual, dict) and manual.get("formula") else None
    if pin is None and len(_claimed(members)) > len(assigned):
        return _source_consensus(members, batch_peak_id, n_present, brightest)
    if not assigned:
        if pin is not None:
            return _pinned_without_support(pin, n_present, brightest)
        return Consensus(n_present=n_present, max_intensity=brightest)

    # Evidence-weighted vote per neutral formula.
    weight_by_formula: dict[str, float] = defaultdict(float)
    members_by_formula: dict[str, list] = defaultdict(list)
    for m in assigned:
        f = _member(m, "assigned_formula")
        weight_by_formula[f] += _vote_weight(
            _member(m, "fit_score"), _member(m, "intensity")
        )
        members_by_formula[f].append(m)

    total_weight = sum(weight_by_formula.values()) or 1.0
    ranked = sorted(weight_by_formula.items(), key=lambda kv: kv[1], reverse=True)
    vote_winner = ranked[0][0]
    winner = pin["formula"] if pin is not None else vote_winner
    winner_weight = weight_by_formula.get(winner, 0.0)
    winner_members = members_by_formula.get(winner, [])

    winner_share = winner_weight / total_weight
    # Agreement = fraction of ASSIGNED members that back the winner (count-based).
    support_fraction = len(winner_members) / len(assigned)

    # Winning ion formula / mechanism = the mode among the winner's members
    # (they share the neutral formula; the adduct is essentially fixed by m/z).
    if pin is not None:
        # The pin names the identity; the members that carry it decide how well
        # it is measured, and none carrying it is a candidate claim, not an
        # assigned one.
        ion_formula = pin.get("ion_formula")
        mechanism = pin.get("ionization_mechanism_id")
        consensus_tier = (
            _rollup_tier(winner_members) if winner_members else TIER_CANDIDATE
        )
    else:
        ion_formula = _mode(_member(m, "ion_formula") for m in winner_members)
        mechanism = _mode(_member(m, "ionization_mechanism_id") for m in winner_members)
        consensus_tier = _rollup_tier(winner_members)
    best_fit = max(
        (
            _member(m, "fit_score")
            for m in winner_members
            if _member(m, "fit_score") is not None
        ),
        default=None,
    )

    # Tie / blend honesty.
    others = [(f, w) for f, w in ranked if f != winner]
    runner_share = (others[0][1] / total_weight) if others else 0.0
    is_ambiguous = (
        ((winner_share - runner_share) <= CONSENSUS_TIE_TOL and bool(others))
        or support_fraction < AMBIGUOUS_SUPPORT
        or (pin is not None and vote_winner != winner)
    )

    alternatives = [
        {
            "formula": f,
            "evidence_share": round(w / total_weight, 4),
            "n": len(members_by_formula[f]),
        }
        for f, w in others[:3]
    ]

    p_values = [
        _member(m, "p_correct")
        for m in winner_members
        if _member(m, "p_correct") is not None
    ]
    provenance = {
        "n_assigned": len(assigned),
        "n_winner": len(winner_members),
        "winner_evidence_share": round(winner_share, 4),
        "agreement": round(support_fraction, 4),
        # Conservative for now: the best calibrated per-sample probability. A capped
        # multi-sample corroboration lift is a later increment (see design doc).
        "p_correct": (max(p_values) if p_values else None),
    }

    if pin is not None:
        provenance["manual"] = pin
        provenance["vote_winner"] = vote_winner
    # How the two leading formulas disagree, where they split cleanly along
    # the members' intensity or acquisition time: a probable blend of two
    # chemistries on one trace (batch_blend.py). A reason only; nothing above
    # reads it.
    if others:
        blend = blend_of(
            winner,
            winner_members,
            others[0][0],
            members_by_formula[others[0][0]],
            n_committed=sum(1 for m in assigned if _member(m, "tier") in BLEND_TIERS),
        )
        if blend is not None:
            provenance[BLEND_KEY] = blend
    return Consensus(
        consensus_formula=winner,
        consensus_ion_formula=ion_formula,
        ionization_mechanism_id=mechanism,
        consensus_tier=consensus_tier,
        best_fit_score=best_fit,
        support_fraction=round(support_fraction, 4),
        n_present=n_present,
        is_ambiguous=bool(is_ambiguous),
        max_intensity=brightest,
        isotopologue_of=resolve_isotopologue_of(members, batch_peak_id),
        alternatives=alternatives,
        provenance=provenance,
    )


def _mode(values: Iterable[Any]) -> Optional[Any]:
    counts = Counter(v for v in values if v is not None)
    return counts.most_common(1)[0][0] if counts else None


def _rollup_tier(winner_members: list) -> str:
    """Batch tier from the winner members' per-sample tiers, evidence-weighted:
    ``assigned`` only when a weighted majority reach it, else ``candidate`` when a
    weighted majority are candidate-or-better, else ``below_assignability``.
    """
    weighted: dict[str, float] = defaultdict(float)
    total = 0.0
    for m in winner_members:
        w = _vote_weight(_member(m, "fit_score"), _member(m, "intensity"))
        weighted[_member(m, "tier") or TIER_UNASSIGNED] += w
        total += w
    if total <= 0:
        return TIER_BELOW_ASSIGNABILITY
    id_frac = weighted.get(TIER_ASSIGNED, 0.0) / total
    cand_or_better = id_frac + weighted.get(TIER_CANDIDATE, 0.0) / total
    if id_frac >= 0.5:
        return TIER_ASSIGNED
    if cand_or_better >= 0.5:
        return TIER_CANDIDATE
    return TIER_BELOW_ASSIGNABILITY


def _intensity_variable(filename: str) -> str:
    """The batch peak's intensity unit, from the instrument type (areas for TOF,
    heights for Orbitrap). Defaults to heights if the filename cannot be classified
    -- an unclassifiable file must never abort the fold-in."""
    try:
        instrument_type = get_instrument_type(filename)
    except Exception:  # noqa: BLE001 - classification is best-effort
        instrument_type = None
    return "sum_peak_areas" if instrument_type == "tof" else "sum_peak_heights"


__all__ = [
    "AMBIGUOUS_SUPPORT",
    "Anchor",
    "AnchorSet",
    "BATCH_CHECKS_KEY",
    "BATCH_CHECK_FACTS",
    "BATCH_LEVEL_KEY",
    "CALIBRATED_WINDOW_KEY",
    "CANDIDATE_KEYS",
    "CHECK_PARTNER_KEYS",
    "CONSENSUS_TIE_TOL",
    "CONTINUITY_GRADES",
    "CONTINUITY_ON_FOLD",
    "CONTINUITY_PARTIAL",
    "CO_VARIATION_KEY",
    "Consensus",
    "DEFAULT_DRIFT_MARGIN_PPM",
    "DIAGNOSTIC_ISOTOPOLOGUES_KEY",
    "DRIFT_LOG_RED",
    "FLAT_SERIES_KEY",
    "FoldedPeak",
    "GRADE_DRIFT",
    "GRADE_INCONCLUSIVE",
    "GRADE_INSUFFICIENT",
    "GRADE_RED",
    "GRADE_STABLE",
    "HELD_MEMBERS_KEY",
    "INSTRUMENT_TYPE_BY_INTENSITY_VARIABLE",
    "KNOWN_SPECIES_KEY",
    "MARK_ISOTOPE_LINES",
    "MARK_KNOWN_SPECIES",
    "MARK_SEARCH",
    "MARK_SERIES",
    "MARK_WATER_LADDERS",
    "MAX_PAIRS_PER_ANCHOR",
    "MAX_PAIRS_PER_BATCH",
    "MERGED_ISOTOPOLOGUES_KEY",
    "MERGED_ISOTOPOLOGUE_OF_KEY",
    "MIN_DISTINCT_TIMES",
    "MIN_DRIFT_SAMPLES",
    "MIN_PAIRED_SAMPLES",
    "PAIR_ADDUCT",
    "PAIR_ISOTOPOLOGUE",
    "PERSISTENCE_KEY",
    "PersistenceFacts",
    "REASON_CORROBORATED",
    "REASON_PERSISTENCE_ONLY",
    "REASON_SECOND_LINE",
    "REASON_SERIES_ANCHOR",
    "RHO_DRIFT",
    "ROLE_ARTIFACT",
    "ROLE_CODES",
    "ROLE_ISO_CHILD",
    "ROLE_M0",
    "ROLE_NAMES",
    "ROLE_REAGENT",
    "ROLE_UNASSIGNED",
    "ROUTE_FACT_KEY",
    "SERIES_KEY",
    "SOURCE_ROLES",
    "SPREAD_RED",
    "SPREAD_STABLE",
    "STAGE_VERSION",
    "STALE_KEY",
    "STAMPED_ISOTOPOLOGUE_OF_KEY",
    "STAMP_PICKER",
    "STAMP_PREDICTED",
    "TIER_CODES",
    "TIER_NAMES",
    "TIER_REASONS_KEY",
    "TIME_ORDER_GAP_FACTOR",
    "WATER_LADDER_KEY",
    "WEIGHT_FLOOR",
    "batch_checks_record_of",
    "batch_checks_record_reads",
    "batch_mark",
    "batch_mark_of",
    "candidate_index",
    "co_variation_record_of",
    "compute_consensus",
    "continuity_reading",
    "continuity_stale",
    "diagnostic_isotopologues_record_of",
    "flat_series_record_of",
    "fold_in_sample",
    "held_member_tiers",
    "hold_persistence_only",
    "instrument_type_of",
    "is_isotope_line",
    "is_monoisotopic",
    "is_stale",
    "kept_record",
    "known_species_reads",
    "known_species_record_of",
    "known_species_summary",
    "line_owner_of",
    "manual_pin_of",
    "mark_member",
    "max_intensity",
    "measured_members",
    "measured_state",
    "member_stamp",
    "member_state",
    "merged_isotopologue_of_reads",
    "merged_isotopologue_of_record",
    "merged_isotopologue_of_summary",
    "merged_isotopologues_record",
    "mz_delta_ppm",
    "mz_from_delta",
    "on_the_reading",
    "owner_link",
    "persistence_asks",
    "persistence_record_of",
    "persistence_summary",
    "reading_of",
    "route_fact_record_of",
    "resolution_adaptive_tol_ppm",
    "resolution_from_tol_ppm",
    "resolve_candidate",
    "resolve_isotopologue_of",
    "restore_marked",
    "role_code",
    "role_name",
    "row_batch_checks",
    "row_co_variation",
    "row_diagnostic_isotopologues",
    "row_flat_series",
    "row_persistence",
    "row_stamped_isotopologue_of",
    "series_record_of",
    "stamped_isotopologue_of_record",
    "stamped_isotopologue_of_summary",
    "stamped_lines",
    "standing_batch_checks_record",
    "standing_co_variation_record",
    "standing_diagnostic_isotopologues_record",
    "standing_flat_series_record",
    "standing_known_species_record",
    "standing_merged_isotopologue_of_record",
    "standing_merged_isotopologues_record",
    "standing_route_fact_record",
    "standing_series_record",
    "standing_water_ladder_record",
    "stands_on_ion",
    "stands_under_lines",
    "tier_code",
    "tier_name",
    "tier_reasons_of",
    "vote_consensus",
    "water_ladder_reads",
    "water_ladder_record_of",
    "water_ladder_summary",
    "went_stale",
    "without_merged_lines",
]
