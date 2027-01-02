"""One stage list for every assignment path.

A sample's peaks are assigned by one ordered list of stages, whichever path
asks (:data:`STAGES`):

1. **resolve** the chemistry: the sample's peaks, its mechanisms, the reagent
   profile and context, the secondary channels its spectrum opens;
2. **claim** the source's peaks: the reagent's lines and the detector's
   ringing, which no later stage is offered;
3. **propose** candidates: what the path proposes for each peak;
4. **score** every candidate the way a library line is scored;
5. **elect** one reading per peak, the ledger's rows;
6. **refit** the measurement model on the ledger as the reading changes leave
   it;
7. **judge** the readings: the reading changes and what the caps read of them;
8. **cap** the tiers, which only lowers one;
9. state the **level** (``identification_level.apply_levels``);
10. read the sample's **MS2** over the judged ledger, a run alone, and record
    what it says of each row's formula (``ms2_pass``), moving nothing;
11. **persist** what the path keeps.

The refit, judge and cap stages are one round (:data:`ROUND`): a cap can leave
a line in doubt on an assigned neighbour's envelope, which the next round reads
as that neighbour's, and the round runs again until nothing new is read
(``judging_loop.Judging``, :data:`judging_loop.MAX_CLAIM_ROUNDS`).

A path is a configuration of the list (:class:`AssignmentPath`), set by the
stage it starts at, what its propose stage proposes and where its measurement
model comes from, and it runs every stage from its start to the end
(:func:`run_stages`). Where it keeps what it judged is the caller's
(:attr:`RunContext.keep`).

What the sample's batch decided about it is a declared input of the list:
read once, in the resolve stage (``batch_decisions.read_batch_decisions``),
each kind entering at the stage that decides what it decides, and read by a
decoy arm only where the arm claims what its control claims
(:data:`BATCH_INPUTS`). A run records the versions it read (MAS-985).

Design: ``docs/dev/assignment_quality_plan.md``, milestone 7 (MAS-974,
finding 1).

The module is split, and re-exports the public names of the five below it,
so no caller changed. Lowest first: ``run_context`` (the stages, the paths,
the batch's declared inputs and the pass every stage fills), then beside each
other ``stage_resolve`` (resolve and claim) and ``stage_elect`` (elect),
``stage_a_reads`` (Stage A's assignments and the neighbour reads) and
``stage_propose`` (propose). This module keeps the score, refit, judge, cap,
level, MS2 and persist stages and the runner. None of the five imports it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import ExitStack

import pandas as pd

from mascope_backend.api.new.cheminfo.utils import to_custom_element_format
from mascope_backend.api.new.ionization.modes.versions import sample_label_purity
from mascope_backend.api.new.peak_assignments import (
    batch_lines,
    given_rivals,
    isotope_line_facts,
    judging_loop,
    kept_measurement,
    level_competitors,
    ms2_pass,
    name_universe,
    prepasses,
    rival_set,
    sample_inputs,
    sample_mechanisms,
    unexplained,
)
from mascope_backend.api.new.peak_assignments.alternatives_scoring import (
    WINNER_CONFIDENCE_KEY,
)
from mascope_backend.api.new.peak_assignments.amine_facts import record_amine_facts
from mascope_backend.api.new.peak_assignments.batch_decisions import cite_listed
from mascope_backend.api.new.peak_assignments.calibrated_window import (
    record_sample_window,
)
from mascope_backend.api.new.peak_assignments.engine import (
    build_unassigned_assignments,
    formula_identity,
)
from mascope_backend.api.new.peak_assignments.envelope_memo import open_memo
from mascope_backend.api.new.peak_assignments.identification_level import (
    IDENTIFICATION_LEVEL,
    apply_levels,
    hand_level,
    inherited_level,
)
from mascope_backend.api.new.peak_assignments.level_inputs import (
    RunFacts,
    recorded_facts,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    record_formula_structures,
)
from mascope_backend.api.new.peak_assignments.reagent_pass import fragment_ladders_for
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    UNTARGETED_NO_MATCH,
)
from mascope_backend.api.new.peak_assignments.run_context import (
    BATCH_INPUTS,
    BATCH_SEARCH,
    DECOY,
    INGEST_FOLD,
    PATHS,
    PERSONS_CHOICE,
    PROPAGATION,
    ROUND,
    RUN,
    STAGES,
    AssignmentPath,
    BatchInput,
    Measurement,
    Proposal,
    Rules,
    RunContext,
    SearchProposal,
    Stage,
    batch_kinds,
    claims_after_the_known_set,
)
from mascope_backend.api.new.peak_assignments.seeded_scoring import score_seeds
from mascope_backend.api.new.peak_assignments.split_facts import record_splits
from mascope_backend.api.new.peak_assignments.stage_a_reads import (
    NEIGHBOUR_READS_AT_ONCE,
    admitted_targets,
)
from mascope_backend.api.new.peak_assignments.stage_elect import elect
from mascope_backend.api.new.peak_assignments.stage_propose import propose
from mascope_backend.api.new.peak_assignments.stage_resolve import claim, resolve
from mascope_backend.api.new.peak_assignments.tiering import ask_absent_line
from mascope_backend.api.new.peak_assignments.tiers import TIER_ASSIGNED, TIER_CANDIDATE
from mascope_backend.api.new.peak_assignments.tof_facts import run_instrument_class
from mascope_backend.api.new.peak_assignments.untargeted_rows import (
    _resolve_peak_positions,
    untargeted_seeds,
)
from mascope_backend.runtime import runtime
from mascope_tools.composition.custom_elements import labelled_purity
from mascope_tools.composition.search_outcomes import (
    REFUSED_CANDIDATES,
    SEARCH_OUTCOME,
)


# --- score ----------------------------------------------------------------------


async def score(ctx: RunContext) -> None:
    """Measure every candidate the way Stage A measures one.

    The known set's readings were measured as ions in Stage A's own match
    pass. Every reading the search committed to is measured again here, as an
    ion, through one match pass over the sample, gated by the run's match
    params (``judging_loop._seeded_rescore``): the second measurement is what the
    row is tiered on, so a search's "assigned" and a list's mean one thing.
    Both are read at the run's model, the one the search ranked at; the
    winners fit none of their own.
    """
    if ctx.path.proposal in (Proposal.GIVEN, Proposal.PERSONS_FORMULA):
        if not ctx.seeds:
            # A hand assignment's reading comes measured.
            return
        # The given readings, each an ion measured as a list's is: in one match
        # pass over the sample's peaks, gated by its match parameters and fit
        # at its recorded model (``seeded_scoring.score_seeds``). Under a
        # run's rules a reading the sample's lists hold is the list's row a
        # run makes, and Stage A measures that one without its lines on the
        # peaks the claim stage took, before it gates and fits: so is it here.
        # Every other reading is the search's, whose re-score reads a claimed
        # peak as part of the pattern; the elect stage drops it there.
        # A person's choice reads no lists (:func:`_propose_given`), so it
        # holds none and keeps every line.
        listed_seeds = {
            seed
            for seed in ctx.seeds
            if (formula_identity(seed[0]), str(seed[1])) in ctx.listed_ions
        }
        # What the pass measured of the sample is kept (``kept_measurement``).
        ctx.seeded = await kept_measurement.score_kept(ctx, score_seeds, listed_seeds)
        ion_by_seed, _fits, _errors, scored_df = ctx.seeded
        if not scored_df.empty:
            ctx.seeded_frame = judging_loop.SeededFrame(scored_df, ion_by_seed)
        return
    search = ctx.search
    if search is None or not search.ran:
        return
    ctx.fit_by_seed, ctx.seeded_frame = await judging_loop._seeded_rescore(
        ctx.sample,
        ctx.match_params,
        untargeted_seeds(
            search.matches,
            search.mechanism_id_by_notation,
            to_custom_element_format,
        ),
        model=ctx.model,
        resolution=ctx.resolution,
        # The readings the search scored beside a peak's:
        # each row's rivals, measured in the frame its own reading is (``rival_set``).
        named=rival_set.search_rival_seeds(search, to_custom_element_format),
    )


# --- refit, judge, cap ----------------------------------------------------------


async def refit(ctx: RunContext) -> None:
    """Refit the measurement model on the ledger as the reading changes so far
    leave it: its second named point (v2), over the run's corroborated commits
    and the source's own lines (``mass_gate.measure_mass_gate``). Where the
    refit moves the model beyond the bound, every row is scored again at it
    before any cap (``judging_loop.rescore_rows``), so the caps read the model the
    rows were scored at; a decoy and a path reading the sample's recorded
    model refit nothing. It records every row's ceiling and lowers none.

    The first round sets up the judging (``judging_loop.Judging``) over the elected
    rows, with what every round reads: the sample's peaks, read for which
    lines each envelope's peaks hold, and the run's channels, bands, context
    and measurement.
    """
    if ctx.path.rules is Rules.SPECTRUM:
        # A person's choice refits nothing: it is asked at what was recorded.
        return
    if ctx.judging is None:
        mz_range = sample_inputs.measured_mz_range(ctx.sample)
        ctx.lines = SpectrumLines.from_peaks(ctx.peaks_df, ctx.resolution, mz_range)
        # The cap on how bright a source line may be to anchor the mass gate,
        # which the m/z calibration node puts on its calibrants.
        ctx.source_line_cap = await judging_loop._source_line_cap(ctx.sample)
        ctx.judging = _judging_for(ctx)
    # The judging's rounds are seconds on a large ledger: off the event loop.
    await asyncio.to_thread(ctx.judging.refit)


def _judging_for(ctx: RunContext) -> judging_loop.Judging:
    """The judging rounds over the elected rows, under the run's rules, at
    its model."""
    resolved_profile = ctx.resolved_profile
    refits = ctx.path.measurement is Measurement.FITTED or (
        ctx.path.measurement is Measurement.RECORDED and not ctx.model_recorded
    )
    # What the re-score reads, as the stages left it here.
    stage_a = (ctx.stage_a_scored, ctx.seeded_frame, ctx.stage_a_absent)
    return judging_loop.Judging(
        ctx.stage_a + ctx.stage_b,
        model=ctx.model,
        fallback_sigma_ppm=resolved_profile.fallback_sigma_ppm,
        notation_by_id=sample_mechanisms._notation_by_id(ctx.judged_mechanisms),
        mz_tolerance_ppm=ctx.scoring.mz_tolerance_ppm,
        abundance_floor=ctx.scoring.abundance_floor,
        max_alternatives=ctx.config.max_alternatives,
        lines=ctx.lines,
        tier_bands=ctx.config.tier_bands(),
        minor_channels=resolved_profile.minor_channels,
        partner_gated_channels=resolved_profile.partner_gated_channels,
        reagent_lines=ctx.reagent_rows,
        resolution=ctx.resolution,
        refits=refits,
        rescore=(
            (lambda model: judging_loop.fits_at(model, *stage_a)) if refits else None
        ),
        curve=ctx.confidence_curve,
        floors=ctx.floors,
        artifact_peak_ids=frozenset(ctx.artifact_peak_ids),
        instrument_type=ctx.instrument_type,
        listed_formulas=ctx.listed_formulas,
        opened_channels=resolved_profile.added_channels,
        given_channels=frozenset(resolved_profile.given_channels),
        source_line_cap=ctx.source_line_cap,
        context=resolved_profile.context,
        nox_skeleton=resolved_profile.nox_skeleton,
        fragment_ladders=fragment_ladders_for(resolved_profile.profile.name),
        rival_frames=rival_set.RivalFrames(
            ctx.stage_a_scored,
            (ctx.seeded_frame, ctx.rivals.frame, (ctx.shortlist or (None,))[0]),
            base=ctx.model,
            shortlists=None if ctx.shortlist is None else ctx.shortlist[1],
        ),
    )


async def judge(ctx: RunContext) -> None:
    """The reading changes, to their fixed point: the partner gate settles
    which molecule each ion read through a gated channel is, against the
    molecules the sample shows through the mode's own; the fragments the
    source made of a committed analyte are read as the source's on the settled
    ledger, before anything weighs them as molecules; and the cross-channel
    pass records what the settled readings say of each other
    (``judging_loop.Judging.judge``). A person's choice changes no reading: its
    formula is the person's."""
    if ctx.path.rules is Rules.SPECTRUM:
        return
    await asyncio.to_thread(ctx.judging.judge)


