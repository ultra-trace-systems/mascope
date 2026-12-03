"""The stage list's elect stage: one reading per peak, the ledger's rows.

The search's matches and the given readings made rows (:func:`elect`,
:func:`_elect_given`, :func:`_elect_rows`), each a run's reading where the
path judges under a run's rules (:func:`_read_as_a_run_reads`); the listed
compounds and isotopologue strips the sample's batch decided
(:func:`_elect_batch_listed`, :func:`_read_batch_strips`); Stage A's families
recorded; and a person's choice elected as given
(:func:`_elect_persons_choice`).

Split from ``pipeline``, which re-exports its public names, so
``from ...pipeline import elect`` keeps working. Of the pipeline's six
modules this one imports ``run_context`` alone.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter

from mascope_backend.api.new.cheminfo.utils import to_custom_element_format
from mascope_backend.api.new.peak_assignments import (
    batch_lines,
    given_rivals,
    judging_loop,
    prepasses,
    sample_mechanisms,
    stage_a_pass,
)
from mascope_backend.api.new.peak_assignments.alternatives_scoring import (
    seed_shortlists,
)
from mascope_backend.api.new.peak_assignments.batch_decisions import (
    LISTED_ELECTED,
    LISTED_LIFTED,
    elect_listed,
    read_strips,
)
from mascope_backend.api.new.peak_assignments.engine import (
    drop_ions_claimed_elsewhere,
    evidence_for,
    formula_identity,
    invert_matches_to_peak_assignments,
    record_displaced_list_readings,
    record_same_ion_readings,
    tier_for_evidence,
)
from mascope_backend.api.new.peak_assignments.halogen_twins import record_twins
from mascope_backend.api.new.peak_assignments.reagent_pass import FragmentClaims
from mascope_backend.api.new.peak_assignments.row_terms import SOURCE_UNTARGETED
from mascope_backend.api.new.peak_assignments.run_context import (
    Proposal,
    Rules,
    RunContext,
)
from mascope_backend.api.new.peak_assignments.seeded_scoring import score_seeds
from mascope_backend.api.new.peak_assignments.stage_a_pass import reference_named
from mascope_backend.api.new.peak_assignments.tiers import TIER_CANDIDATE
from mascope_backend.api.new.peak_assignments.untargeted_rows import (
    untargeted_matches_to_peak_assignments,
)
from mascope_backend.runtime import runtime


# --- elect ----------------------------------------------------------------------


async def elect(ctx: RunContext) -> None:
    """One reading per peak: the ledger's committed rows.

    The search's matches become rows on the peaks it was offered and no
    earlier stage took (``untargeted_rows.untargeted_matches_to_peak_assignments``),
    carrying the list readings it displaced and the twins it read. Given
    readings are elected as Stage A elects a list's. Under a run's rules none
    is elected on a peak the claim stage took, and each is then the row a run
    of the sample makes of it, a list's or the search's
    (:func:`_read_as_a_run_reads`). Then, on the rows of both:

    - a list's matches carry the other readings of their ion
      (``stage_a_pass._record_same_ion_readings``), which reads no tier and so is
      written once however many rounds judge them;
    - and a reading the batch's series detection proposed for its peak
      carries the series' record, which the tiering pass counts as a second
      observation (step 4.1), the detection's own measurement of it included
      (:attr:`RunContext.series_by_peak`). Not on a decoy arm: the batch
      ledger is the control's chemistry, not the arm's.

    The batch's decisions enter here as :data:`BATCH_INPUTS` says. Before
    any of the above, the batch's source ions are claimed and each listed
    compound it decided present is elected on its peak, each as the batch's
    own claim takes a member (``batch_decisions.claim_source_ions``,
    ``batch_decisions.elect_listed``). After the same-ion readings, and
    before the series' records, each row the batch stripped as a parent's
    isotope line is read as that line (``batch_decisions.read_strips``): the
    judging then reads the line, and the series, as the batch decided them,
    and its fragment claim reads the ledger the strips left.
    """
    # Off the event loop, each: rows from a large frame are seconds of pandas.
    if ctx.path.proposal in (Proposal.GIVEN, Proposal.PERSONS_FORMULA) and (
        ctx.seeded is not None
    ):
        await asyncio.to_thread(_elect_given, ctx)
        await given_rivals.measure_given_rivals(ctx, score_seeds)
    if ctx.path.rules is Rules.SPECTRUM:
        _elect_persons_choice(ctx)
        return
    await asyncio.to_thread(_elect_rows, ctx)
    if ctx.config.stage_b_confidence and ctx.search is not None:
        # The search's winners' shortlists (step 4.15), measured once they are
        # rows and before the judging: each formula joins its winner's rival
        # set, which the caps read (``alternatives_scoring.seed_shortlists``).
        ctx.shortlist = await seed_shortlists(
            ctx.sample,
            ctx.stage_a + ctx.stage_b,
            ctx.searched_mechanisms,
            ctx.match_params,
            peak_budget=ctx.config.stage_b_confidence_peaks,
            model=ctx.model,
        )


def _elect_given(ctx: RunContext) -> None:
    """The given readings elected (:func:`elect`)."""
    sample = ctx.sample
    config = ctx.config
    frame = ctx.seeded[3]
    if ctx.path.rules is Rules.RUN:
        # No reading is elected on a peak the claim stage took, as a run
        # elects none there: Stage A drops an ion whose monoisotopic line a
        # pre-pass claimed and any line that landed on a claimed peak, and
        # the search drops its rows on them
        # (``engine.drop_ions_claimed_elsewhere``). A list's reading was
        # measured without them (:func:`score`); the search's is dropped
        # once measured, its fit reading them as the pattern. A person's
        # formula takes the peak it was chosen for.
        frame = drop_ions_claimed_elsewhere(frame, ctx.claimed_peak_ids)
    # One reading per peak among the given ones, elected as Stage A elects
    # a list's: the measured ion owns the peak its gated line paired to,
    # an isotopologue beside its ion's monoisotopic row, and the rest are
    # its alternatives (``engine.invert_matches_to_peak_assignments``).
    # Uncalibrated as a batch decision always was, the run's listed neutrals spared.
    rows = invert_matches_to_peak_assignments(
        frame,
        sample_item_id=sample.sample_item_id,
        peak_assignment_run_id=ctx.run_id,
        candidate_threshold=config.candidate_threshold,
        assigned_threshold=config.assigned_threshold,
        max_alternatives=config.max_alternatives,
        instrument=ctx.instrument_type,
        calibration=None,
        spared=reference_named(ctx.listed_ions),
    )
    judging_loop.raise_to_floors(rows, ctx.floors)
    if ctx.path.rules is Rules.RUN:
        ctx.stage_a, ctx.stage_b = _read_as_a_run_reads(ctx, rows)
    else:
        ctx.stage_a = rows


def _elect_rows(ctx: RunContext) -> None:
    """The search's rows, and what every path's rows carry (:func:`elect`)."""
    sample = ctx.sample
    config = ctx.config
    search = ctx.search
    if search is not None and search.ran:
        election = search.election
        released = set() if election is None else election.released
        ctx.stage_b = untargeted_matches_to_peak_assignments(
            search.matches,
            peaks_df=search.frame,
            sample_item_id=sample.sample_item_id,
            peak_assignment_run_id=ctx.run_id,
            candidate_threshold=config.candidate_threshold,
            assigned_threshold=config.assigned_threshold,
            mechanism_id_by_notation=search.mechanism_id_by_notation,
            formula_formatter=to_custom_element_format,
            max_alternatives=config.max_alternatives,
            minor_channels=ctx.resolved_profile.minor_channels,
            excluded_peak_ids=search.excluded - released,
            fit_by_seed=ctx.fit_by_seed,
        )
        # Each names a reading at the head of the row's alternatives, under
        # the cap: the reading the twin replaced leads, then the list reading
        # the row displaced.
        held = (
            0
            if election is None
            else record_displaced_list_readings(
                ctx.stage_b, election.displaced, config.max_alternatives
            )
        )
        record_twins(ctx.stage_b, search.twin_records, config.max_alternatives)
        if election is None:
            runtime.logger.info(
                f"Untargeted search of sample '{sample.sample_item_name}' read "
                f"{len(ctx.stage_b)} rows on its {len(search.remainder)} "
                "representative peaks and their lines "
                f"({time.perf_counter() - search.started:.1f} s)"
            )
        else:
            runtime.logger.info(
                f"Stage B assigned {len(ctx.stage_b)} of {len(search.remainder)} "
                "remaining peaks via untargeted search; of "
                f"{election.summary['measured']} list hits it measured, "
                f"{election.summary['with_rivals']} kept their peak against a "
                f"closed-shell rival and {election.summary['taken_by_rivals']} "
                f"lost it to one ({held} held by the search) "
                f"({time.perf_counter() - search.started:.1f} s)"
            )
    prepasses.claim_batch_source_on_known_set(ctx)
    if ctx.decided:
        _elect_batch_listed(ctx)
    ctx.same_ion_families = _record_stage_a_families(ctx)
    if ctx.batch.strips:
        _read_batch_strips(ctx)
    # A decoy arm reads no series of the batch's (:data:`BATCH_INPUTS`), and
    # stamps none of its own.
    if ctx.decoy_plan is None:
        batch_lines.stamp_series(
            ctx.stage_a + ctx.stage_b, {**ctx.batch.series, **ctx.series_by_peak}
        )


def _record_stage_a_families(ctx: RunContext) -> int:
    """Stage A's same-ion families, each row's read through the mechanisms
    ``sample_mechanisms.family_mechanisms`` gives it."""
    return sum(
        stage_a_pass._record_same_ion_readings(
            rows,
            searched_mechanisms=mechanisms,
            resolved_profile=ctx.resolved_profile,
            max_alternatives=ctx.config.max_alternatives,
        )
        for rows, mechanisms in sample_mechanisms.family_mechanisms(
            ctx.stage_a, ctx.searched_mechanisms, ctx.judged_mechanisms
        )
    )


def _elect_batch_listed(ctx: RunContext) -> None:
    """The listed compounds the batch decided present, elected on their peaks
    (``batch_decisions.elect_listed``), measured on the axis as stored: a
    decoy arm claims what its control claims. Each elected or lifted row
    stands at candidate on the decision (:attr:`RunContext.floors`), which
    the refit's re-score lowers no row below and only a cap does, as the
    batch's own judging holds its members (``batch_rejudge.floors_of``)."""
    source = sample_mechanisms._source_axis(ctx.peaks_df)
    ctx.stage_a, ctx.stage_b, ctx.listed_outcomes = elect_listed(
        ctx.stage_a,
        ctx.stage_b,
        ctx.decided,
        claimed_peak_ids=ctx.claimed_peak_ids,
        peaks=ctx.peaks_df,
        source_mz=dict(
            zip(
                source["sample_peak_id"].astype(str),
                source["mz"].astype(float),
                strict=True,
            )
        ),
        sample_item_id=ctx.sample.sample_item_id,
        run_id=ctx.run_id,
    )
    for peak_id, outcome in ctx.listed_outcomes.items():
        if outcome in (LISTED_ELECTED, LISTED_LIFTED):
            ctx.floors[peak_id] = TIER_CANDIDATE
    outcomes = Counter(ctx.listed_outcomes.values())
    ctx.batch_applied["listed"] = dict(sorted(outcomes.items()))
    runtime.logger.info(
        f"Sample '{ctx.sample.sample_item_name}' read {len(ctx.decided)} listed "
        "compounds its batch decided present: "
        + ", ".join(f"{count} {why}" for why, count in sorted(outcomes.items()))
    )


