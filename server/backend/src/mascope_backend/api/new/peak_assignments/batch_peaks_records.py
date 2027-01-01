"""Batch-peak read services -- the feeds behind the batch overview.

The series read mirrors ``get_match_ion_series``: one record per batch peak
carrying its consensus (m/z, formula, tier) once, plus a ``peak_series`` of
parallel per-sample arrays. This keeps chart-data responses for large batches
small. The ledger read is its metadata-only counterpart, and the counterpart
read walks one occurrence backwards, from a sample peak to the same species in
another sample. See ``docs/dev/peak_assignment_batch_primary.md`` (sections 6 and 12).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Optional

from sqlalchemy import String, any_, bindparam, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY

from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.new.peak_assignments.batch_blend import blend_record_of
from mascope_backend.api.new.peak_assignments.batch_level import (
    level_columns,
    standing_batch_level_record,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    continuity_stale,
    instrument_type_of,
    known_species_summary,
    line_owner_of,
    manual_pin_of,
    merged_isotopologue_of_summary,
    mz_from_delta,
    persistence_summary,
    role_name,
    stamped_isotopologue_of_summary,
    standing_batch_checks_record,
    standing_co_variation_record,
    standing_diagnostic_isotopologues_record,
    standing_flat_series_record,
    standing_merged_isotopologues_record,
    standing_series_record,
    tier_name,
    tier_reasons_of,
    water_ladder_summary,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    consensus_counts,
    engine_tier_filters,
    resolve_run,
    snapshot_anchor_meta,
    snapshot_member_engines,
    snapshot_partition_samples,
    snapshot_rows,
    snapshot_series,
)
from mascope_backend.api.new.peak_assignments.batch_series import (
    read_batch_groups,
    snapshot_group_row,
)
from mascope_backend.api.new.peak_assignments.batch_shared_readings import (
    shared_reading_of,
)
from mascope_backend.api.new.peak_assignments.batch_stages import stage_standing
from mascope_backend.api.new.peak_assignments.batch_unexplained import (
    standing_record,
)
from mascope_backend.api.new.peak_assignments.batch_untargeted import (
    partition_sample_counts,
)
from mascope_backend.api.new.peak_assignments.identification_level import (
    LEVELS,
    members_level,
)
from mascope_backend.api.new.peak_assignments.listing import (
    consensus_listing,
    consensus_target_id,
    with_target,
)
from mascope_backend.api.new.peak_assignments.member_levels import (
    count_member_levels,
)
from mascope_backend.api.new.peak_assignments.target_listing import target_candidates
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    BatchPeakRun,
    async_session,
)


def partition_samples(counts: dict[tuple, int]) -> list[dict]:
    """Each partition's folded samples in the ledger's shape: one entry per
    ionization mode and intensity variable, in a stable order. A row's N is
    the entry of its own two fields."""
    return [
        {
            "ionization_mode_id": mode,
            "intensity_variable": unit,
            "n_samples": n,
        }
        for (mode, unit), n in sorted(
            counts.items(), key=lambda item: (item[0][0] or "", item[0][1] or "")
        )
    ]


def _empty_series() -> dict:
    return {
        "sample_item_ids": [],
        "sample_peak_ids": [],
        "intensities": [],
        "tiers": [],
        "roles": [],
    }


def _vote_columns(bp) -> dict:
    """What the vote recorded beside its winner (``batch_peaks.vote_consensus``):
    ``n_assigned`` and ``n_winner`` (``batch_runs.consensus_counts``), and
    ``alternatives``, the formulas it ranked after the consensus, at most
    three, by evidence (fit and intensity) and not by how many members read
    them, each ``{formula, evidence_share, n}``, as stored. The first is the
    vote's runner-up, which a consensus that is not settled lies against.
    Empty where the vote ranked none after it; None on an anchor that stores
    no list."""
    alternatives = getattr(bp, "alternatives", None)
    return {
        **consensus_counts(bp.provenance),
        "alternatives": alternatives if isinstance(alternatives, list) else None,
    }


def _batch_peak_meta(bp) -> dict:
    """The scalar consensus metadata of a batch peak (no per-sample series).

    ``max_intensity`` and ``isotopologue_of`` are member aggregates materialized on the
    row at fold time, so the ledger can offer an intensity column and fold isotopologues
    under their M0 without joining the occurrence table. ``intensity_variable`` names
    the unit ``max_intensity`` is in (heights or areas, per instrument type).
    ``n_assigned``, ``n_winner`` and ``alternatives``: the members reading a formula,
    those reading the consensus, and the vote's runners-up (:func:`_vote_columns`). ``reference_listing`` is
    what a list calls the consensus formula, read off the registry entries the members
    brought (:func:`~mascope_backend.api.new.peak_assignments.listing.consensus_listing`).
    ``engine_tier``, ``engine_claim`` and ``engine_level``: what an importing
    engine said of the consensus identity (``batch_import``); None elsewhere.
    ``seeded`` says the anchor was minted at a target ion's m/z rather than at
    the peak that minted it (``batch_peaks.fold_in_sample``).
    ``series`` is the homologous series the batch's series detection found
    for the consensus formula (``batch_series``), None where it found none.
    ``co_variation`` is how the anchor's trace follows the same neutral's
    other channels, as the batch's co-variation reading left it
    (``batch_coherence``), None where it read none for the consensus.
    ``continuity_grade`` and ``continuity`` are the ratio-stability grade of
    the anchor's pairs and its detail, as the batch's continuity pass left
    them (``continuity``), and ``continuity_stale`` says the ledger has moved
    past them since (``batch_peaks.continuity_stale``).
    ``diagnostic_isotopologues`` is what the batch's isotopologue stamping
    predicted for the consensus reading - every diagnostic isotopologue, the
    batch peak it was found at, the samples judged and holding, and whether it
    was stamped - and ``stamped_isotopologue_of`` is, on a stamped line, the
    parent batch peak it is the isotopologue of with the track's reading
    (``batch_isotopologues``); each None where the stamping left none.
    ``merged_isotopologue_of`` is, on a row the batch's merged-isotopologue
    reading stripped, the parent whose line it is, the share read and the
    reading it displaced, and ``merged_isotopologues`` on a parent the lines it
    took (``batch_merged_isotopologues``); each None where no strip stands.
    ``batch_checks`` is what the batch's isotope checks state of the consensus
    reading - its ``halogen_lock``, ``label_twin`` and ``neutral_pair``, each
    where it applies - with only the facts whose stamping or co-variation
    reading still stands (``batch_checks``,
    ``batch_peaks.standing_batch_checks_record``); None where none does.
    ``level`` and its lines are the batch's own (``batch_level.level_columns``).
    ``known_species`` is the batch's verdict on the species the anchor is, where the
    known-species decision read one: the species, whether the batch decided it present
    and on what evidence, what its claim wrote and which samples it kept, each with its
    reading (``batch_known_species``); None where no decision stands. ``blend`` says the
    anchor is a probable blend: its two leading formulas' members separate cleanly along
    intensity or acquisition time, with the two formulas, the axis and each axis'
    reading (``batch_blend``); None where they do not.
    ``persistence`` is the batch search's admission of the anchor on its
    peak's persistence, where its height did not admit it: the share of its
    partition's spectra the peak was in, the counts, the split it cleared and
    the reading the search elected (``batch_untargeted``); None where the
    search took the anchor on its height or never searched it.
    ``tier_reasons`` is what the batch's own rules say of the anchor's reading,
    in a run's vocabulary (``rule``, ``detail``, ``caps``): the persistence
    rule's cap, or the second observations that lift it
    (``batch_peaks.hold_persistence_only``); None where no rule asked it.
    ``flat_series`` is *Read co-variation*'s reading of the anchor's trace against its
    partition's normaliser: the verdict, the cv over the normaliser, the spectra and
    their share, the normaliser, and on a flat reading the ion of the batch's own source
    list its ion is (``batch_coherence.flat_series_record``); an origin flag,
    display-only; None where none was read for the reading the anchor names.
    ``water_ladder`` is the rung of a reagent ion's water ladder the anchor
    sits at, where the batch's series passed it in an acquisition segment: the
    rung, its reading per segment, what its claim wrote and the samples it kept
    (``batch_water_ladder``); None where no reading stands.
    """
    return {
        "batch_peak_id": bp.batch_peak_id,
        "sample_batch_id": bp.sample_batch_id,
        "ionization_mode_id": bp.ionization_mode_id,
        "mz": bp.mz,
        "consensus_formula": bp.consensus_formula,
        "consensus_ion_formula": bp.consensus_ion_formula,
        "ionization_mechanism_id": bp.ionization_mechanism_id,
        "consensus_tier": bp.consensus_tier,
        # The role that accounts for an anchor most of whose members were
        # claimed, whose ion is then consensus_ion_formula; None otherwise.
        "consensus_role": bp.consensus_role,
        "best_fit_score": bp.best_fit_score,
        "support_fraction": bp.support_fraction,
        "n_present": bp.n_present,
        **_vote_columns(bp),
        "is_ambiguous": bool(bp.is_ambiguous),
        "intensity_variable": bp.intensity_variable,
        # The partition the batch peak is in, beside its mode: the instrument
        # type its unit belongs to. A batch of both types has two.
        "instrument_type": instrument_type_of(bp.intensity_variable),
        "max_intensity": bp.max_intensity,
        "isotopologue_of": bp.isotopologue_of,
        # The one owner link of an isotope line, which the ledger folds the
        # row under and the ratio stability pairs it with (MAS-865).
        "line_owner_id": line_owner_of(bp),
        # Pinned by hand for the whole batch (batch_curation.py).
        "curated": manual_pin_of(bp) is not None,
        # Minted at a target ion's m/z rather than at its peak's
        # (batch_peaks.fold_in_sample).
        "seeded": bool(bp.seeded),
        "engine_tier": bp.engine_tier,
        "engine_claim": bp.engine_claim,
        "engine_level": bp.engine_level,
        "engine_evidence": bp.engine_evidence,
        "engine_lift": bp.engine_lift,
        "series": standing_series_record(bp),
        "co_variation": standing_co_variation_record(bp),
        "continuity_grade": bp.continuity_grade,
        "continuity": bp.continuity,
        "continuity_stale": continuity_stale(bp),
        "diagnostic_isotopologues": standing_diagnostic_isotopologues_record(bp),
        "stamped_isotopologue_of": stamped_isotopologue_of_summary(bp),
        "merged_isotopologue_of": merged_isotopologue_of_summary(bp),
        "merged_isotopologues": standing_merged_isotopologues_record(bp),
        "batch_checks": standing_batch_checks_record(bp),
        **level_columns(standing_batch_level_record(bp)),
        "known_species": known_species_summary(bp),
        "blend": blend_record_of(bp),
        "persistence": persistence_summary(bp),
        "tier_reasons": tier_reasons_of(bp),
        "flat_series": standing_flat_series_record(bp),
        "water_ladder": water_ladder_summary(bp),
        "reference_listing": consensus_listing(
            bp.candidates,
            bp.consensus_formula,
            bp.consensus_ion_formula,
            bp.ionization_mechanism_id,
        ),
    }


def _batch_peak_record(bp) -> dict:
    """A live anchor as the ledger serves it: its metadata
    (:func:`_batch_peak_meta`) and ``unexplained``, why a batch peak that
    reads nothing reads nothing (``batch_unexplained.standing_record``): the
    ``reason``, ``from`` the batch search's own result or its ``samples``,
    how many samples hold each reason, and where the batch search refused
    every candidate the count and the closest of them. None on a batch peak
    with a formula, a role or a line link, and on one folded before the
    record. ``shared_reading`` is, where another batch peak of the partition
    reads the same consensus ion, one formula through one mechanism, the one
    this batch peak shares it with, its principal, with the gap between their
    centres and its kind (``batch_shared_readings``); None on the principal
    and on a batch peak whose reading no other carries."""
    return {
        **_batch_peak_meta(bp),
        "unexplained": standing_record(bp),
        "shared_reading": shared_reading_of(bp),
    }


async def _with_member_levels(session, data: list[dict], rows) -> list[dict]:
    """Put on each anchor the identification levels stated of its members.

    The members' split beside the batch's own level (``level``, step 5.8c of
    the assignment quality plan): each member's level as ``member_levels``
    decides it, its sample's run's or, with no run behind it, the one the
    batch stated. A member counts where its reading is the consensus formula:
    one re-pointed to another reading, or one that dissents, carries a level
    about another formula.

    :param session: An open async session.
    :param data: The served records, one per live anchor, modified in place:
        ``member_levels`` (level -> members, in the scale's order) and
        ``member_level`` (:func:`identification_level.members_level`), each
        None where no such member states one.
    :param rows: The live anchors the records were built from.
    :return: ``data``.
    """
    counts = await count_member_levels(session, rows)
    for record in data:
        found = counts.get(record["batch_peak_id"])
        record["member_levels"] = (
            {level: found[level] for level in LEVELS if level in found}
            if found
            else None
        )
        record["member_level"] = members_level(found)
    return data


async def _with_member_engines(
    session, data: list[dict], rows, *, snapshot: bool = False
) -> list[dict]:
    """Put on each anchor how many of its members each engine read:
    ``member_engines``, engine name -> members, over the members that name an
    engine (``BatchPeakOccurrence.engine``, MAS-1438). A member folded from a
    run names the run's engine, one folded with no run the in-app engine, and
    one a batch import re-pointed the importing engine; one a batch stage
    rewrote names the in-app engine. None where no member
    names one: each was written before the engine was kept.

    A live anchor's members are read in one grouped statement over the served
    anchors (:func:`_member_engines`); a snapshot's ride in its member arrays,
    and one taken before the members kept their engine serves None.

    :param session: An open async session.
    :param data: The served records, one per row, modified in place.
    :param rows: The live anchors or the snapshot rows they were built from.
    :param snapshot: Whether ``rows`` are a run's snapshot rows.
    :return: ``data``.
    """
    if snapshot:
        counts = {row.batch_peak_id: snapshot_member_engines(row) for row in rows}
    else:
        counts = await _member_engines(session, [row.batch_peak_id for row in rows])
    for record in data:
        record["member_engines"] = counts.get(record["batch_peak_id"])
    return data


async def _member_engines(
    session, batch_peak_ids: list[str]
) -> dict[str, Optional[dict[str, int]]]:
    """Each anchor's members per engine, in name order, as
    :func:`~mascope_backend.api.new.peak_assignments.batch_runs.engine_counts`
    counts a snapshot's: one grouped read, the ids as one array parameter, as
    :func:`_member_targets` reads. An anchor no member of which names an
    engine is not in it."""
    if not batch_peak_ids:
        return {}
    query = (
        select(
            BatchPeakOccurrence.batch_peak_id,
            BatchPeakOccurrence.engine,
            func.count(),
        )
        .where(
            BatchPeakOccurrence.batch_peak_id
            == any_(bindparam("anchors", batch_peak_ids, type_=ARRAY(String))),
            BatchPeakOccurrence.engine.is_not(None),
        )
        .group_by(BatchPeakOccurrence.batch_peak_id, BatchPeakOccurrence.engine)
    )
    await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
    rows = (await session.execute(query)).all()
    await session.execute(text("SET LOCAL plan_cache_mode = DEFAULT"))
    found: dict[str, dict[str, int]] = defaultdict(dict)
    for batch_peak_id, engine, n in rows:
        found[batch_peak_id][engine] = n
    return {anchor: dict(sorted(counts.items())) for anchor, counts in found.items()}


async def _with_consensus_targets(
    session, data: list[dict], rows, *, snapshot: bool = False
) -> list[dict]:
    """Put the target compound each anchor's consensus names on its record.

    The consensus names a compound where its members reading the consensus
    formula agree on one (:func:`~mascope_backend.api.new.peak_assignments.
    listing.consensus_target_id`); what that compound declares is read now,
    as the sample ledger reads it. A live anchor's members are read in one
    grouped statement over the served anchors, whatever their number
    (:func:`_member_targets`); a snapshot's ride in its member arrays, and one
    taken before the members kept their targets, or before they said whether
    the fold read them, answers off its registry as it did then.

    Every record carries the compound's id as ``consensus_target_id``, None
    where the consensus names none or the compound is gone: a snapshot's array
    and a registry entry keep the id of a compound deleted since.
    ``reference_listing.target`` carries what
    the compound declares, and only where it declares a name or an InChIKey
    (:func:`~mascope_backend.api.new.peak_assignments.listing.
    target_candidate`), so the id is what tells a reader the row is a target's.

    :param session: An open async session.
    :param data: The served records, one per row, modified in place.
    :param rows: The live anchors or the snapshot rows they were built from.
    :param snapshot: Whether ``rows`` are a run's snapshot rows.
    :return: ``data``.
    """
    if snapshot:
        members_of = {row.batch_peak_id: _snapshot_member_targets(row) for row in rows}
    else:
        members_of = await _member_targets(session, [row.batch_peak_id for row in rows])
    target_of = {
        row.batch_peak_id: consensus_target_id(
            row.candidates,
            row.consensus_formula,
            members_of.get(row.batch_peak_id, ()),
        )
        for row in rows
    }
    targets = await target_candidates(session, target_of.values())
    for record in data:
        target_id = target_of.get(record["batch_peak_id"])
        record["consensus_target_id"] = target_id if target_id in targets else None
        record["reference_listing"] = with_target(
            record.get("reference_listing"), targets.get(target_id)
        )
    return data


async def _member_targets(
    session, batch_peak_ids: list[str]
) -> dict[str, list[tuple[int, Optional[str], bool]]]:
    """Each anchor's distinct (registry index, own target, whether the fold
    read it) triples among its assigned members: one grouped read, the ids as
    one array parameter, so a ledger of any size stays one statement, planned
    for that array (as :func:`_with_member_levels` reads)."""
    found: dict[str, list[tuple[int, Optional[str], bool]]] = defaultdict(list)
    if not batch_peak_ids:
        return found
    query = (
        select(
            BatchPeakOccurrence.batch_peak_id,
            BatchPeakOccurrence.candidate,
            BatchPeakOccurrence.target_compound_id,
            BatchPeakOccurrence.target_read,
        )
        .where(
            BatchPeakOccurrence.batch_peak_id
            == any_(bindparam("anchors", batch_peak_ids, type_=ARRAY(String))),
            BatchPeakOccurrence.candidate.is_not(None),
        )
        .group_by(
            BatchPeakOccurrence.batch_peak_id,
            BatchPeakOccurrence.candidate,
            BatchPeakOccurrence.target_compound_id,
            BatchPeakOccurrence.target_read,
        )
    )
    await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
    rows = (await session.execute(query)).all()
    await session.execute(text("SET LOCAL plan_cache_mode = DEFAULT"))
    for batch_peak_id, candidate, target_compound_id, target_read in rows:
        found[batch_peak_id].append((candidate, target_compound_id, bool(target_read)))
    return found


def _snapshot_member_targets(row) -> list[tuple[Any, Optional[str], bool]]:
    """A snapshot row's (registry index, own target, whether the fold read
    it) per member, as the live ledger served them when it was taken: every
    target None in a snapshot taken before the members kept one, and every
    flag false in one taken before they said whether the fold read it."""
    arrays = row.members if isinstance(row.members, dict) else {}
    candidates = arrays.get("candidates") or []
    targets = arrays.get("target_compound_ids") or []
    reads = arrays.get("target_reads") or []
    return [
        (
            candidate,
            targets[i] if i < len(targets) else None,
            bool(reads[i]) if i < len(reads) else False,
        )
        for i, candidate in enumerate(candidates)
    ]


async def _live_series(
    session, batch_peak_ids: list[str], sample_item_ids: list[str] | None
) -> dict[str, dict[str, list]]:
    """The live members of some batch peaks as the series read serves them:
    per batch peak, parallel arrays of each member's sample, its own peak in
    that sample (so a chart point can be followed back to the sample peak it
    was folded from), its intensity, its tier and its role, the member's own,
    which the batch's vote reads, not its run row's.

    :param session: An open async session.
    :param batch_peak_ids: The batch peaks; none reads nothing.
    :param sample_item_ids: Only these samples' members, where given.
    :return: Batch peak id -> its arrays; a batch peak with no member read is
        not in it.
    """
    series_by_peak: dict[str, dict[str, list]] = {}
    if not batch_peak_ids:
        return series_by_peak
    query = select(
        BatchPeakOccurrence.batch_peak_id,
        BatchPeakOccurrence.sample_item_id,
        BatchPeakOccurrence.sample_peak_id,
        BatchPeakOccurrence.intensity,
        BatchPeakOccurrence.tier,
        BatchPeakOccurrence.role,
    ).where(BatchPeakOccurrence.batch_peak_id.in_(batch_peak_ids))
    if sample_item_ids:
        query = query.where(BatchPeakOccurrence.sample_item_id.in_(sample_item_ids))
    for row in (await session.execute(query)).all():
        series = series_by_peak.setdefault(row.batch_peak_id, _empty_series())
        series["sample_item_ids"].append(row.sample_item_id)
        series["sample_peak_ids"].append(row.sample_peak_id)
        series["intensities"].append(row.intensity)
        series["tiers"].append(tier_name(row.tier))
        series["roles"].append(role_name(row.role))
    return series_by_peak


@api_controller()
async def get_batch_peak_series(
    sample_batch_id: str | None = None,
    sample_item_ids: list[str] | None = None,
    batch_peak_ids: list[str] | None = None,
    tier: str | None = None,
    min_n_present: int = 2,
    batch_peak_run_id: str | None = None,
) -> dict:
    """Retrieve per-sample batch-peak data in a compact columnar form.

    Returns one record per batch peak carrying the consensus metadata once, plus a
    ``peak_series`` object of parallel arrays (``sample_item_ids``,
    ``sample_peak_ids``, ``intensities``, ``tiers``, ``roles``) holding the
    per-sample values -- the batch-overview trace for that peak (:func:`_live_series`).

    Batch peaks are scoped by ``sample_batch_id`` (the full-batch load) or by an
    explicit ``sample_item_ids`` list (a single-sample slice, for incremental
    chart append); ``batch_peak_ids`` further narrows to specific peaks. The
    occupancy filter ``min_n_present`` drops singleton/noise batch peaks from the
    default drawable set on a full-batch load; pass ``min_n_present=1`` to include
    every peak. It is not applied to sample-slice or explicit-peak requests.

    :param sample_batch_id: Batch whose batch peaks to load
    :param sample_item_ids: Restrict to batch peaks seen in these samples, and
        restrict each series to these samples
    :param batch_peak_ids: Restrict to these batch peaks
    :param tier: Filter by consensus tier
    :param min_n_present: Occupancy floor for the full-batch load
    :return: Dictionary with status, message, results count, and series data
    """
    full_load = not sample_item_ids and not batch_peak_ids

    async with async_session() as session:
        # An earlier run's series come off its snapshot; the current run's,
        # or none named, off the live members below.
        if batch_peak_run_id:
            run = await session.get(BatchPeakRun, batch_peak_run_id)
            if run is None or (
                sample_batch_id and run.sample_batch_id != sample_batch_id
            ):
                raise NotFoundException(
                    f"Batch run '{batch_peak_run_id}' not found in this batch"
                )
            if not run.is_current:
                rows = await snapshot_rows(
                    session,
                    run,
                    batch_peak_ids=batch_peak_ids,
                    tier=tier,
                    min_n_present=min_n_present if full_load else 1,
                )
                data = []
                for row in rows:
                    series = snapshot_series(row, sample_item_ids)
                    if sample_item_ids and not series["sample_item_ids"]:
                        continue
                    data.append(
                        {
                            **snapshot_anchor_meta(row, run.sample_batch_id),
                            "peak_series": series,
                        }
                    )
                await _with_consensus_targets(session, data, rows, snapshot=True)
                return {
                    "status": "success",
                    "message": (
                        f"Retrieved {len(data)} batch peak"
                        f"{'s' if len(data) != 1 else ''} as run "
                        f"'{run.batch_peak_run_id}' left them"
                    ),
                    "results": len(data),
                    "data": data,
                }
        bp_query = select(BatchPeak)
        if sample_batch_id:
            bp_query = bp_query.where(BatchPeak.sample_batch_id == sample_batch_id)
        if sample_item_ids:
            bp_query = bp_query.where(
                BatchPeak.batch_peak_id.in_(
                    select(BatchPeakOccurrence.batch_peak_id)
                    .where(BatchPeakOccurrence.sample_item_id.in_(sample_item_ids))
                    .distinct()
                )
            )
        if batch_peak_ids:
            bp_query = bp_query.where(BatchPeak.batch_peak_id.in_(batch_peak_ids))
        if tier:
            bp_query = bp_query.where(BatchPeak.consensus_tier == tier)
        if full_load and min_n_present and min_n_present > 1:
            bp_query = bp_query.where(BatchPeak.n_present >= min_n_present)

        bp_rows = (await session.execute(bp_query)).scalars().all()
        requested_ids = [bp.batch_peak_id for bp in bp_rows]

        series_by_peak = await _live_series(session, requested_ids, sample_item_ids)
        data = [
            {
                **_batch_peak_record(bp),
                "peak_series": series_by_peak.get(bp.batch_peak_id, _empty_series()),
            }
            for bp in bp_rows
        ]
        await _with_consensus_targets(session, data, bp_rows)

    return {
        "status": "success",
        "message": f"Retrieved {len(data)} batch peak{'s' if len(data) != 1 else ''}",
        "results": len(data),
        "data": data,
    }


async def _snapshot_ledger(
    session,
    run,
    sample_batch_id: str,
    *,
    tier: str | None,
    min_n_present: int,
    engine_tier: str | None,
    tier_disagrees: bool | None,
) -> dict:
    """An earlier run's ledger, off its snapshot, in the live ledger's shape
    (:func:`get_batch_peak_ledger`)."""
    rows = await snapshot_rows(
        session,
        run,
        tier=tier,
        min_n_present=min_n_present,
        engine_tier=engine_tier,
        tier_disagrees=tier_disagrees,
    )
    data = [snapshot_anchor_meta(row, sample_batch_id) for row in rows]
    await _with_consensus_targets(session, data, rows, snapshot=True)
    await _with_member_engines(session, data, rows, snapshot=True)
    # The groups span the whole snapshot, whatever the rows' filters.
    filtered = bool(tier or engine_tier or tier_disagrees is not None) or (
        bool(min_n_present) and min_n_present > 1
    )
    whole = await snapshot_rows(session, run) if filtered else rows
    groups = await read_batch_groups(
        session, sample_batch_id, [snapshot_group_row(row) for row in whole]
    )
    # So does each partition's N: the samples the run had folded.
    partitions = partition_samples(snapshot_partition_samples(whole))
    # A snapshot keeps no link from its members to the rows of their
    # runs, so it serves no member levels: they are the live ledger's.
    for record in data:
        record["member_levels"] = None
        record["member_level"] = None
    return {
        "status": "success",
        "message": (
            f"Retrieved {len(data)} batch peak{'s' if len(data) != 1 else ''} "
            f"as run '{run.batch_peak_run_id}' left them"
        ),
        "results": len(data),
        "data": data,
        "batch_groups": groups,
        "partition_samples": partitions,
        # Where the stages stand now: a snapshot is a past ledger, and
        # what would bring the batch up to date is the live one's.
        **await stage_standing(sample_batch_id),
    }


@api_controller()
async def get_batch_peak_ledger(
    sample_batch_id: str,
    tier: str | None = None,
    min_n_present: int = 2,
    batch_peak_run_id: str | None = None,
    engine_tier: str | None = None,
    tier_disagrees: bool | None = None,
) -> dict:
    """Metadata-only list of a batch's batch peaks -- the ledger table feed.

    One row per batch peak with its consensus (m/z, formula, tier, prevalence,
    brightest member, isotopologue parent) but WITHOUT the per-sample series, so
    a 1000+ row ledger stays cheap: it reads the occurrence table once, grouped
    and only for the rows it serves, for the members' levels. The chart fetches
    series only for the rows the user selects.

    ``isotopologue_of`` is one hop: it names the batch peak whose family this one
    belongs to as its own members observed it. An isotopologue whose parent is
    itself an isotopologue is left as observed, and a parent this call filtered out
    (by tier, or by the occupancy floor) is simply not in the response -- both
    are the reader's to resolve, which it can because it holds the whole list.

    ``engine_tier`` and ``tier_disagrees`` filter on an importing engine's own
    tier as the sample ledger's read does (:func:`batch_runs.engine_tier_filters`).

    ``batch_groups`` are the rows each of the batch's readings spans - a
    series, the channels of one neutral, a co-variation record's partners, a
    batch check's pair - over the whole batch or snapshot whatever the filters
    keep (``batch_series.batch_groups``): the same groups a sample's detail
    row serves its batch peak's.

    ``partition_samples`` is each partition's N, once per response: a list of
    ``{ionization_mode_id, intensity_variable, n_samples}``, the samples
    folded into that ionization mode and instrument type, over the whole
    batch or snapshot whatever the filters keep. A row's ``n_present`` is out
    of the entry of its own two fields. A sample of the batch never folded
    is in no entry, so the batch's sample list is no N.

    ``member_level`` and ``member_levels`` are the levels stated of the
    anchor's members for its consensus formula, each by its run's row or, with
    none behind it, by the batch (:func:`_with_member_levels`): one grouped
    read over the served rows' members. None on an earlier run's snapshot.

    ``member_engines`` is how many of the anchor's members each engine read,
    engine name -> members, where a member names one (:func:`_with_member_engines`).
    """
    async with async_session() as session:
        # An earlier run's ledger comes off its snapshot, in the same shape.
        run = await resolve_run(session, sample_batch_id, batch_peak_run_id)
        if run is not None:
            return await _snapshot_ledger(
                session,
                run,
                sample_batch_id,
                tier=tier,
                min_n_present=min_n_present,
                engine_tier=engine_tier,
                tier_disagrees=tier_disagrees,
            )
        query = select(BatchPeak).where(BatchPeak.sample_batch_id == sample_batch_id)
        if tier:
            query = query.where(BatchPeak.consensus_tier == tier)
        if min_n_present and min_n_present > 1:
            query = query.where(BatchPeak.n_present >= min_n_present)
        query = query.where(
            *engine_tier_filters(BatchPeak, engine_tier, tier_disagrees)
        )
        bp_rows = (await session.execute(query.order_by(BatchPeak.mz))).scalars().all()
        data = [_batch_peak_record(bp) for bp in bp_rows]
        await _with_consensus_targets(session, data, bp_rows)
        await _with_member_levels(session, data, bp_rows)
        await _with_member_engines(session, data, bp_rows)
        # The groups span the whole batch, whatever the rows' filters: a
        # sample's detail row reads the same (``batch_series.batch_groups``).
        groups = await read_batch_groups(session, sample_batch_id)
        # Each partition's N, the samples folded into it, over the whole batch
        # too: the statement the search splits on.
        partitions = partition_samples(
            await partition_sample_counts(session, sample_batch_id)
        )

    return {
        "status": "success",
        "message": f"Retrieved {len(data)} batch peak{'s' if len(data) != 1 else ''}",
        "results": len(data),
        "data": data,
        "batch_groups": groups,
        "partition_samples": partitions,
        **await stage_standing(sample_batch_id),
    }


@api_controller()
async def get_batch_peak_counterpart(
    sample_item_id: str,
    sample_peak_id: str,
    target_sample_item_id: str,
) -> dict:
    """Resolve one sample peak's counterpart in another sample, via its batch peak.

    "The same peak in another sample" has a first-class definition in the batch
    model: two observed peaks are the same species when they folded into the same
    frozen m/z anchor. This walks that mapping in reverse, which is the direction
    the occurrence table was never read in before -- two hops over
    ``BatchPeakOccurrence``: the source peak's occurrence gives its
    ``batch_peak_id``, and that anchor's occurrence in the target sample is the
    counterpart. It answers a question no existing read can: the series feed is
    keyed by batch peak and has no way in from a ``sample_peak_id``.

    Empty is a normal answer, never an error, and it covers every way the two
    samples can fail to share a species: the source peak was never folded (its
    sample has no completed run, or batch peaks were never computed for the
    batch), the anchor was never observed in the target sample, or the two
    samples belong to different batches, ionization modes or instrument types.
    The last case needs no enforcement branch because it cannot match: a batch
    peak is stamped with its ``sample_batch_id``, ``ionization_mode_id`` and
    ``intensity_variable`` (the unit that names its instrument type) when it is
    minted, and a sample's batch is a scalar column, so a cross-batch pair - or
    an Orbitrap and a TOF sample of one batch - simply finds no row.

    Two caveats worth knowing when a lookup comes back empty. Recomputing a
    sample's peaks mints fresh ``peak_id`` values, so that sample's stored
    occurrences point at peaks that no longer exist until it is folded again.
    And ``.limit(1)`` is defensive rather than decorative: no constraint makes
    ``(sample_item_id, sample_peak_id)`` unique -- that holds only because the
    fold writes one occurrence per assignment row and deletes a sample's prior
    occurrences before re-inserting. The ``order_by`` keeps the answer stable if
    that invariant were ever broken, rather than returning a different peak per
    request.

    Hop 2 rides the unique index on ``(batch_peak_id, sample_item_id)``. Hop 1
    has no index on ``sample_peak_id``, so it filters over the source sample's
    own occurrences; that is one indexed scan per sample switch, not per frame.

    :param sample_item_id: The sample the peak being followed belongs to
    :param sample_peak_id: The peak to find a counterpart for
    :param target_sample_item_id: The sample to find it in
    :return: Dictionary with status, message, results count, and 0 or 1 rows
    """
    anchor = select(BatchPeakOccurrence.batch_peak_id).where(
        BatchPeakOccurrence.sample_item_id == sample_item_id,
        BatchPeakOccurrence.sample_peak_id == str(sample_peak_id),
    )

    async with async_session() as session:
        row = (
            await session.execute(
                select(
                    BatchPeakOccurrence.batch_peak_id,
                    BatchPeakOccurrence.sample_item_id,
                    BatchPeakOccurrence.sample_peak_id,
                    BatchPeak.mz,
                    BatchPeakOccurrence.mz_delta_ppm,
                    BatchPeakOccurrence.intensity,
                    BatchPeakOccurrence.tier,
                    BatchPeakOccurrence.peak_assignment_id,
                )
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(
                    BatchPeakOccurrence.batch_peak_id.in_(anchor),
                    BatchPeakOccurrence.sample_item_id == target_sample_item_id,
                )
                .order_by(BatchPeakOccurrence.batch_peak_id)
                .limit(1)
            )
        ).first()

    # The member stores its m/z as an offset from the anchor and its tier as a
    # code; the wire keeps the absolute m/z and the tier name it always had.
    data = (
        [
            {
                "batch_peak_id": row.batch_peak_id,
                "sample_item_id": row.sample_item_id,
                "sample_peak_id": row.sample_peak_id,
                "sample_peak_mz": mz_from_delta(row.mz, row.mz_delta_ppm),
                "intensity": row.intensity,
                "tier": tier_name(row.tier),
                "peak_assignment_id": row.peak_assignment_id,
            }
        ]
        if row is not None
        else []
    )
    message = (
        f"Resolved peak '{sample_peak_id}' into sample '{target_sample_item_id}'"
        if data
        else (
            f"No counterpart for peak '{sample_peak_id}' in sample "
            f"'{target_sample_item_id}'"
        )
    )
    return {
        "status": "success",
        "message": message,
        "results": len(data),
        "data": data,
    }