async def cap(ctx: RunContext) -> None:
    """The caps, which only lower a tier: the mass gate's, the cross-channel
    pass's and the tiering pass's rules (``judging_loop.Judging.cap``). Their
    order decides which cap a row names, never which tier it ends on.

    Where the caps leave a line in doubt on an assigned neighbour's envelope,
    another round reads it as that neighbour's (:func:`run_stages`); once
    none does, the round's rows are the judged ledger.
    """
    if ctx.path.rules is Rules.SPECTRUM:
        await asyncio.to_thread(_cap_by_the_spectrum, ctx)
        return
    await given_rivals.measure_held_rivals(ctx, score_seeds)
    # The tiering pass asks every committed row for the lines its formula
    # predicts: seconds on a large ledger, the longest stall a run held the
    # event loop for (MAS-947).
    await asyncio.to_thread(ctx.judging.cap)
    if ctx.judging.another_round():
        return
    ctx.judged = ctx.judging.result()
    ctx.fragments = ctx.judged.fragments
    prepasses._log_fragments(ctx.fragments, ctx.sample.sample_item_name)
    # The judging rewrote every row's tier reasons; a row elected on the
    # batch's decision names it again among them.
    cite_listed(ctx.judged.rows, ctx.decided, ctx.listed_outcomes)
    # Counted on the judged ledger, not at the stamp (``elect``): a row the
    # fragment claim took leaves the ledger with its record.
    anchored = batch_lines.series_anchored(ctx.judged.rows)
    if anchored:
        ctx.batch_applied["series"] = anchored
    ctx.tiering = {**ctx.judged.tiering, "series_anchored": anchored}
    # The calibrated window the level reads, a fact of the settled ledger: on
    # the anchors the last round's refit took, at the contract's minimum
    # (``calibrated_window``). A decoy arm's rows are placed in its control's,
    # never in one fitted on its own wrong formulas (``decoy``).
    plan = ctx.decoy_plan
    ctx.window = record_sample_window(
        ctx.judged.rows,
        ctx.reagent_rows,
        ctx.source_line_cap,
        ctx.instrument_type,
        inherited=None if plan is None else plan.calibrated_window,
    )
    # And the instrument class the level reads the file by: R(200) of its
    # width model (``tof_facts``).
    ctx.instrument_class = run_instrument_class(ctx.resolution, ctx.instrument_type)
    _report_judging(ctx)