def _read_batch_strips(ctx: RunContext) -> None:
    """The rows the batch stripped as a parent's isotope line, read as that
    line on the elected rows (``batch_decisions.read_strips``), before the
    judging reads the ledger: no peak the claim stage took is read so. A line
    read off a peak no stage read joins Stage A's rows."""
    elected = len(ctx.stage_a) + len(ctx.stage_b)
    rows, outcomes = read_strips(
        ctx.stage_a + ctx.stage_b,
        ctx.batch.strips,
        claimed_peak_ids=ctx.claimed_peak_ids,
        peaks=ctx.peaks_df,
        sample_item_id=ctx.sample.sample_item_id,
        run_id=ctx.run_id,
    )
    ctx.stage_a = [*ctx.stage_a, *rows[elected:]]
    ctx.batch_applied["strips"] = dict(sorted(outcomes.items()))
    runtime.logger.info(
        f"Sample '{ctx.sample.sample_item_name}' read {len(ctx.batch.strips)} rows "
        "its batch stripped as a parent's isotope line: "
        + ", ".join(f"{count} {why}" for why, count in sorted(outcomes.items()))
    )


def _read_as_a_run_reads(
    ctx: RunContext, rows: list[dict]
) -> tuple[list[dict], list[dict]]:
    """Each given reading as the row a run of the sample makes of it, so the
    judging asks it what a run asks of that row.

    A run commits an ion its lists hold through Stage A, as that list's row
    (``engine.listed_ions``): the target library's names its compound, and
    either carries the reference lists' names for its neutral. Every other
    reading a run commits is the formula search's, and so is such a given
    one: the batch searched for it, or a series or an import named it, and a
    run of the sample would have had to search for it too. The search's rows
    (``source`` untargeted) then get what the search gives its own before any
    judging: the other readings of their ion it would have held, which the
    partner gate and the cross-channel pass weigh
    (``engine.record_same_ion_readings``). The judging then caps a reading
    through a secondary channel as it caps the search's, a list naming its
    neutral lifting it (``engine.cap_second_channel``), and the tiering pass
    asks them the rules it asks only of the search's rows: the lone peak, the
    radical, the context's priors, the nitrate skeleton and the shapes of a
    formula found by mass.

    :param ctx: The pass, its lists read (:func:`_propose_given`).
    :param rows: The elected rows, each isotopologue beside its owner.
    :return: The lists' rows and the search's, as Stage A's and the search's
        rows of a run.
    """
    listed: list[dict] = []
    searched: list[dict] = []
    for row in rows:
        ion = ctx.listed_ions.get(
            (
                formula_identity(row.get("assigned_formula")),
                str(row.get("ionization_mechanism_id")),
            )
        )
        if ion is None:
            row["source"] = SOURCE_UNTARGETED
            searched.append(row)
            continue
        row["target_compound_id"] = ion.target_compound_id
        if ion.reference_identities:
            row["provenance"]["reference_identities"] = ion.reference_identities
        listed.append(row)
    for family_rows, mechanisms in sample_mechanisms.family_mechanisms(
        searched, ctx.searched_mechanisms, ctx.judged_mechanisms
    ):
        notations, mechanism_id_by_notation = (
            sample_mechanisms._untargeted_ionization_notations(mechanisms)
        )
        record_same_ion_readings(
            family_rows,
            mechanism_id_by_notation=mechanism_id_by_notation,
            search_config=ctx.resolved_profile.search_config(notations),
            heuristics_config=ctx.resolved_profile.heuristics_config(),
            formula_formatter=to_custom_element_format,
            max_alternatives=ctx.config.max_alternatives,
        )
    return listed, searched


def _elect_persons_choice(ctx: RunContext) -> None:
    """A person's formula takes the peak it was chosen for, tiered on its
    evidence under the path's bands as both engine stages tier theirs: the hand
    chooses the formula, but what tier the choice earns is still measured. A
    pin's reading is the elected one on each member's peak; a hand
    assignment's is the row given. Nothing else of a run's election is asked
    of it: no list, no fragment. The edit writes its family (``hand_claims``)."""
    config = ctx.config
    for row in ctx.chosen:
        row["tier"] = tier_for_evidence(
            evidence_for(row.get("fit_score"), row.get("assigned_formula")),
            candidate_threshold=config.candidate_threshold,
            assigned_threshold=config.assigned_threshold,
        )
    ctx.stage_a = [*ctx.stage_a, *ctx.chosen]
    ctx.fragments = FragmentClaims(
        rows=ctx.stage_a, fragments=[], peak_ids=set(), summary={"ladders": []}
    )
