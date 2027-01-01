"""The environments each sample of a batch was last assigned under.

What a sample is read under (``environments``) is recorded where it is
assigned, so a retag shows against it:

- a run keeps it in its resolved-profile snapshot;
- a fold with no run - ingest's, and a pass's that folds every sample - keeps
  it for the sample, beside the model it scored the sample at
  (``model_readers.record_sample_model``), under :data:`ENVIRONMENTS_KEY`.

A sample reads the run's where it has one: a fold of the batch takes such a
sample from its run (``batch_peaks_controller.fold_sample_into_batch_peaks``).
So the two go stale differently (:class:`StaleSamples`). A pass of the batch
folds the samples with no run again, which reads the lists their environments
select now (``batch_stages.fold_reasons``); a sample with a run of its own
keeps that run's reading until it is run again. One whose latest run is an
import is never stale: no environment selected what another engine read.

A pass records what its batch read as a whole (:func:`environments_read`),
beside the library.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ARRAY, String, any_, bindparam, exists, select

from mascope_backend.api.new.peak_assignments.config import IN_APP_ENGINE
from mascope_backend.api.new.peak_assignments.environments import (
    UNTAGGED,
    BatchEnvironments,
    EnvironmentReading,
    read_batch_environments,
    stale_samples,
)
from mascope_backend.api.new.peak_assignments.profiles import RESOLVED_PROFILE_KEY
from mascope_backend.api.new.peak_assignments.sample_inputs import ineligible_reason
from mascope_backend.api.new.reference.licenses import reference_license_gate
from mascope_backend.db import (
    BatchPeakOccurrence,
    PeakAssignmentRun,
    Sample,
    SampleItem,
    SampleMeasurementModel,
)
from mascope_reference import SourceRead, sources_read
from mascope_reference.scope import SAMPLE_POLARITIES


#: Where a run's snapshot, and what a fold without a run keeps for its sample,
#: hold the reading (``EnvironmentReading.record``).
ENVIRONMENTS_KEY = "environments"


@dataclass(frozen=True)
class StaleSamples:
    """The samples whose environments changed since they were last assigned.

    :param runs: Those with a run of their own, which only a new run of the
        sample reads again, by id.
    :param folds: Those with none, which the batch's next pass folds again,
        by id.
    """

    runs: tuple[str, ...] = ()
    folds: tuple[str, ...] = ()

    def __len__(self) -> int:
        return len(self.runs) + len(self.folds)


def _one_of(sample_item_ids: Collection[str]):
    """The ids as one array parameter: an ``IN`` takes one for each, and a
    driver's limit on them would be a limit on the batch."""
    return any_(bindparam("sample_ids", sorted(sample_item_ids), type_=ARRAY(String)))