def _cap_by_the_spectrum(ctx: RunContext) -> None:
    """The spectrum's rules (:attr:`Rules.SPECTRUM`): each monoisotopic row is
    asked whether the spectrum holds the lines its formula predicts, at the
    gate the sample's run asked its own rows at, or in a sample no run asked
    lines in, at the gate a run of it would ask at (:func:`_persons_line_gate`;
    ``tiering.ask_absent_line``). An absent line holds the row at candidate at
    most, never lifts one, and is the reason it lists; its isotopologue rows
    follow it. What decides whether a row is asked is the peaks the pass
    holds, never the gate, which :func:`_recorded_measurement` always sets: a
    hand assignment on a run that asked no line reads no peaks
    (``curation._persons_choice``), so it is asked none, and neither is a
    sample whose peaks the pass has none of."""
    rows = ctx.fragments.rows
    gate = ctx.line_gate
    artifacts = (
        frozenset(ctx.artifact_peak_ids)
        if ctx.recorded_artifact_peak_ids is None
        else ctx.recorded_artifact_peak_ids
    )
    mz_range = sample_inputs.measured_mz_range(ctx.sample)
    lines = (
        None
        if ctx.peaks_df is None or ctx.peaks_df.empty
        else SpectrumLines.from_peaks(ctx.peaks_df, ctx.resolution, mz_range)
    )
    ctx.lines = lines
    capped: set[str] = set()
    asked = 0
    for row in rows:
        if row.get("role") != ROLE_M0:
            continue
        if row.get("assigned_formula"):
            record_formula_structures(row)
        if lines is None:
            continue
        _, reason = ask_absent_line(
            row,
            lines,
            gate,
            resolution=ctx.resolution,
            artifact_peak_ids=artifacts,
        )
        asked += 1
        if reason is None:
            continue
        row.setdefault("provenance", {})["tier_reasons"] = [reason]
        if reason["caps"] and row.get("tier") == TIER_ASSIGNED:
            row["tier"] = TIER_CANDIDATE
            capped.add(str(row.get("peak_assignment_id")))
    for row in rows:
        owner = str(row.get("owner_peak_assignment_id") or "")
        if row.get("role") == ROLE_ISO_CHILD and owner in capped:
            if row.get("tier") == TIER_ASSIGNED:
                row["tier"] = TIER_CANDIDATE
    ctx.tiering = {
        "rules": Rules.SPECTRUM.value,
        "asked": asked,
        "capped": len(capped),
    }
    ctx.judged = judging_loop.JudgedCommits(
        rows, {}, {}, ctx.tiering, {}, ctx.fragments
    )


