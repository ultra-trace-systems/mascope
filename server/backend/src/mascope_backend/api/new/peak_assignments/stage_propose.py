"""The stage list's propose stage: what a path proposes for each peak.

The known set (:func:`_propose_known_set`), the formula search over the
peaks it left or over the batch's representatives
(:func:`_propose_by_search`, :func:`_propose_on_representatives`), and the
readings a caller gives (:func:`_propose_given`), each as the path's
``Proposal`` asks (:func:`propose`); beside them, the reads
they share: the lists, the given readings' channels, the recorded measurement
and the line gate a person's choice is judged by.

Split from ``pipeline``, which re-exports its public names, so
``from ...pipeline import propose`` keeps working. Of the pipeline's six
modules this one imports ``run_context`` and ``stage_a_reads``.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace

import pandas as pd

from mascope_backend.api.new.peak_assignments import (
    judging_loop,
    kept_measurement,
    model_readers,
    sample_inputs,
    sample_mechanisms,
)
from mascope_backend.api.new.peak_assignments.config import MAX_UNTARGETED_PEAKS_CEILING
from mascope_backend.api.new.peak_assignments.engine import (
    LIST_PRIOR_WEIGHT,
    list_readings,
    listed_formula_identities,
    listed_ions,
    pattern_scoring_for,
    scoring_snapshot,
    settle_list_election,
    untargeted_targets,
)
from mascope_backend.api.new.peak_assignments.mass_gate import BELOW_ASSIGNABILITY_Z
from mascope_backend.api.new.peak_assignments.profiles import with_fitted_window
from mascope_backend.api.new.peak_assignments.row_terms import TIERING_KEY
from mascope_backend.api.new.peak_assignments.run_context import (
    Proposal,
    Rules,
    RunContext,
    SearchProposal,
)
from mascope_backend.api.new.peak_assignments.stage_a_pass import spare_listed_neutrals
from mascope_backend.api.new.peak_assignments.stage_a_reads import (
    _stage_a_assignments,
    admitted_targets,
)
from mascope_backend.api.new.peak_assignments.tiering import LineGate
from mascope_backend.runtime import runtime
from mascope_tools.composition.finder import assign_compositions
from mascope_tools.composition.measurement_model import MeasurementModel


# --- propose --------------------------------------------------------------------


async def propose(ctx: RunContext) -> None:
    """Propose the readings the path proposes (:class:`Proposal`).

    The known set, then the search where the config asks for it: what the
    search enumerates is what the known set left, and the measurement it ranks
    at is the one the known set's lines fitted. Beside the known set, each
    listed compound the sample's batch decided present is proposed for its
    peak (:attr:`RunContext.decided`).
    """
    proposal = ctx.path.proposal
    if proposal in (Proposal.KNOWN_AND_SEARCH, Proposal.KNOWN):
        await _propose_known_set(ctx)
        # Beside the known set: each listed compound the batch decided present,
        # for its peak, which the elect stage elects as the batch's own claim
        # takes a member (``batch_decisions.elect_listed``).
        ctx.decided = dict(ctx.batch.listed)
    if proposal is Proposal.KNOWN_AND_SEARCH and ctx.config.run_untargeted:
        await _propose_by_search(ctx)
    if proposal is Proposal.SEARCH:
        await _propose_on_representatives(ctx)
    if proposal in (Proposal.GIVEN, Proposal.PERSONS_FORMULA):
        await _propose_given(ctx)


async def _propose_known_set(ctx: RunContext) -> None:
    """Stage A: the known composition set, matched, scored and arbitrated.

    The curated target library plus (when loaded) the reference mirror
    (``stage_a_reads._stage_a_assignments``), whose lines fit the measurement every
    later stage scores at: the width, the offset and the line-share
    tolerance. A decoy scores at its control's instead.
    """
    sample = ctx.sample
    plan = ctx.decoy_plan if ctx.inherits else None
    (
        ctx.stage_a,
        ctx.confidence_calibration,
        ctx.mass_accuracy,
        ctx.envelope,
        ctx.listed_formulas,
        ctx.stage_a_scored,
        ctx.confidence_curve,
        ctx.stage_a_absent,
    ) = await _stage_a_assignments(
        sample,
        ctx.config,
        ctx.match_params,
        ctx.mechanism_ids,
        ctx.searched_mechanisms,
        ctx.run_id,
        excluded_peak_ids=ctx.claimed_peak_ids,
        fallback_sigma_ppm=ctx.resolved_profile.fallback_sigma_ppm,
        known_window=ctx.resolved_profile.context.known_window,
        reagent_offset=ctx.reagent_offset,
        ionization_setup=ctx.ionization_setup,
        reagent_profile=ctx.resolved_profile.profile.name,
        inherited_model=None if plan is None else plan.model,
        inherited_envelope=None if plan is None else plan.envelope,
        resolution=ctx.resolution,
        regimes=ctx.resolved_profile.regimes,
    )
    runtime.logger.info(
        f"Stage A assigned {len(ctx.stage_a)} of {len(ctx.peaks_df)} peaks from "
        "the known target library"
    )
    spare_listed_neutrals(ctx.stage_a_scored, ctx.stage_a_absent)
    envelope = ctx.envelope
    if envelope.inherited is not None:
        runtime.logger.info(
            f"Sample '{sample.sample_item_name}' reads an isotope line's share at "
            f"its control run's {envelope.fit.form} tolerance, level "
            f"{envelope.fit.level}"
        )
    else:
        runtime.logger.info(
            f"Sample '{sample.sample_item_name}' reads an isotope line's share at "
            f"the {envelope.fit.form} tolerance, level {envelope.fit.level}, over "
            f"{envelope.fit.lines.lines} of its committed lines "
            f"({envelope.fit.lines.absent} predicted lines absent)"
            + (
                f", pooled over {envelope.fit.pooled_files} files"
                if envelope.fit.pooled_files
                else ""
            )
        )
    await ctx.progress(0.4)
    # The run's measurement model at its first named point (v1): Stage A's
    # fit on the target library's lines, with the class's width and the reagent
    # lines' centre where they stand in, and the line-share tolerance fitted on
    # Stage A's envelopes. A decoy's is its control's, unchanged.
    ctx.model = (
        plan.model
        if plan is not None
        else MeasurementModel.v1(
            ctx.mass_accuracy,
            ctx.resolved_profile.fallback_sigma_ppm,
            envelope.tolerance,
            envelope.record(),
        )
    )
    _read_at_model(ctx)


def _read_at_model(ctx: RunContext) -> None:
    """Resolve what the search ranks at from the model: how this sample's
    envelopes are predicted and matched (``engine.pattern_scoring_for``), and
    on a TOF the window it searches. Resolved before the search because the
    judging reads it whether or not the search ran: a pass of the known set
    alone still has committed rows whose peaks a neighbour's envelope may
    already predict. On a TOF the window is bounded by the model (step 3.6):
    a candidate further from the sample's centre than the mass gate's floor
    is one it would hold below assignability whatever its fit, so it is no
    candidate to search for."""
    ctx.scoring = pattern_scoring_for(ctx.match_params, ctx.model, ctx.resolution)
    ctx.resolved_profile = with_fitted_window(
        ctx.resolved_profile,
        model=ctx.model,
        sigmas=BELOW_ASSIGNABILITY_Z,
        instrument_type=ctx.instrument_type,
    )


async def _propose_by_search(ctx: RunContext) -> None:
    """The untargeted search over the peaks the known set left.

    The claim stage's peaks and the known set's are out of it from the start,
    so it never searches them: a reagent cluster has an ordinary elemental
    composition and the search would fit a neutral to it happily. Every
    monoisotopic peak a list read is put to the search too; there the list's
    reading is one candidate beside the grid's (``engine.settle_list_election``).
    A chlorine or bromine reading is then proposed from its twin line
    (``judging_loop._reread_halogen_twins``).
    """
    sample = ctx.sample
    config = ctx.config
    peaks_df = ctx.peaks_df
    assigned_peak_ids = set(ctx.claimed_peak_ids)
    assigned_peak_ids.update(row["sample_peak_id"] for row in ctx.stage_a)
    eligible_df = peaks_df[
        ~peaks_df["sample_peak_id"].isin(assigned_peak_ids)
        & (peaks_df["intensity"] >= config.peak_intensity_threshold)
        & (peaks_df["intensity"] > 0)
    ]
    remainder_df, search_scope = untargeted_targets(
        eligible_df, config.max_untargeted_peaks, MAX_UNTARGETED_PEAKS_CEILING
    )
    remainder_df = remainder_df.sort_values("mz")
    if search_scope["limited"]:
        # A peak nobody searched is not a peak nobody could explain, and only
        # the run can say which of the two a blank row is.
        runtime.logger.info(
            f"Untargeted stage for sample '{sample.sample_item_name}' searches "
            f"{search_scope['searched_peaks']} of {search_scope['eligible_peaks']} "
            "unexplained peaks"
            + (
                f"; the rest are past the {search_scope['ceiling']}-peak ceiling"
                if search_scope["at_ceiling"]
                else ""
            )
        )
    notations, mechanism_id_by_notation = (
        sample_mechanisms._untargeted_ionization_notations(ctx.searched_mechanisms)
    )
    # One positionally-indexed frame feeds both the search and the join back.
    # The finder returns rows in the order it was given them, so position - not
    # float m/z equality - is what maps a result to the peak it came from.
    search_peaks_df = peaks_df.reset_index(drop=True)
    search = ctx.search = SearchProposal(
        remainder=remainder_df,
        frame=search_peaks_df,
        columns=[
            column
            for column in sample_inputs.SEARCH_PEAK_COLUMNS
            if column in search_peaks_df
        ],
        mechanism_id_by_notation=mechanism_id_by_notation,
        scope=search_scope,
        excluded=assigned_peak_ids,
    )
    # Every monoisotopic peak a list read is put to the search too. There the list's
    # reading is one candidate beside the grid's, and a rival takes the peak only where
    # its evidence beats the reading's by the list's prior (engine.LIST_PRIOR_WEIGHT);
    # where none does, the grid's rivals are counted into the reading's density.
    readings = (
        list_readings(
            ctx.stage_a,
            search_peaks_df,
            sample_mechanisms._notation_by_id(ctx.searched_mechanisms),
        )
        if notations
        else {}
    )
    if not notations or (remainder_df.empty and not readings):
        skip_reason = (
            "no polarity-compatible ionization mechanisms"
            if not notations
            else "no eligible unassigned peaks and no list hits"
        )
        runtime.logger.info(f"Skipping untargeted stage: {skip_reason}")
        return
    resolved_profile = ctx.resolved_profile
    search_config = ctx.resolved_profile.search_config(notations)
    secondary = sorted(resolved_profile.minor_channels)
    runtime.logger.info(
        f"Untargeted stage for sample '{sample.sample_item_name}' searches profile "
        f"'{resolved_profile.profile.name}' / context "
        f"'{resolved_profile.context.name}': {search_config.element_count_ranges} "
        f"at {search_config.mass_range_ppm} ppm"
        + (f"; secondary channels {', '.join(secondary)}" if secondary else "")
    )
    # Stage B opts into the Senior/RDBE feasibility cut: the peak-centric
    # engine wants chemically impossible formulas gone before arbitration. The
    # resolved context's ratio windows ride along with it.
    heuristics_config = resolved_profile.heuristics_config()
    # The whole spectrum is the context, the remainder and the list peaks are
    # what is enumerated. An isotope envelope is scored against every peak the
    # frame holds, so an isotopologue is found wherever it sits - below the
    # stage's intensity threshold, past its cap, or on a peak another pass
    # already owns - instead of only inside the searched set. The noise
    # estimate rides along when the file has one, and so do the scan counts.
    frame = search_peaks_df[search.columns]
    scoring = ctx.scoring
    model = ctx.model
    search.snapshot = scoring_snapshot(scoring, frame)
    runtime.logger.info(
        f"Untargeted stage for sample '{sample.sample_item_name}' ranks at the "
        f"v{model.version} model, {scoring.sigma_ppm:.3f} ppm "
        f"({model.sigma_source}, anchors {dict(model.anchors)}), "
        f"offset {scoring.mu_ppm:+.3f} ppm ({model.mu_source})"
    )
    search.started = time.perf_counter()
    # assign_compositions is synchronous and CPU-bound: it runs on a worker
    # thread so the event loop keeps answering every other request.
    matches_df, _ = await asyncio.to_thread(
        assign_compositions,
        frame,
        search_config,
        heuristics_config,
        targets=remainder_df["mz"].tolist()
        + [reading.mz for reading in readings.values()],
        scoring=scoring,
        known={reading.mz: reading for reading in readings.values()},
        known_prior=LIST_PRIOR_WEIGHT,
        # A radical is never held at assigned, so it is no plausible rival to a
        # list's reading (the plan owner's answer).
        closed_shell_rivals=True,
    )
    election = search.election = settle_list_election(ctx.stage_a, matches_df, readings)
    ctx.stage_a = election.stage_a
    search_scope["list_hits"] = election.summary
    # -- A chlorine or bromine reading, proposed from its twin line rather than from an
    # opened grid (step 3.6): a searched peak whose 37Cl or 81Br twin sits unexplained
    # at the exact offset is searched again over carbon, hydrogen, oxygen and that
    # halogen, and the reading replaces the peak's where it passes every gate.
    search.matches, search.twin_records = await judging_loop._reread_halogen_twins(
        election.matches,
        frame,
        resolved_profile=resolved_profile,
        listed_formulas=ctx.listed_formulas,
        searched_mzs=remainder_df["mz"],
        claimed_mzs=search_peaks_df.loc[
            search_peaks_df["sample_peak_id"].isin(
                assigned_peak_ids - election.released
            ),
            "mz",
        ],
        search_config=search_config,
        heuristics=heuristics_config,
        scoring=scoring,
        candidate_threshold=config.candidate_threshold,
        search_scope=search_scope,
        sample_name=sample.sample_item_name,
    )
    search.ran = True


async def _propose_on_representatives(ctx: RunContext) -> None:
    """The batch's untargeted search over one sample's representative peaks,
    in the context of its whole spectrum (``batch_untargeted``).

    The frame is the sample's peaks at or above the config's intensity floor,
    and the persistent anchors' representatives under it: a peak the search
    enumerates is one of the peaks it reads (``admitted_targets``). A peak the
    claim stage took is no target, nor is one the batch ledger explains
    (``explained_peak_ids``), as a run's search never searches a peak its
    claims or its Stage A took.

    It ranks at the measurement the sample's latest run recorded
    (:func:`_recorded_measurement`), since no Stage A runs here. The lists a
    run of the sample reads are read for their formulas alone, never matched:
    they corroborate a reading through a secondary channel, tell the partner
    gate what they name, and can open a halogen to the twin re-read, as in a
    run. That re-read follows the search, with a peak unexplained where neither
    the claim stage nor the batch ledger explains it (``explained_peak_ids``):
    the batch's frame, as a run's is its Stage A and its pre-passes.
    """

    sample = ctx.sample
    config = ctx.config
    peaks_df = ctx.peaks_df
    frame = (
        peaks_df[
            (peaks_df["intensity"] > 0)
            & (
                (peaks_df["intensity"] >= config.peak_intensity_threshold)
                | peaks_df["sample_peak_id"].isin(ctx.persistent_peak_ids)
            )
        ]
        .sort_values("mz")
        .reset_index(drop=True)
    )
    targets, scope, by_persistence = admitted_targets(
        frame,
        set(ctx.targets) - ctx.claimed_peak_ids - ctx.explained_peak_ids,
        set(ctx.persistent_peak_ids),
        peak_intensity_threshold=config.peak_intensity_threshold,
        max_untargeted_peaks=config.max_untargeted_peaks,
        ceiling=MAX_UNTARGETED_PEAKS_CEILING,
    )
    ctx.unsearched = scope["eligible_peaks"] - scope["searched_peaks"]
    notations, mechanism_id_by_notation = (
        sample_mechanisms._untargeted_ionization_notations(ctx.searched_mechanisms)
    )
    search = ctx.search = SearchProposal(
        remainder=targets,
        frame=frame,
        columns=[
            column for column in sample_inputs.SEARCH_PEAK_COLUMNS if column in frame
        ],
        mechanism_id_by_notation=mechanism_id_by_notation,
        scope=scope,
        excluded=ctx.claimed_peak_ids | set(ctx.explained_peak_ids),
    )
    await _recorded_measurement(ctx)
    if targets.empty:
        ctx.by_persistence = by_persistence
        return
    if scope["limited"]:
        runtime.logger.info(
            f"Batch untargeted search on sample '{sample.sample_item_name}' "
            f"searches {scope['searched_peaks']} of {scope['eligible_peaks']} "
            "representative peaks"
        )
    if not notations:
        # The mode's own mechanisms decide whether there is anything to search
        # at all (`sample_mechanisms._searched_mechanisms`).
        runtime.logger.info(
            f"Untargeted batch search skips sample '{sample.sample_item_name}': "
            "no polarity-compatible ionization mechanisms."
        )
        return
    ctx.by_persistence = by_persistence
    resolved_profile = ctx.resolved_profile
    known = await _listed_known(ctx, ctx.searched_mechanisms)
    ctx.listed_formulas = listed_formula_identities(known)
    spare_listed_neutrals(known)
    search_config = resolved_profile.search_config(notations)
    heuristics_config = resolved_profile.heuristics_config()
    runtime.logger.info(
        f"Untargeted batch search of sample '{sample.sample_item_name}' searches "
        f"profile '{resolved_profile.profile.name}' / context "
        f"'{resolved_profile.context.name}': {resolved_profile.element_ranges} "
        f"at {resolved_profile.mz_precision_ppm} ppm"
    )
    scored_frame = frame[search.columns]
    search.started = time.perf_counter()
    matches_df, _ = await asyncio.to_thread(
        assign_compositions,
        scored_frame,
        search_config,
        heuristics_config,
        targets=targets["mz"].tolist(),
        scoring=ctx.scoring,
    )
    search.matches, search.twin_records = await judging_loop._reread_halogen_twins(
        matches_df,
        scored_frame,
        resolved_profile=resolved_profile,
        listed_formulas=ctx.listed_formulas,
        searched_mzs=targets["mz"],
        claimed_mzs=frame.loc[frame["sample_peak_id"].isin(search.excluded), "mz"],
        search_config=search_config,
        heuristics=heuristics_config,
        scoring=ctx.scoring,
        candidate_threshold=config.candidate_threshold,
        search_scope=scope,
        sample_name=sample.sample_item_name,
    )
    search.ran = True


async def _propose_given(ctx: RunContext) -> None:
    """One given formula per member: the reading the batch decided for each of
    its anchors this sample holds a member of (:attr:`RunContext.given`), each
    one an ion to measure through its mechanism.

    A batch decision is proposed to a sample as a list proposes its formula to
    a peak: the score stage measures it on the sample's own peaks, and the
    elect stage elects one reading per peak as Stage A elects a list's. It is
    measured at the sample's recorded measurement
    (:func:`_recorded_measurement`).

    Under a run's rules each reading is then judged as the row a run of the
    sample makes of it (:func:`_read_as_a_run_reads`), so the lists a run of
    the sample reads are read here, as the batch search reads them, never
    matched: for the ions they hold, whose readings a run commits as a list's
    rows, and for the neutrals they name, which corroborate a reading through
    a secondary channel. A person's choice reads none: its rules are the
    spectrum's.

    A given reading through a secondary channel the sample did not open is
    judged as a run of the sample that opened it judges it (MAS-1039,
    :attr:`RunContext.judged_mechanisms`).
    """
    ctx.seeds = {
        (annotation.formula, annotation.ionization_mechanism_id)
        for annotation in ctx.given.values()
        if annotation.formula and annotation.ionization_mechanism_id
    }
    await _recorded_measurement(ctx)
    if ctx.path.rules is Rules.RUN:
        _open_given_channels(ctx)
        ctx.listed_formulas, ctx.listed_ions = await kept_measurement.kept_lists(
            ctx, lambda: _read_lists(ctx)
        )
        spare_listed_neutrals(ctx.listed_ions)


async def _read_lists(ctx: RunContext) -> tuple[frozenset[str], dict]:
    """The neutrals the sample's lists name and the ions they hold, read as
    a run reads its known set (:func:`_propose_given`)."""
    known = await _listed_known(ctx, ctx.judged_mechanisms)
    return listed_formula_identities(known), listed_ions(known)


async def _listed_known(ctx: RunContext, mechanisms) -> pd.DataFrame:
    """The known set a run of the sample reads, through ``mechanisms``, for
    what it lists alone: its ions, not their lines, since nothing here
    matches them (``sample_inputs._fetch_known_isotopes``)."""
    return await sample_inputs._fetch_known_isotopes(
        ctx.sample,
        ctx.match_params.isotope_abundance_threshold,
        ctx.mechanism_ids,
        mechanisms,
        known_window=ctx.resolved_profile.context.known_window,
        resolution=ctx.resolution,
        lines=False,
        regimes=ctx.resolved_profile.regimes,
    )


def _open_given_channels(ctx: RunContext) -> None:
    """Read the given readings' unopened secondary channels as opened ones
    (``sample_mechanisms.given_secondary_channels``): the hold, the partner
    gate and the lists then read a reading through one as a run that opened
    it reads it (:attr:`RunContext.judged_mechanisms`)."""
    channels = sample_mechanisms.given_secondary_channels(
        [mechanism_id for _, mechanism_id in ctx.seeds],
        ctx.searched_mechanisms,
        ctx.secondary_mechanisms,
        ctx.resolved_profile,
    )
    if not channels:
        return
    ctx.resolved_profile = replace(ctx.resolved_profile, given_channels=channels)
    runtime.logger.info(
        f"Sample '{ctx.sample.sample_item_name}' reads batch decisions through "
        f"{', '.join(channels)}, which its spectrum did not open: judged as "
        "an opened channel's readings"
    )


async def _recorded_measurement(ctx: RunContext) -> None:
    """The measurement a path with no Stage A of its own scores and judges at:
    the model the sample's latest run recorded (:attr:`Measurement.RECORDED`),
    read with the rest of that run's config in one query
    (``model_readers.recorded_measurement``), so the width, the centre and the
    line-share tolerance come from one run even where another completes
    mid-search. The caps judge at the same model, as a decoy's judge at its
    control's. A sample no run recorded one for is read at the class's width
    and the reagent lines the claim stage read, taken only beyond it, as a run
    whose library fitted nothing is; its refit stage then refits that model on
    what the path committed and the source's own lines, as a run's does. A
    TOF's window is bounded by the model, as a run's own search is by its v1
    (step 3.6).
    """
    recorded, ctx.model, ctx.model_recorded = await model_readers.recorded_measurement(
        ctx.sample,
        ctx.config,
        recorded=ctx.recorded,
        peaks_df=ctx.peaks_df,
        resolved_profile=ctx.resolved_profile,
        reagent_offset=ctx.reagent_offset,
    )
    _read_at_model(ctx)
    ctx.line_gate = _persons_line_gate(ctx, recorded)


def _persons_line_gate(ctx: RunContext, recorded: dict | None) -> LineGate:
    """The gate a person's choice is asked its lines at (:func:`_cap_by_the_spectrum`).

    The one the sample's run asked its own rows' lines at, where it recorded
    one. In a sample no run asked lines in - one the ingest folded straight
    into the batch ledger, or whose run was tiered before rule set 11 - the
    gate a run of the sample would ask at: the measurement it is scored at,
    that is its match window, envelope floor and line-share tolerance, and its
    instrument class (``tiering.LineGate.at``), as a propagated reading of
    that sample is asked. So the batch's *Use this* asks its lines in every
    sample. So every path that reads its recorded measurement has a gate. A
    hand assignment on a run that asked no line is still asked none, not for
    want of a gate: it reads no peaks there (``curation._persons_choice``).
    """
    gate = LineGate.from_record((recorded or {}).get(TIERING_KEY))
    if gate is not None:
        return gate
    return LineGate.at(
        mz_tolerance_ppm=ctx.scoring.mz_tolerance_ppm,
        abundance_floor=ctx.scoring.abundance_floor,
        envelope_tolerance=ctx.model.envelope_tolerance,
        instrument_type=ctx.instrument_type,
    )
