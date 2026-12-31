"""
What the figure route reads of a batch, in process: its samples, and its two
compact series as their routes' controllers give them.

``POST /api/match/records/ion/series`` and ``POST /api/batch-peaks/records/
series`` are what the app's batch charts draw from and what the visual
digests' store syncs from, one call each per batch. The figure route reads
the same answers by calling their controllers, not over HTTP, and lays them
out as the SDK lays them out (``batches.ion_series``, ``batch_peaks.series``
and ``batch_peaks.list``), which is what ``mascope_viz.data.frames`` builds a
store from (``docs/dev/time_scopes.md``, section 4.4).
"""

from collections import Counter
from typing import Any

import pandas as pd
from sqlalchemy import select

from mascope_backend.api.new.auth.exceptions import ForbiddenAccessException
from mascope_backend.api.new.match.records.ion.service import get_match_ion_series
from mascope_backend.api.new.peak_assignments.batch_peaks_records import (
    get_batch_peak_series,
)
from mascope_backend.api.new.peak_assignments.batch_runs import current_run
from mascope_backend.api.new.workspaces.dependencies import (
    check_target_collection_access,
)
from mascope_backend.db import (
    IonizationMechanism,
    SampleFile,
    SampleItem,
    TargetCollectionInSampleBatch,
    User,
    async_session,
)


#: The ion series' columns, as the SDK's ``batches.ion_series`` gives them.
ION_COLUMNS = (
    "sample_item_id",
    "target_ion_id",
    "target_compound_name",
    "target_compound_formula",
    "ion_formula",
    "ionization_mechanism",
    "intensity",
    "match_category",
)

#: The batch-peak series' columns the store reads, as ``batch_peaks.series``.
POINT_COLUMNS = ("sample_item_id", "batch_peak_id", "intensity", "tier")

#: The batch peaks' columns the store reads, as ``batch_peaks.list``.
ANCHOR_COLUMNS = (
    "batch_peak_id",
    "mz",
    "consensus_formula",
    "consensus_ion_formula",
    "ionization_mechanism_id",
    "isotopologue_of",
)

#: The occupancy floor of the batch-peak series: the series route's own,
#: which a sync reads with too. A batch peak one sample alone saw has no
#: series to draw.
MIN_N_PRESENT = 2


async def batch_samples(sample_batch_id: str) -> pd.DataFrame:
    """The batch's samples, as the samples listing gives them, with each
    one's ``instrument_id`` and its file's ``acquisition_timezone``."""
    query = (
        select(
            SampleItem.sample_item_id,
            SampleItem.sample_batch_id,
            SampleItem.sample_file_id,
            SampleFile.datetime_utc,
            SampleItem.t0,
            SampleItem.t1,
            SampleItem.tic,
            SampleItem.polarity,
            SampleFile.instrument,
            SampleFile.instrument_id,
            SampleFile.instrument_type,
            SampleFile.filename,
            SampleItem.ionization_mode_id,
            SampleFile.acquisition_timezone,
        )
        .join(SampleFile, SampleFile.sample_file_id == SampleItem.sample_file_id)
        .where(SampleItem.sample_batch_id == sample_batch_id)
        .order_by(SampleFile.datetime_utc, SampleItem.t0, SampleItem.sample_item_id)
    )
    async with async_session() as session:
        rows = (await session.execute(query)).mappings().all()
    return pd.DataFrame(
        [dict(row) for row in rows], columns=[c.key for c in query.selected_columns]
    )


def acquisition_zone(samples: pd.DataFrame) -> str | None:
    """The zone the samples' files were acquired in, the most of them on a
    tie the first by name; None when no file records one."""
    if samples.empty:
        return None
    zones = Counter(z for z in samples["acquisition_timezone"] if isinstance(z, str))
    if not zones:
        return None
    return min(zones, key=lambda zone: (-zones[zone], zone))