def _report_judging(ctx: RunContext) -> None:
    """The judging's log lines, once its rounds have settled."""
    name = ctx.sample.sample_item_name
    judged = ctx.judged
    mass_calibration = judged.mass_calibration
    cross_channel = judged.cross_channel
    tiering = ctx.tiering
    partner_gate = judged.partner_gate
    model = judged.model
    refit = mass_calibration.get("refit") or {}
    if mass_calibration["applied"]:
        trend = model.trend
        centre = (
            f"a centre following {trend.offset_mda:+.3f} mDa over m/z "
            f"{trend.mz_lo:.0f}-{trend.mz_hi:.0f}"
            if trend is not None
            else f"a constant centre ({model.trend_refused or 'no trend asked'})"
        )
        runtime.logger.info(
            f"Sample '{name}' scores and caps at its v{model.version} model, "
            f"{model.scoring_mu_ppm:+.3f} ppm, width {model.width_ppm:.3f} ppm "
            f"over anchors {dict(model.anchors)}, at {centre}"
            + (
                f"; its refit moved {refit.get('centre_moved_widths')} widths "
                f"and rescored {refit.get('rescored', 0)} rows"
                if refit.get("adopted")
                else ""
            )
            + f"; {mass_calibration['capped']} of "
            f"{mass_calibration['committed'] - mass_calibration['corroborated']} "
            "uncorroborated commits capped off calibration"
        )
    else:
        runtime.logger.info(
            f"Sample '{name}' corroborated {mass_calibration['corroborated']} of "
            f"{mass_calibration['committed']} commits, its refit anchors "
            f"{refit.get('anchors', {})}, too few to measure a mass "
            "calibration; no row is gated on one"
        )
    followed = mass_calibration["isotopologues"]
    runtime.logger.info(
        f"Sample '{name}' isotopologues: {followed['tracks']} track their "
        f"parents, {followed['in_doubt']} only within what their lines deliver "
        f"({mass_calibration['capped_in_doubt']} held at candidate for it), "
        f"{followed['untracked']} not at all "
        f"({mass_calibration['capped_untracked']} held at candidate for it)"
    )
    if partner_gate["rounds"]:
        runtime.logger.info(
            f"Sample '{name}' partner gate: {partner_gate['partnered']} "
            f"opportunistic readings stand on a partner, {partner_gate['swapped']} "
            f"turned to another reading and {partner_gate['kept']} left to the "
            f"cap, over {partner_gate['rounds']} rounds"
            + ("" if partner_gate["settled"] else " (not settled)")
            + f"; {partner_gate['contested']} weighed against another borne-out "
            f"reading, {partner_gate['contest_swapped']} taken by it, "
            f"{partner_gate['outweighed']} readings outweighed at "
            f"{partner_gate['margin']:g} times and "
            f"{partner_gate['within_margin']} within it"
        )
    runtime.logger.info(
        f"Sample '{name}' corroborates {cross_channel['corroborated']} of "
        f"{cross_channel['committed_m0']} committed readings across "
        f"{len(cross_channel['channels'])} channels; "
        f"{cross_channel['ambiguous_nitrogen'] + cross_channel['ambiguous_adduct']} "
        "read an ion another molecule explains as well "
        f"({cross_channel['ambiguous_nitrogen']} with another nitrogen count), "
        f"{cross_channel['capped']} of them capped, "
        f"{cross_channel['capped_mirror']} of those reference-list matches "
        f"({cross_channel['capped_isotopologues']} isotopologues with them); "
        f"{sum(cross_channel['settled'].values())} others settled "
        f"({cross_channel['settled']}), "
        f"{cross_channel['shown_rival_weighed']} of them the mode's own reading "
        "against a rival the sample shows short of the "
        f"{cross_channel['partner_margin']:g}-fold margin; "
        f"{ctx.same_ion_families} list matches carry other readings of their ion"
    )
    runtime.logger.info(
        f"Sample '{name}' tiers {tiering['committed_m0']} committed readings on "
        f"rule set {tiering['version']}: {tiering['capped']} capped "
        f"({tiering['capped_isotopologues']} isotopologue rows with them)"
        + (
            ", "
            + ", ".join(
                f"{count} {rule}"
                for rule, count in sorted(
                    tiering["capped_by_rule"].items(), key=lambda kv: -kv[1]
                )
            )
            if tiering["capped_by_rule"]
            else ""
        )
        + f"; {tiering['claimed']} lines read as an assigned neighbour's "
        f"isotopologue ({tiering['claimed_with_their_lines']} of their own lines "
        f"with them, {tiering['released']} released) over "
        f"{tiering['claim_rounds']} rounds"
        + (
            ", held back: "
            + ", ".join(
                f"{count} {why}" for why, count in sorted(tiering["held"].items())
            )
            if tiering["held"]
            else ""
        )
    )


