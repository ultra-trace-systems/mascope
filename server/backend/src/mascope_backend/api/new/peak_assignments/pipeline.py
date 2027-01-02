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

from mascope_backend.api.new.cheminfo.utils import to_custom_element_format
from mascope_backend.api.new.ionization.modes.versions import sample_label_purity
from mascope_backend.api.new.peak_assignments import (
    batch_lines,
    given_rivals,
    judging_loop,
    kept_measurement,
    ms2_pass,
    name_universe,
    prepasses,
    rival_set,
    sample_inputs,
    sample_mechanisms,
)
from mascope_backend.api.new.peak_assignments.alternatives_scoring import (
    WINNER_CONFIDENCE_KEY,
)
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
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    record_formula_structures,
)
from mascope_backend.api.new.peak_assignments.reagent_pass import fragment_ladders_for
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_ISO_CHILD, ROLE_M0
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
from mascope_backend.api.new.peak_assignments.untargeted_rows import untargeted_seeds
from mascope_backend.runtime import runtime
from mascope_tools.composition import fine_structure_memo
from mascope_tools.composition.custom_elements import labelled_purity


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
    # The calibrated window the level will read, a fact of the settled
    # ledger: on the anchors the last round's refit took, at the contract's
    # minimum (``calibrated_window``). Nothing reads it yet.
    ctx.window = record_sample_window(
        ctx.judged.rows,
        ctx.reagent_rows,
        ctx.source_line_cap,
        ctx.instrument_type,
    )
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
    """What a reader may state of each committed row: its identification level
    (step 5.8), beside the tier and moving none.

    It reads the rival set each row carries, measured at the model the rows
    were capped at (``rival_set.measure_rival_sets``), the winners' 4.15
    shortlists among it where the run measured them (:func:`elect`). The run
    records what that pass did.

    Before it, every committed formula records the name universe's verdict,
    which the level does not read yet (``name_universe``), a person's choice
    included.
    """
    sample = ctx.sample
    rows = ctx.judged.rows
    ctx.name_universe = await name_universe.record_name_universe(rows)
    if ctx.path.rules is Rules.SPECTRUM:
        _level_persons_choice(rows)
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
    # The split's decompositions, a fact of each committed row that nothing
    # reads yet (MAS-1634 will); off the loop, a dense sample's are seconds.
    await asyncio.to_thread(
        record_splits,
        rows,
        notation_by_id=notation_by_id,
        resolved=ctx.resolved_profile,
    )
    # Recorded beside the tiering record, whose absent-line gate the rivals'
    # lines are asked at, and not in it: the level reads no tier.
    # Off the event loop, as the tiering pass that asks a row's own lines.
    ctx.levels = await asyncio.to_thread(
        apply_levels,
        rows,
        notation_by_id=notation_by_id,
        instrument_type=ctx.instrument_type,
        context=ctx.resolved_profile.context,
        lines=ctx.lines,
        tiering=ctx.tiering,
        resolution=ctx.resolution,
        profile=ctx.resolved_profile.profile,
    )
    levels = ctx.levels
    runtime.logger.info(
        f"Sample '{sample.sample_item_name}' identification levels on rule set "
        f"{levels['level_rules_version']}: "
        + (
            ", ".join(f"{count} at {lvl}" for lvl, count in levels["levels"].items())
            or "no committed reading"
        )
        + f" ({levels['rivals_not_measured']} with no measured shortlist)"
    )
    if ctx.name_universe is not None:
        runtime.logger.info(
            f"Sample '{sample.sample_item_name}' "
            + name_universe.describe(ctx.name_universe)
        )


def _level_persons_choice(rows: list[dict]) -> None:
    """What the mapping can state of a person's formula
    (``identification_level.hand_level``): refuted where a line it predicts is
    absent, else its rivals not measured, since no shortlist of a run was
    competed against it. Its isotopologue rows show its level."""
    by_id: dict[str, dict] = {}
    for row in rows:
        if row.get("role") != ROLE_M0 or not row.get("assigned_formula"):
            continue
        level = hand_level(row)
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
    reading it belonged to is a peak nothing explains.

    :return: Every row, the committed ones, and the unassigned ones.
    """
    committed = ctx.judged.rows
    assigned_peak_ids = (
        ctx.claimed_peak_ids
        | ctx.fragments.peak_ids
        | {row["sample_peak_id"] for row in committed}
    )
    peaks_df = ctx.peaks_df
    unassigned = build_unassigned_assignments(
        peaks_df[~peaks_df["sample_peak_id"].isin(assigned_peak_ids)],
        sample_item_id=ctx.sample.sample_item_id,
        peak_assignment_run_id=ctx.run_id,
    )
    every = (
        ctx.reagent_rows
        + ctx.fragments.fragments
        + ctx.artifact_rows
        + committed
        + unassigned
    )
    return every, committed, unassigned


async def keep_search_rows(ctx: RunContext) -> tuple[list[dict], int, set[str]]:
    """The batch search keeps a sample's judged rows for the batch: every
    sample's are merged into one reading per anchor before any is written
    (``batch_untargeted.merge_search_rows``).

    :return: The judged rows, shaped as ledger rows that will never be
        written; how many of the sample's representatives the cap left
        unsearched; and the representatives persistence alone admitted.
    """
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
    envelopes = open_memo(kept_measurement.envelopes_of(ctx))
    fine = fine_structure_memo.open_memo(kept_measurement.fine_structures_of(ctx))
    with labelled_purity(purity), envelopes, fine, graded:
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
]
