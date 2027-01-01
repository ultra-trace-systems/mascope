"""What a run would search under, read before the run is launched.

A run resolves its chemistry when it starts (``profiles.resolve_profile``) and
records the answer on itself. A launcher that offers ``auto`` has to say what
``auto`` will mean before anything starts, and a batch launcher has to say it
for every sample the search may reach. The resolution reads a sample's
ionization mode, polarity and instrument class, the context its batch and
dataset name, and the environments of its batch (``environments``), so the
preview asks for those alone: a fixed number of queries whatever the number of
samples, since samples sharing all of them resolve alike and one batch names
one context.

Beside the resolutions, the preview says what the environments of the batch
make of the reference lists (:func:`environment_preview`): the environments
with their sample counts, the regimes, every active list and whether it will
be read, and whether the batch is stale, its samples' environments now not
those their latest runs recorded (decision 15 of
``docs/dev/sample_filters_and_metadata.md``). A mixed batch is shown, not
refused.
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select

from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.new.peak_assignments.config import (
    IN_APP_ENGINE,
    PeakAssignmentConfig,
)
from mascope_backend.api.new.peak_assignments.environments import (
    BatchEnvironments,
    EnvironmentReading,
    read_batch_environments,
    stale_samples,
)
from mascope_backend.api.new.peak_assignments.profiles import (
    RESOLVED_PROFILE_KEY,
    NamedContext,
    SampleChemistry,
    preview_resolutions,
)
from mascope_backend.db import (
    Dataset,
    IonizationMechanism,
    IonizationMode,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
    async_session,
)
from mascope_reference import sources_read


async def named_context_for(sample_batch_id: str | None, session=None) -> NamedContext:
    """The chemistry context a batch and its dataset name (step 3.6).

    One read for both, since a run on ``auto`` takes the batch's before the
    dataset's and records what each named.

    :param sample_batch_id: The batch a sample belongs to; None names nothing.
    :param session: An open session to read in; None opens one.
    :return: What the two name; empty where the batch does not exist.
    """
    if sample_batch_id is None:
        return NamedContext()
    statement = (
        select(SampleBatch.chemistry_context, Dataset.chemistry_context)
        .join(Dataset, Dataset.dataset_id == SampleBatch.dataset_id)
        .where(SampleBatch.sample_batch_id == sample_batch_id)
    )
    if session is None:
        async with async_session() as own:
            found = (await own.execute(statement)).first()
    else:
        found = (await session.execute(statement)).first()
    if found is None:
        return NamedContext()
    return NamedContext(batch=found[0], dataset=found[1])


async def _mode_mechanisms(session, mode_ids: set[str]) -> tuple[dict, dict]:
    """The modes' mechanism ids, by mode, and each mechanism's notation and
    polarity, by id."""
    modes = (
        {
            mode.ionization_mode_id: list(mode.ionization_mechanism_ids or [])
            for mode in (
                await session.execute(
                    select(IonizationMode).where(
                        IonizationMode.ionization_mode_id.in_(mode_ids)
                    )
                )
            ).scalars()
        }
        if mode_ids
        else {}
    )
    mechanism_ids = {
        mechanism_id
        for mechanism_ids in modes.values()
        for mechanism_id in mechanism_ids
    }
    mechanisms = (
        {
            mechanism.ionization_mechanism_id: (
                mechanism.ionization_mechanism,
                mechanism.ionization_mechanism_polarity,
            )
            for mechanism in (
                await session.execute(
                    select(IonizationMechanism).where(
                        IonizationMechanism.ionization_mechanism_id.in_(mechanism_ids)
                    )
                )
            ).scalars()
        }
        if mechanism_ids
        else {}
    )
    return modes, mechanisms


async def recorded_environments(
    session, sample_item_ids: list[str]
) -> dict[str, EnvironmentReading]:
    """The environments each sample's latest run recorded.

    The latest completed in-app run that is no decoy: the run the sample's
    result is. A run recorded before environments were read records none, and
    reads as an untagged sample's (``EnvironmentReading.from_record``).

    :param session: An open session.
    :param sample_item_ids: The samples.
    :return: The recorded reading per sample that has such a run.
    """
    if not sample_item_ids:
        return {}
    rows = (
        await session.execute(
            select(
                PeakAssignmentRun.sample_item_id,
                PeakAssignmentRun.config[RESOLVED_PROFILE_KEY],
            )
            .where(
                PeakAssignmentRun.sample_item_id.in_(sample_item_ids),
                PeakAssignmentRun.status == "completed",
                PeakAssignmentRun.engine == IN_APP_ENGINE,
                PeakAssignmentRun.decoy.is_(None),
            )
            .order_by(
                PeakAssignmentRun.sample_item_id,
                PeakAssignmentRun.peak_assignment_run_utc_created.desc(),
            )
            .distinct(PeakAssignmentRun.sample_item_id)
        )
    ).all()
    return {
        sample_item_id: EnvironmentReading.from_record(
            snapshot.get("environments") if isinstance(snapshot, dict) else None
        )
        for sample_item_id, snapshot in rows
    }


async def environment_preview(
    session, batch: BatchEnvironments, sample_item_ids: list[str]
) -> dict:
    """What the batch's environments make of the reference lists, and whether
    the samples read stale.

    The environments, the regimes and the lists are the batch's whatever the
    scope, as a sample is read under its batch's lists; the stale count is of
    the samples previewed.

    :param session: An open session.
    :param batch: The environments of the samples' batch, read now.
    :param sample_item_ids: The samples previewed: the batch's, or one.
    :return: The record the preview carries beside its resolutions.
    """
    reading = batch.reading(None)
    labels = dict(reading.labels)
    stale = stale_samples(batch, await recorded_environments(session, sample_item_ids))
    return {
        "environments": [
            {"key": key, "label": labels.get(key, key), "samples": count}
            for key, count in reading.batch
        ],
        "untagged": reading.untagged,
        "regimes": None if reading.regimes is None else list(reading.regimes),
        "lists": [
            {**source.record(), "read": source.read}
            for source in await sources_read(session, reading.regime_set)
        ],
        "stale": bool(stale),
        "stale_samples": len(stale),
    }


async def preview_profiles(
    config: PeakAssignmentConfig,
    *,
    sample_item_id: str | None = None,
    sample_batch_id: str | None = None,
) -> dict:
    """Resolve a run config's profile and context over one sample or a batch.

    The mechanisms are read the way a run reads them
    (``sample_mechanisms.fetch_sample_mechanisms``): the mode's own, at the sample's
    polarity. A sample with no mode resolves on its polarity alone, as the
    fingerprint does when nothing is diagnostic. The instrument class is the
    one the reader recorded when it converted the sample's file, which is the
    class a run reads off that file. The environments are the batch's, read
    as a run reads them (``environments.read_batch_environments``): a sample
    is read under its batch's lists, and takes the context its own name.

    :param config: The run configuration to resolve.
    :param sample_item_id: The sample to resolve for.
    :param sample_batch_id: Or the batch whose samples to resolve for.
    :raises ValueError: Neither or both scopes were given.
    :raises NotFoundException: The sample or the batch does not exist. A
        superuser passes the access check whatever the id, so this is where a
        missing one is told apart from an empty batch.
    :return: ``data``, one record per distinct resolution, the most samples
        first (empty for a batch that holds no sample), and ``environments``,
        what the batch's environments make of the lists
        (:func:`environment_preview`; None for an empty batch).
    """
    if (sample_item_id is None) == (sample_batch_id is None):
        raise ValueError("Name exactly one of a sample and a batch.")
    scope = (
        SampleItem.sample_item_id == sample_item_id
        if sample_item_id is not None
        else SampleItem.sample_batch_id == sample_batch_id
    )
    async with async_session() as session:
        samples = (
            await session.execute(
                select(
                    SampleItem.sample_item_id,
                    SampleItem.sample_batch_id,
                    SampleItem.ionization_mode_id,
                    SampleItem.polarity,
                    SampleFile.instrument_type,
                )
                .join(
                    SampleFile, SampleFile.sample_file_id == SampleItem.sample_file_id
                )
                .where(scope)
            )
        ).all()
        if not samples:
            if sample_item_id is not None:
                raise NotFoundException(f"Sample with ID '{sample_item_id}' not found")
            if await session.get(SampleBatch, sample_batch_id) is None:
                raise NotFoundException(
                    f"Sample batch with ID '{sample_batch_id}' not found"
                )
            return {"data": [], "environments": None}
        modes, mechanisms = await _mode_mechanisms(
            session, {row.ionization_mode_id for row in samples} - {None}
        )
        # A sample's batch, or the batch itself: either way one batch, so the
        # samples share the context the batch and its dataset name, and the
        # lists its environments read.
        if sample_batch_id is None:
            sample_batch_id = samples[0].sample_batch_id
        named_context = await named_context_for(sample_batch_id, session)
        batch = await read_batch_environments(session, sample_batch_id)
        environments = await environment_preview(
            session, batch, [row.sample_item_id for row in samples]
        )
    # Samples that resolve alike are one group: the same mode, polarity and
    # instrument class, and the same environments of their own.
    groups = Counter(
        (
            row.ionization_mode_id,
            row.polarity,
            row.instrument_type,
            batch.by_sample.get(row.sample_item_id, ()),
        )
        for row in samples
    )
    return {
        "data": preview_resolutions(
            config,
            [
                SampleChemistry(
                    mechanism_notations=tuple(
                        mechanisms[mechanism_id][0]
                        for mechanism_id in modes.get(mode_id, ())
                        if mechanism_id in mechanisms
                        and mechanisms[mechanism_id][1] == polarity
                    ),
                    polarity=polarity,
                    samples=count,
                    instrument_type=instrument_type,
                    environments=EnvironmentReading(
                        sample=tags, contexts=batch.contexts_of(tags)
                    ),
                )
                for (mode_id, polarity, instrument_type, tags), count in sorted(
                    groups.items(), key=lambda item: repr(item[0])
                )
            ],
            named_context=named_context,
        ),
        "environments": environments,
    }