# --- level ----------------------------------------------------------------------


async def level(ctx: RunContext) -> None:
    """What a reader may state of each committed row: its identification level,
    on peaky's scale and rules (``identification_level``, ``level_rules``),
    beside the tier and moving none.

    First the facts the level reads are recorded on each committed row: the
    name universe's verdict (``name_universe``, a person's choice included),
    the split's decompositions, the amine facts on a uronium run, the level
    space with each row's competitors in its calibrated window, and its
    isotope lines with the tests over them. Then each row is levelled from
    them, one file alone. The winners' 4.15 shortlists are recorded in the
    search's scope where the run measured them (:func:`elect`).
    """
    sample = ctx.sample
    rows = ctx.judged.rows
    ctx.name_universe = await name_universe.record_name_universe(rows)
    if ctx.path.rules is Rules.SPECTRUM:
        _level_persons_choice(
            rows, recorded_facts(rows, ctx.recorded, ctx.notation_by_id)
        )
        return
    search = ctx.search
    if ctx.shortlist is not None and search is not None:
        sets = ctx.tiering.get("rival_sets") or {}
        winner_confidence = {
            **ctx.shortlist[2],
            "placed": sets.get("shortlist_placed", 0),
            "ties": sets.get("shortlist_ties", 0),
        }
        search.scope[WINNER_CONFIDENCE_KEY] = winner_confidence
        runtime.logger.info(
            f"Sample '{sample.sample_item_name}' measured the shortlists of "
            f"{winner_confidence['measured']} of {winner_confidence['winners']} "
            f"untargeted winners ({winner_confidence['unreached']} past the "
            f"budget of {winner_confidence['peak_budget']}): "
            f"{winner_confidence['placed']} of {winner_confidence['formulas']} "
            f"formulas placed on their peak, {winner_confidence['ties']} winners "
            f"tied ({winner_confidence['seconds']:.1f} s)"
        )
    notation_by_id = sample_mechanisms._notation_by_id(ctx.searched_mechanisms)
    # The split's decompositions, a fact of each committed row the level
    # reads; off the loop, a dense sample's are seconds.
    await asyncio.to_thread(
        record_splits,
        rows,
        notation_by_id=notation_by_id,
        resolved=ctx.resolved_profile,
    )
    # On a uronium run, what the amine gate and the NH4 admissibility rule
    # read of each [M+NH4]+ reading, off those decompositions.
    await asyncio.to_thread(
        record_amine_facts,
        rows,
        notation_by_id=notation_by_id,
        resolved=ctx.resolved_profile,
        peaks=ctx.peaks_df,
    )
    # The level space, each committed row's competitors in its calibrated
    # window, and each row's isotope lines with peaky's tests over them: the
    # facts the level reads.
    await _record_level_space(ctx, rows, notation_by_id)
    # The level, by peaky's rules from the facts just recorded: each committed
    # row one file alone. Recorded beside the tiering record, not in it: the
    # level reads no tier. Off the event loop, as the facts above.
    ctx.levels = await asyncio.to_thread(
        apply_levels,
        rows,
        notation_by_id=notation_by_id,
        measurement_model={
            "instrument_class": ctx.instrument_class,
            "calibrated_window": ctx.window,
        },
        profile_name=getattr(ctx.resolved_profile.profile, "name", None),
        level_space=ctx.level_space,
    )
    levels = ctx.levels
    runtime.logger.info(
        f"Sample '{sample.sample_item_name}' identification levels on rule set "
        f"{levels.get('level_rules_version')} ({levels.get('scale')}): "
        + (
            ", ".join(f"{count} at {lvl}" for lvl, count in levels["levels"].items())
            or "no committed reading"
        )
        + f" ({levels.get('unlevelled', 0)} with no level)"
    )
    if ctx.name_universe is not None:
        runtime.logger.info(
            f"Sample '{sample.sample_item_name}' "
            + name_universe.describe(ctx.name_universe)
        )