async def _run_environments(
    session, sample_item_ids: Collection[str]
) -> dict[str, EnvironmentReading | None]:
    """The environments each sample's latest run recorded.

    The latest completed run that is no decoy: the run a fold of the batch
    takes the sample from. A run recorded before environments were read
    records none, and reads as an untagged sample's
    (``EnvironmentReading.from_record``).

    :return: The reading per sample that has such a run; None where the run is
        an import, whose engine read no list of this deployment's.
    """
    rows = (
        await session.execute(
            select(
                PeakAssignmentRun.sample_item_id,
                PeakAssignmentRun.engine,
                PeakAssignmentRun.config[RESOLVED_PROFILE_KEY][ENVIRONMENTS_KEY],
            )
            .where(
                PeakAssignmentRun.sample_item_id == _one_of(sample_item_ids),
                PeakAssignmentRun.status == "completed",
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
        sample: EnvironmentReading.from_record(record)
        if engine == IN_APP_ENGINE
        else None
        for sample, engine, record in rows
    }


async def _fold_environments(
    session, sample_item_ids: Collection[str]
) -> dict[str, EnvironmentReading]:
    """The environments each sample's last fold without a run kept; a fold
    from before they were kept read as an untagged sample's."""
    rows = (
        await session.execute(
            select(
                SampleMeasurementModel.sample_item_id,
                SampleMeasurementModel.config[ENVIRONMENTS_KEY],
            ).where(SampleMeasurementModel.sample_item_id == _one_of(sample_item_ids))
        )
    ).all()
    return {sample: EnvironmentReading.from_record(record) for sample, record in rows}


async def sample_environments(
    session, sample_item_id: str
) -> EnvironmentReading | None:
    """The environments one sample was last assigned under: its latest run's,
    else its last fold's; None where neither stands behind it, or the run is
    an import."""
    for read in (_run_environments, _fold_environments):
        found = await read(session, [sample_item_id])
        if sample_item_id in found:
            return found[sample_item_id]
    return None


async def _in_the_ledger(session, sample_item_ids: Collection[str]) -> set[str]:
    """Which of the samples the batch ledger holds a peak of."""
    return set(
        await session.scalars(
            select(SampleItem.sample_item_id).where(
                SampleItem.sample_item_id == _one_of(sample_item_ids),
                exists().where(
                    BatchPeakOccurrence.sample_item_id == SampleItem.sample_item_id
                ),
            )
        )
    )


async def _foldable(session, sample_item_ids: Collection[str]) -> list[str]:
    """Which of the samples a fold would read, by id: a blank, or a sample
    whose calibration is not verified, is skipped (``ineligible_reason``), so
    folding the batch again would leave it as it is."""
    rows = (
        await session.execute(
            select(
                Sample.sample_item_id,
                Sample.instrument_function_id,
                Sample.mz_calibration,
            )
            .where(Sample.sample_item_id == _one_of(sample_item_ids))
            .order_by(Sample.sample_item_id)
        )
    ).all()
    return [row.sample_item_id for row in rows if ineligible_reason(row) is None]


async def stale_environments(
    session, batch: BatchEnvironments, sample_item_ids: Collection[str] | None = None
) -> StaleSamples:
    """The samples whose environments changed since they were last assigned.

    Compared on read, each sample's own environments and its batch's regimes
    against the recorded ones. A fixed number of queries whatever the number
    of samples, and the last two only where some sample may be stale.

    :param session: An open session.
    :param batch: The environments of the samples' batch, read now.
    :param sample_item_ids: The samples to ask of; None asks of the batch's.
    :return: The stale samples, by what reads them again.
    """
    samples = set(batch.by_sample if sample_item_ids is None else sample_item_ids)
    if not samples:
        return StaleSamples()
    by_run = await _run_environments(session, samples)
    by_fold = await _fold_environments(session, samples - set(by_run))
    # A sample the ledger holds with neither: folded before a fold kept
    # anything, or from a run deleted since. It read every list.
    unknown = stale_samples(
        batch,
        {sample: UNTAGGED for sample in samples - set(by_run) - set(by_fold)},
    )
    if unknown:
        held = await _in_the_ledger(session, unknown)
        by_fold |= {sample: UNTAGGED for sample in held}
    folds = stale_samples(batch, by_fold)
    return StaleSamples(
        runs=tuple(
            stale_samples(
                batch,
                {sample: read for sample, read in by_run.items() if read is not None},
            )
        ),
        folds=tuple(await _foldable(session, folds)) if folds else (),
    )


async def stale_folds(session, sample_batch_id: str) -> tuple[str, ...]:
    """The batch's samples the next pass has to fold again, since their
    environments changed and no run of their own stands before the fold."""
    batch = await read_batch_environments(session, sample_batch_id)
    return (await stale_environments(session, batch)).folds


async def lists_read(
    session, regimes: frozenset[str] | None, polarities: Collection[str | None]
) -> list[SourceRead]:
    """The reference lists samples of these polarities may read, and whether
    these regimes read them: the ones the deployment's licences allow
    (``reference_license_gate``) and a polarity of the samples does, as Stage A
    reads them.

    :param session: An open session.
    :param regimes: The regimes, or None for every list.
    :param polarities: The samples' own, ``+`` or ``-``. One that is neither
        rules no list out, as Stage A then reads every one.
    """
    words = {SAMPLE_POLARITIES.get(polarity) for polarity in polarities}
    return await sources_read(
        session,
        regimes,
        licenses=reference_license_gate(),
        polarities=None if None in words else words,
    )


async def environments_read(session, sample_batch_id: str) -> dict[str, Any]:
    """What a pass records of its batch's environments: each environment and
    how many samples carry it, how many carry none, the regimes, and the id
    and version of every reference list those read. Each sample's own are on
    its run or its fold."""
    batch = await read_batch_environments(session, sample_batch_id)
    reading = batch.reading(None)
    polarities = set(
        await session.scalars(
            select(SampleItem.polarity)
            .distinct()
            .where(SampleItem.sample_batch_id == sample_batch_id)
        )
    )
    return {
        "batch": dict(reading.batch),
        "untagged": reading.untagged,
        "regimes": None if reading.regimes is None else list(reading.regimes),
        "lists_read": [
            source.record()
            for source in await lists_read(session, reading.regime_set, polarities)
            if source.read
        ],
    }