async def readable_collections(sample_batch_id: str, user: User) -> tuple[list, int]:
    """The batch's target collections the user may read, and how many of
    them it may not: the ion series route refuses a collection the caller
    cannot read, and the figure leaves its ions out rather than fail."""
    async with async_session() as session:
        ids = (
            (
                await session.execute(
                    select(TargetCollectionInSampleBatch.target_collection_id)
                    .where(
                        TargetCollectionInSampleBatch.sample_batch_id == sample_batch_id
                    )
                    .order_by(TargetCollectionInSampleBatch.target_collection_id)
                )
            )
            .scalars()
            .all()
        )
    readable = []
    for collection_id in ids:
        try:
            await check_target_collection_access(collection_id, user, "guest")
        except ForbiddenAccessException:
            continue
        readable.append(collection_id)
    return readable, len(ids) - len(readable)


async def ion_series(sample_batch_id: str, collection_ids: list[str]) -> pd.DataFrame:
    """The batch's ion series over its collections, one row per (sample,
    target ion), as ``batches.ion_series`` gives them: one controller call
    per collection, an ion two of them share once."""
    columns: dict[str, list[Any]] = {name: [] for name in ION_COLUMNS}
    for collection_id in collection_ids:
        answer = await get_match_ion_series(
            sample_batch_id=sample_batch_id, target_collection_id=collection_id
        )
        for ion in answer["data"]:
            series = ion["match_series"]
            n = len(series["sample_item_ids"])
            columns["sample_item_id"].extend(series["sample_item_ids"])
            columns["intensity"].extend(series["sample_peak_intensity_sums"])
            columns["match_category"].extend(series["match_categories"])
            columns["target_ion_id"].extend([ion["target_ion_id"]] * n)
            columns["target_compound_name"].extend([ion["target_compound_name"]] * n)
            columns["target_compound_formula"].extend(
                [ion["target_compound_formula"]] * n
            )
            columns["ion_formula"].extend([ion["target_ion_formula"]] * n)
            columns["ionization_mechanism"].extend([ion["ionization_mechanism"]] * n)
    return pd.DataFrame(columns).drop_duplicates(
        ["sample_item_id", "target_ion_id"], ignore_index=True
    )


async def peak_series(sample_batch_id: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The batch's batch-peak series off its live ledger, as
    ``batch_peaks.series`` gives them, and its batch peaks, as
    ``batch_peaks.list`` does: one controller call."""
    answer = await get_batch_peak_series(
        sample_batch_id=sample_batch_id, min_n_present=MIN_N_PRESENT
    )
    points: dict[str, list[Any]] = {name: [] for name in POINT_COLUMNS}
    anchors = []
    for peak in answer["data"]:
        series = peak["peak_series"]
        n = len(series["sample_item_ids"])
        points["sample_item_id"].extend(series["sample_item_ids"])
        points["intensity"].extend(series["intensities"])
        points["tier"].extend(series["tiers"])
        points["batch_peak_id"].extend([peak["batch_peak_id"]] * n)
        anchors.append({name: peak.get(name) for name in ANCHOR_COLUMNS})
    return (
        pd.DataFrame(points),
        pd.DataFrame(anchors, columns=list(ANCHOR_COLUMNS)),
    )


async def ledger_run(sample_batch_id: str) -> dict[str, Any] | None:
    """The batch's current ledger run, as the store records one; None for a
    batch without a ledger."""
    async with async_session() as session:
        run = await current_run(session, sample_batch_id)
    if run is None:
        return None
    return {
        "run_id": run.batch_peak_run_id,
        "action": run.action,
        "engine": run.engine,
        "engine_version": run.engine_version,
    }


async def mechanism_names(mechanism_ids: set[str]) -> dict[str, str]:
    """The ionization mechanisms' names, by ID, of those named: what a batch
    peak's formula key names its mechanism by."""
    if not mechanism_ids:
        return {}
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    IonizationMechanism.ionization_mechanism_id,
                    IonizationMechanism.ionization_mechanism,
                ).where(IonizationMechanism.ionization_mechanism_id.in_(mechanism_ids))
            )
        ).all()
    return dict(rows)