async def _record_level_space(
    ctx: RunContext, rows: list[dict], notation_by_id: dict[str, str]
) -> None:
    """The level space and each committed row's competitors in its window
    (``level_competitors``); then each committed row's isotope lines over its
    sample and the one-file source's tests (``isotope_line_facts``), whose
    record joins the level space's. Off the loop, as the split: the probes
    enumerate the space around every committed peak, and every competitor's
    lines are predicted."""
    ctx.level_space = await asyncio.to_thread(
        level_competitors.record_level_space,
        rows,
        notation_by_id=notation_by_id,
        resolved=ctx.resolved_profile,
        window=ctx.window,
        listed_formulas=ctx.listed_formulas,
        instrument_type=ctx.instrument_type,
    )
    runtime.logger.info(
        f"Sample '{ctx.sample.sample_item_name}' "
        + level_competitors.describe(ctx.level_space)
    )
    record = await asyncio.to_thread(
        isotope_line_facts.record_isotope_lines,
        rows,
        spectrum=ctx.lines,
        heights=(
            ctx.peaks_df["intensity"].to_numpy() if ctx.peaks_df is not None else ()
        ),
        mz_tolerance_ppm=(
            None if ctx.scoring is None else ctx.scoring.mz_tolerance_ppm
        ),
        notation_by_id=notation_by_id,
        resolution=ctx.resolution,
        artifact_peak_ids=ctx.artifact_peak_ids,
        instrument_type=ctx.instrument_type,
        sample=str(ctx.sample.sample_item_id),
        labelled=isotope_line_facts.labelled_nitrate(ctx.resolved_profile.profile),
    )
    ctx.level_space[isotope_line_facts.RUN_RECORD] = record
    runtime.logger.info(
        f"Sample '{ctx.sample.sample_item_name}' " + isotope_line_facts.describe(record)
    )


def _level_persons_choice(rows: list[dict], run: RunFacts) -> None:
    """What the rules can state of a person's formula
    (``identification_level.hand_level``) in the run it is given to: ``NA``
    or the reagent's bucket where the run's own rows read one, 5b where a
    setter of implausible chemistry rejects it, else 5a, its competitors not
    enumerated, since no run listed them for it. Its isotopologue rows show
    its level.

    :param rows: The person's row and the rows it owns, written into.
    :param run: What the run recorded, as a re-level reads it.
    """
    by_id: dict[str, dict] = {}
    for row in rows:
        if row.get("role") != ROLE_M0 or not row.get("assigned_formula"):
            continue
        level = hand_level(row, run)
        row.setdefault("provenance", {})[IDENTIFICATION_LEVEL] = level
        row["level"] = level["level"]
        by_id[str(row.get("peak_assignment_id"))] = level
    for row in rows:
        if row.get("role") != ROLE_ISO_CHILD or not row.get("assigned_formula"):
            continue
        owner = str(row.get("owner_peak_assignment_id") or "")
        level = inherited_level(by_id.get(owner), owner)
        row.setdefault("provenance", {})[IDENTIFICATION_LEVEL] = level
        row["level"] = level["level"]


# --- ms2 ------------------------------------------------------------------------


async def ms2(ctx: RunContext) -> None:
    """Read the sample's MS2 windows over the judged ledger, on a path that
    reads them (:attr:`AssignmentPath.reads_ms2`), and record on each row a
    window holds what its fragments say of its formula and its rivals'
    (``ms2_pass.record_ms2_support``). After the level, which it moves no
    more than it moves a tier or a tie; the run records what it read
    (:attr:`RunContext.ms2`). A sample whose file records no MS2 leaves
    every row and the run's record as they were."""
    if not ctx.path.reads_ms2:
        return
    ctx.ms2 = await ms2_pass.record_ms2_support(
        ctx.sample, ctx.judged.rows, ctx.mechanism_ids
    )


# --- persist --------------------------------------------------------------------


