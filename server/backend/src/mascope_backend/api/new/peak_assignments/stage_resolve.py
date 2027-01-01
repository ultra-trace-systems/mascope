"""The stage list's first two stages: resolve the chemistry, claim the source.

:func:`resolve` reads the sample's peaks, its mechanisms, the reagent profile
and context, the secondary channels its spectrum opens and what its batch
decided about it; :func:`claim` takes the source's own peaks, the reagent's
lines and the detector's ringing, out of what any later stage may propose.

Split from ``pipeline``, which re-exports its public names, so
``from ...pipeline import resolve`` keeps working. Of the pipeline's six
modules this one imports ``run_context`` alone.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from mascope_backend.api.new.ionization.modes.versions import sample_setup
from mascope_backend.api.new.match.params import default_match_params
from mascope_backend.api.new.peak_assignments import (
    kept_measurement,
    prepasses,
    run_config,
    sample_inputs,
    sample_mechanisms,
)
from mascope_backend.api.new.peak_assignments.batch_decisions import (
    read_batch_decisions,
)
from mascope_backend.api.new.peak_assignments.environment_records import lists_read
from mascope_backend.api.new.peak_assignments.environments import (
    EnvironmentReading,
    read_batch_environments,
)
from mascope_backend.api.new.peak_assignments.profile_preview import named_context_for
from mascope_backend.api.new.peak_assignments.profiles import (
    ResolvedProfile,
    resolve_profile,
)
from mascope_backend.api.new.peak_assignments.run_context import (
    RunContext,
    batch_kinds,
    claims_after_the_known_set,
)
from mascope_backend.db import async_session
from mascope_backend.runtime import runtime
from mascope_file.name import get_instrument_type


# --- resolve --------------------------------------------------------------------


async def _resolved_chemistry(ctx: RunContext) -> ResolvedProfile:
    """The sample's profile and context (``profiles.resolve_profile``), with
    the lists its run reads.

    Resolved under the context the sample's batch or dataset names, which a
    run on `auto` takes before the profile's default (step 3.6), and the
    environments of its batch, read live: the regimes its lists are read
    under and the contexts the sample's own name (4.6). A decoy takes what
    its control recorded of both, so it searches its control's chemistry and
    reads its control's lists whatever they name now
    (`decoy.recorded_named_context`, `decoy.recorded_environments`).
    """
    sample, plan = ctx.sample, ctx.decoy_plan
    if ctx.inherits:
        named_context, environments = plan.named_context, plan.environments
    else:
        named_context = await named_context_for(sample.sample_batch_id)
        environments = await _environments_of(sample)
    resolved = resolve_profile(
        ctx.config,
        mechanism_notations=[m.ionization_mechanism for m in ctx.mechanisms],
        instrument_type=ctx.instrument_type,
        polarity=sample.polarity,
        named_context=named_context,
        environments=environments,
    )
    return replace(resolved, lists_read=await _lists_read(resolved, sample.polarity))


async def _environments_of(sample) -> EnvironmentReading:
    """What the environments of the sample's batch say, for a run of it
    (``environments.BatchEnvironments.reading``)."""
    async with async_session() as session:
        batch = await read_batch_environments(session, sample.sample_batch_id)
    return batch.reading(sample.sample_item_id)


async def _lists_read(resolved, polarity: str | None) -> tuple[dict, ...]:
    """The id and version of every list the run reads under its regimes, its
    sample's polarity and the deployment's licences, as its snapshot records
    them."""
    async with async_session() as session:
        reads = await lists_read(session, resolved.regimes, [polarity])
    return tuple(source.record() for source in reads if source.read)


async def resolve(ctx: RunContext) -> None:
    """Resolve the chemistry the pass searches and judges under.

    The sample's peaks and match parameters where the caller did not hand
    them over, its mechanisms, the reagent profile and context
    (``profiles.resolve_profile``) with the context its batch or dataset
    names, and the secondary channels its spectrum opens. A decoy that swaps
    adducts swaps them here, after the chemistry is resolved through the mode's
    own. A run records the resolution on its run before any stage after this
    one, so a run that fails still says what it would have searched. What the
    sample's batch decided about it is read here, once, with the versions of
    the stages that wrote it (:attr:`RunContext.batch`).
    """
    sample = ctx.sample
    if ctx.match_params is None:
        ctx.match_params = await default_match_params(sample.sample_item_id)
    if ctx.peaks_df is None:
        # The read opens the sample's peak list: it runs on a worker thread
        # so the event loop keeps answering every other request.
        ctx.peaks_df = await asyncio.to_thread(sample_inputs.load_sample_peaks, sample)
        await ctx.progress(0.1)
    ctx.ionization_setup = await sample_setup(sample.sample_item_id)
    ctx.mechanism_ids, ctx.mechanisms = await _mechanisms_of(
        sample, strict=ctx.strict_chemistry
    )
    ctx.instrument_type = _instrument_type(sample, strict=ctx.strict_instrument)
    plan = ctx.decoy_plan
    ctx.resolved_profile = await _resolved_chemistry(ctx)
    # -- Opportunistic channels (`sample_mechanisms._resolve_secondary_channels`).
    (
        ctx.resolved_profile,
        ctx.secondary_mechanisms,
    ) = await sample_mechanisms._resolve_secondary_channels(
        sample, ctx.resolved_profile, ctx.peaks_df
    )
    if plan is not None:
        runtime.logger.info(
            f"Run '{ctx.run_id}' is a decoy of run '{plan.control_run_id}' for "
            f"sample '{sample.sample_item_name}': {plan.decoy.arm}, scored at its "
            "control's calibration"
        )
    # The mode's own channels, read before a decoy swaps them: the reagent
    # pre-pass's ladder claim reads the source's lines through them, which are
    # the sample's whatever the arm (`prepasses._reagent_assignments`).
    ctx.own_mechanisms = sample_mechanisms._searched_mechanisms(
        ctx.mechanisms, ctx.secondary_mechanisms, ctx.resolved_profile
    )
    if plan is not None and plan.decoy.swap_adducts:
        # Swapped after the chemistry is resolved, which reads the mode's own channels:
        # the profile, the grid and the reagent are the sample's, and only the adducts
        # read through them are wrong. No secondary channel is opened beside them.
        ctx.mechanisms = list(plan.mechanisms)
        ctx.mechanism_ids = [m.ionization_mechanism_id for m in ctx.mechanisms]
        ctx.secondary_mechanisms = []
        runtime.logger.info(
            f"Decoy run '{ctx.run_id}' searches "
            + ", ".join(
                f"{own} as {wrong or 'nothing'}" for own, wrong in plan.swapped.items()
            )
        )
    # What the batch decided about the sample, read once for every stage after
    # this one: the kinds this pass's stages read (:data:`BATCH_INPUTS`), the
    # rungs against the ladders of the profile the sample resolved to.
    ctx.batch = await read_batch_decisions(
        sample,
        profile=ctx.resolved_profile.profile.name,
        kinds=batch_kinds(ctx.path, decoy=plan is not None),
    )
    if ctx.resolved_profile.unavailable_channels:
        # Once per pass, and only for a channel the sample actually shows: an
        # operator can act on this by adding the mechanism.
        runtime.logger.info(
            f"Sample '{sample.sample_item_name}' shows the fingerprint of "
            f"{', '.join(ctx.resolved_profile.unavailable_channels)}, which this "
            "deployment has no ionization mechanism for; not searched."
        )
    if ctx.run is not None:
        await run_config._record_resolved_profile(
            ctx.run_id,
            ctx.config,
            ctx.resolved_profile,
            ionization_setup=ctx.ionization_setup,
            decoy_arm=None if plan is None else plan.record(),
            batch_decisions=ctx.batch.record(),
        )
    # The mechanisms a sample's channels are searched and read through: Stage A
    # reads the reference lists through them, the search enumerates through
    # them, and the passes after both read them.
    ctx.searched_mechanisms = sample_mechanisms._searched_mechanisms(
        ctx.mechanisms, ctx.secondary_mechanisms, ctx.resolved_profile
    )
    # The file's resolving power, read once: what one peak of the file holds
    # for every pass that predicts an isotope line - the reagent pre-pass, the
    # envelope match, the mass gate and the tiering pass.
    ctx.resolution = await kept_measurement.kept_resolution(ctx)


async def _mechanisms_of(sample, *, strict: bool) -> tuple[list[str], list]:
    """The sample's mode's mechanisms (``sample_mechanisms.fetch_sample_mechanisms``).

    A sample bound under no ionization mode has none to read, and the read
    fails on it. A path whose rules read the spectrum alone reads such a
    sample as declaring no mechanism instead of failing.
    """
    try:
        return await sample_mechanisms.fetch_sample_mechanisms(sample)
    except AttributeError:
        if strict:
            raise
        return [], []


def _instrument_type(sample, *, strict: bool) -> str | None:
    """The sample's instrument class, read off its file name.

    The parse raises for a sample that keeps no data file and whose name does
    not say. A path with nobody to report a failure to reads None instead and
    stands down where it needs one, as the ingest fold always has.
    """
    if strict:
        return get_instrument_type(sample.filename)
    try:
        return get_instrument_type(sample.filename)
    except ValueError:
        return None


# --- claim ----------------------------------------------------------------------


async def claim(ctx: RunContext) -> None:
    """Claim the source's peaks before any stage that proposes.

    The reagent pre-pass (``prepasses._reagent_assignments``): the source's own
    cluster ions are the brightest peaks of the spectrum and none of them is
    sample chemistry, so they are claimed here and taken out of what any later
    stage may propose. Ordering is the whole mechanism: nothing downstream is
    offered the peak, so nothing can overwrite it. The library ions the
    sample's batch decided present (step 4.2h), and the rungs its water
    ladder passed in the sample's acquisition segment (step 4.2j), are
    matched on the batch's word where the file's own claim does not take
    them. A run claims them after the known set and the search, where the
    batch claim's keep rules can read what they read (:func:`elect`,
    MAS-1089); a path with no known set claims them here, each row naming
    the decision.

    Then the artifact pre-pass on the same footing: ringing around a very
    intense centroid is the detector's answer to a neighbour, not a species.
    """
    sample = ctx.sample
    (
        ctx.reagent_rows,
        ctx.reagent_peak_ids,
        ctx.reagent_offset,
        found,
    ) = prepasses._reagent_assignments(
        ctx.peaks_df,
        ctx.resolved_profile,
        sample.sample_item_id,
        ctx.run_id,
        resolution=ctx.resolution,
        own_mechanisms=ctx.own_mechanisms,
        sample_name=sample.sample_item_name,
        batch_species=ctx.batch.source_ions(),
    )
    if claims_after_the_known_set(ctx.path):
        ctx.batch_source = found
    else:
        prepasses.take_batch_source(ctx, found)
    if ctx.reagent_rows:
        runtime.logger.info(
            f"Reagent pre-pass claimed {len(ctx.reagent_rows)} of "
            f"{len(ctx.peaks_df)} peaks of sample '{sample.sample_item_name}' "
            f"for profile '{ctx.resolved_profile.profile.name}'"
        )
    ctx.artifact_rows, ctx.artifact_peak_ids = prepasses._artifact_assignments(
        ctx.peaks_df,
        ctx.instrument_type,
        sample.sample_item_id,
        ctx.run_id,
        claimed_peak_ids=ctx.reagent_peak_ids,
    )
    if ctx.artifact_rows:
        runtime.logger.info(
            f"Artifact pre-pass claimed {len(ctx.artifact_rows)} of "
            f"{len(ctx.peaks_df)} peaks of sample '{sample.sample_item_name}' "
            "as instrument ringing"
        )