async def persist(ctx: RunContext) -> None:
    """Keep what the stages judged where the path keeps it
    (:attr:`RunContext.keep`)."""
    ctx.result = await ctx.keep(ctx)


def ledger_rows(ctx: RunContext) -> tuple[list[dict], list[dict], list[dict]]:
    """The complete ledger the stages leave: one row per observed peak.

    What the judging left committed, the claims, the fragments, and an
    unassigned row for every other peak: an isotopologue released with the
    reading it belonged to is a peak nothing explains. Each unassigned row
    records why (:func:`explain_unassigned`), and the pass keeps how many rows
    hold each reason (:attr:`RunContext.unexplained`).

    :return: Every row, the committed ones, and the unassigned ones.
    """
    committed = ctx.judged.rows
    assigned_peak_ids = (
        ctx.claimed_peak_ids
        | ctx.fragments.peak_ids
        | {row["sample_peak_id"] for row in committed}
    )
    peaks_df = ctx.peaks_df
    left = peaks_df[~peaks_df["sample_peak_id"].isin(assigned_peak_ids)]
    records = explain_unassigned(ctx, left, {str(peak) for peak in assigned_peak_ids})
    ctx.unexplained = unexplained.summary(
        records.values(),
        bright_snr=unexplained.REFUSED_KEPT_FROM_SNR,
        channels=None if ctx.search is None else ctx.search.mechanism_id_by_notation,
    )
    unassigned = build_unassigned_assignments(
        left,
        sample_item_id=ctx.sample.sample_item_id,
        peak_assignment_run_id=ctx.run_id,
        records=records,
    )
    every = (
        ctx.reagent_rows
        + ctx.fragments.fragments
        + ctx.artifact_rows
        + committed
        + unassigned
    )
    return every, committed, unassigned


def explain_unassigned(
    ctx: RunContext, left: pd.DataFrame, kept: set[str]
) -> dict[str, dict]:
    """Why each peak the stages left without a formula has none
    (``unexplained.explain_peaks``), from what the pass knows of it: whether
    its search ran and what it found there, the peaks it could have taken,
    and the readings that stood and were taken away (:func:`taken_readings`).

    :param left: The peaks with no row of the ledger's.
    :param kept: The peaks the ledger explains.
    :return: The record by peak id.
    """
    search = ctx.search
    searched = search is not None and bool(search.mechanism_id_by_notation)
    height_limit = ctx.config.peak_intensity_threshold
    outcomes: dict[str, dict] = {}
    proposed: set[str] = set()
    eligible: frozenset[str] = frozenset()
    if search is not None:
        # The peaks it could have taken and did not, as
        # ``stage_propose._propose_by_search`` chooses them: above the height
        # limit, owned by no earlier stage, and not among its targets.
        frame = search.frame
        eligible = frozenset(
            frame.loc[
                ~frame["sample_peak_id"].isin(search.excluded)
                & (frame["intensity"] >= height_limit)
                & (frame["intensity"] > 0),
                "sample_peak_id",
            ].astype(str)
        ) - set(search.remainder["sample_peak_id"].astype(str))
        if search.matches is not None and not search.matches.empty:
            outcomes, proposed = _search_reads(search)
    return unexplained.explain_peaks(
        left,
        searched=searched,
        height_limit=height_limit,
        eligible=eligible,
        outcomes=outcomes,
        taken=taken_readings(ctx, kept, proposed),
    )


def _search_reads(search: SearchProposal) -> tuple[dict[str, dict], set[str]]:
    """What the search's rows say of each peak: the outcome on a peak it found
    no formula for, and the peaks it read a formula on.

    :return: The outcome by peak, and the peaks it read.
    """
    matches = search.matches
    positions = _resolve_peak_positions(
        search.frame, [float(mz) for mz in matches["mz"]]
    )
    peak_ids = search.frame["sample_peak_id"].astype(str).to_numpy()
    outcomes: dict[str, dict] = {}
    read: set[str] = set()
    for row, position in zip(matches.to_dict("records"), positions, strict=True):
        if position is None:
            continue
        peak_id = str(peak_ids[position])
        if row.get("formula") != UNTARGETED_NO_MATCH:
            read.add(peak_id)
            continue
        others = row.get("other_candidates")
        outcomes[peak_id] = {
            SEARCH_OUTCOME: row.get(SEARCH_OUTCOME),
            unexplained.REFUSED: (
                len([f for f in others.split(",") if f.strip()])
                if isinstance(others, str) and others
                else None
            ),
            unexplained.REFUSED_CANDIDATES: row.get(REFUSED_CANDIDATES),
        }
    return outcomes, read


def taken_readings(
    ctx: RunContext, kept: set[str], proposed: set[str] = frozenset()
) -> dict[str, str]:
    """The step that took away each reading that stood on a peak the ledger
    leaves without a formula (``unexplained.TAKEN_BY``).

    A row the judging rounds began with and did not keep was taken by them:
    by an envelope claim where it was an isotope line the claim released,
    else by another change of theirs. A reading the known set or the search
    proposed that no row the rounds began with holds was taken at the
    election.

    :param kept: The peaks the ledger explains.
    :param proposed: The peaks the search read a formula on.
    :return: The step by peak id.
    """
    taken: dict[str, str] = {}
    judging = ctx.judging
    elected = judging.rows if judging is not None else ctx.stage_a + ctx.stage_b
    if judging is not None:
        released = {
            row_id for claim in judging.claims.values() for row_id in claim.released
        }
        for row in judging.rows:
            peak_id = str(row.get("sample_peak_id"))
            if peak_id in kept or peak_id in taken:
                continue
            taken[peak_id] = (
                unexplained.TAKEN_BY_ENVELOPE_CLAIM
                if str(row.get("peak_assignment_id")) in released
                else unexplained.TAKEN_BY_JUDGING
            )
    held = {str(row.get("sample_peak_id")) for row in elected}
    for peak_id in (ctx.proposed_peak_ids | set(proposed)) - held - kept:
        taken.setdefault(peak_id, unexplained.TAKEN_BY_ELECTION)
    return taken


async def keep_search_rows(ctx: RunContext) -> tuple[list[dict], int, set[str]]:
    """The batch search keeps a sample's judged rows for the batch: every
    sample's are merged into one reading per anchor before any is written
    (``batch_untargeted.merge_search_rows``).

    Why each representative it leaves without a formula has none is kept on
    the pass (:attr:`RunContext.unexplained_peaks`, :func:`explain_unassigned`),
    for the record the search writes on an anchor it found nothing for.

    :return: The judged rows, shaped as ledger rows that will never be
        written; how many of the sample's representatives the cap left
        unsearched; and the representatives persistence alone admitted.
    """
    search = ctx.search
    if search is not None and not search.remainder.empty:
        kept = {
            str(peak)
            for peak in ctx.claimed_peak_ids
            | ctx.fragments.peak_ids
            | {row["sample_peak_id"] for row in ctx.judged.rows}
        }
        left = search.remainder[
            ~search.remainder["sample_peak_id"].astype(str).isin(kept)
        ]
        ctx.unexplained_peaks = explain_unassigned(ctx, left, kept)
    return ctx.judged.rows, ctx.unsearched, ctx.by_persistence


# --- the runner -----------------------------------------------------------------


#: Each stage's function.
STAGE_FUNCTIONS: dict[Stage, Callable[[RunContext], Awaitable[None]]] = {
    Stage.RESOLVE: resolve,
    Stage.CLAIM: claim,
    Stage.PROPOSE: propose,
    Stage.SCORE: score,
    Stage.ELECT: elect,
    Stage.REFIT: refit,
    Stage.JUDGE: judge,
    Stage.CAP: cap,
    Stage.LEVEL: level,
    Stage.MS2: ms2,
    Stage.PERSIST: persist,
}


async def run_stages(ctx: RunContext) -> RunContext:
    """Run the path's stages in order, from its start to the end.

    Every stage reads labelled ions at the purity the sample's ionization setup carries
    (``custom_elements.labelled_purity``); on the run's rules (:attr:`Rules.RUN`) every
    stage after the resolve grades in the run's context (``ResolvedProfile.graded``).
    A round (:data:`ROUND`) runs again while the cap stage leaves the judging unsettled.

    :param ctx: The pass, its inputs set; the stages fill the rest.
    :return: The same context, :attr:`RunContext.ran` naming every stage run.
    """
    stages = ctx.path.stages()
    purity = await sample_label_purity(ctx.sample.sample_item_id)
    graded, grading = ExitStack(), ctx.path.rules is Rules.RUN
    with labelled_purity(purity), open_memo(kept_measurement.envelopes_of(ctx)), graded:
        index = 0
        while index < len(stages):
            stage = stages[index]
            await STAGE_FUNCTIONS[stage](ctx)
            ctx.ran.append(stage)
            if stage is Stage.RESOLVE and grading and ctx.resolved_profile is not None:
                graded.enter_context(ctx.resolved_profile.graded())
            if stage is Stage.CAP and ctx.judged is None:
                index = stages.index(ROUND[0])
                continue
            index += 1
    return ctx


__all__ = [
    "AssignmentPath",
    "BATCH_INPUTS",
    "BATCH_SEARCH",
    "BatchInput",
    "DECOY",
    "INGEST_FOLD",
    "Measurement",
    "NEIGHBOUR_READS_AT_ONCE",
    "PATHS",
    "PERSONS_CHOICE",
    "PROPAGATION",
    "Proposal",
    "ROUND",
    "RUN",
    "Rules",
    "RunContext",
    "STAGES",
    "STAGE_FUNCTIONS",
    "SearchProposal",
    "Stage",
    "admitted_targets",
    "batch_kinds",
    "cap",
    "claim",
    "claims_after_the_known_set",
    "elect",
    "explain_unassigned",
    "judge",
    "keep_search_rows",
    "ledger_rows",
    "level",
    "ms2",
    "persist",
    "propose",
    "refit",
    "resolve",
    "run_stages",
    "score",
    "taken_readings",
]
