"""Integration tests for each partition's folded samples on the batch-peaks
read (MAS-1205).

Seeds one batch straight into the ledger, over three partitions: two
ionization modes of one instrument type and a second instrument type in the
first mode. Each partition holds a sample count of its own, two anchors of the
first share their samples (a count of members is no count of samples), and one
sample of the batch was never folded.

What is proven: the live read serves each partition's N once per response,
over the whole batch whatever the filters keep, and the unfolded sample is in
no N; an earlier run's snapshot serves the N its own members held, not the
live fold's; and the search's split reads the same count
(``batch_untargeted.partition_sample_counts``).
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from mascope_backend.api.new.peak_assignments import batch_untargeted
from mascope_backend.api.new.peak_assignments.batch_peaks import tier_code
from mascope_backend.api.new.peak_assignments.batch_runs import (
    ACTION_SERIES,
    complete_run,
    start_run,
)
from mascope_backend.api.new.peak_assignments.batch_search_plan import (
    persistent_anchors,
)
from mascope_backend.api.new.peak_assignments.batch_untargeted import (
    partition_sample_counts,
)
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMode,
    SampleBatch,
    SampleFile,
    SampleItem,
)
from mascope_backend.db.id import gen_id


pytestmark = pytest.mark.asyncio

ORBI, TOF = "sum_peak_heights", "sum_peak_areas"

#: The anchors, by name: partition (mode, intensity variable), m/z, and the
#: samples holding a member of it.
ANCHORS = {
    "pos_a": (("pos", ORBI), 150.0, ("x", "y", "z")),
    "pos_b": (("pos", ORBI), 160.0, ("x", "y")),
    "neg_a": (("neg", ORBI), 170.0, ("x", "y")),
    "pos_tof": (("pos", TOF), 180.0, ("u",)),
}

#: Each partition's N: the distinct samples among its anchors' members.
EXPECTED = {("pos", ORBI): 3, ("neg", ORBI): 2, ("pos", TOF): 1}


async def _add_sample(session, batch_id, name, now):
    sample_file_id, sample_item_id = gen_id(), gen_id()
    session.add(
        SampleFile(
            sample_file_id=sample_file_id,
            filename=f"partition-{name}-{sample_file_id}.zarr",
            instrument="orbi-test",
            datetime=datetime(2026, 12, 1, 12, 0, 0),
            datetime_utc=now,
            length=60.0,
            range=[50.0, 500.0],
            polarity="+",
        )
    )
    session.add(
        SampleItem(
            sample_item_id=sample_item_id,
            sample_batch_id=batch_id,
            sample_file_id=sample_file_id,
            sample_item_name=f"Partition {name}",
            sample_item_type="sample",
            polarity="+",
            sample_item_utc_created=now,
        )
    )
    return sample_item_id


def _member(batch_peak_id, sample_item_id, name):
    return BatchPeakOccurrence(
        batch_peak_id=batch_peak_id,
        sample_item_id=sample_item_id,
        sample_peak_id=f"p-{name}",
        mz_delta_ppm=0.0,
        intensity=1e5,
        tier=tier_code("assigned"),
        fit_score=0.9,
    )


@pytest_asyncio.fixture
async def partition_batch(async_session_factory, pa_test_data):
    now = datetime.now(timezone.utc)
    batch_id = gen_id()
    modes = {"pos": gen_id(), "neg": gen_id()}
    ids = {name: gen_id() for name in ANCHORS}
    async with async_session_factory() as session:
        dataset_id = (
            await session.execute(
                select(SampleBatch.dataset_id).where(
                    SampleBatch.sample_batch_id == pa_test_data["sample_batch_id"]
                )
            )
        ).scalar_one()
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=dataset_id,
                sample_batch_name=f"Partitions {batch_id}",
                sample_batch_utc_created=now,
            )
        )
        for polarity, mode_id in modes.items():
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=f"Partition test {mode_id}",
                    ionization_mode_polarity="+" if polarity == "pos" else "-",
                    ionization_mechanism_ids=[],
                )
            )
        # "w" is in the batch and was never folded: it is in no partition.
        samples = {}
        for name in ("x", "y", "z", "u", "w"):
            samples[name] = await _add_sample(session, batch_id, name, now)
        await session.flush()
        for name, ((polarity, unit), mz, held) in ANCHORS.items():
            session.add(
                BatchPeak(
                    batch_peak_id=ids[name],
                    sample_batch_id=batch_id,
                    ionization_mode_id=modes[polarity],
                    intensity_variable=unit,
                    mz=mz,
                    mz_tol_ppm=3.0,
                    consensus_formula=None,
                    consensus_tier="unassigned",
                    n_present=len(held),
                )
            )
        await session.flush()
        for name, (_, _, held) in ANCHORS.items():
            for sample in held:
                session.add(_member(ids[name], samples[sample], name))
        await session.commit()
    return SimpleNamespace(batch_id=batch_id, ids=ids, samples=samples, modes=modes)


def _served(partition_batch, expected):
    """``expected`` in the read's shape and order."""
    modes = partition_batch.modes
    return sorted(
        (
            {
                "ionization_mode_id": modes[polarity],
                "intensity_variable": unit,
                "n_samples": n,
            }
            for (polarity, unit), n in expected.items()
        ),
        key=lambda entry: (entry["ionization_mode_id"], entry["intensity_variable"]),
    )


async def test_the_ledger_serves_each_partition_s_folded_samples(
    guest_client, partition_batch
):
    batch_id = partition_batch.batch_id

    async def ledger(**params):
        response = await guest_client.get(
            f"/api/batch-peaks/batch/{batch_id}", params=params
        )
        assert response.status_code == 200, response.text
        return response.json()

    live = await ledger(min_n_present=1)
    assert len(live["data"]) == len(ANCHORS)
    # Five samples in the batch; each partition's N is its own folded samples,
    # and the unfolded one is in none.
    assert live["partition_samples"] == _served(partition_batch, EXPECTED)
    # Once per response, not per row.
    assert all("partition_samples" not in row for row in live["data"])
    # Over the whole batch, whatever the filters keep: the default floor
    # hides the TOF anchor of one sample, and its partition is still served.
    floored = await ledger()
    assert {row["batch_peak_id"] for row in floored["data"]} == {
        partition_batch.ids[name] for name in ("pos_a", "pos_b", "neg_a")
    }
    assert floored["partition_samples"] == live["partition_samples"]


async def test_an_earlier_run_serves_the_samples_its_snapshot_held(
    guest_client, async_session_factory, partition_batch
):
    batch_id, samples, ids = (
        partition_batch.batch_id,
        partition_batch.samples,
        partition_batch.ids,
    )

    async def ledger(**params):
        response = await guest_client.get(
            f"/api/batch-peaks/batch/{batch_id}", params=params
        )
        assert response.status_code == 200, response.text
        return response.json()

    run_id = await start_run(batch_id, ACTION_SERIES)
    await complete_run(batch_id, run_id)
    later = await start_run(batch_id, ACTION_SERIES)
    await complete_run(batch_id, later)
    # Folded after the snapshot: the live N counts it, the snapshot's does not.
    async with async_session_factory() as session:
        session.add(_member(ids["neg_a"], samples["w"], "neg_a"))
        session.add(_member(ids["pos_tof"], samples["x"], "pos_tof"))
        await session.commit()

    live = await ledger(min_n_present=1)
    assert live["partition_samples"] == _served(
        partition_batch, {**EXPECTED, ("neg", ORBI): 3, ("pos", TOF): 2}
    )
    earlier = await ledger(batch_peak_run_id=run_id, min_n_present=1)
    assert len(earlier["data"]) == len(ANCHORS)
    assert earlier["partition_samples"] == _served(partition_batch, EXPECTED)
    # The snapshot's N spans the whole snapshot, whatever the filters keep.
    floored = await ledger(batch_peak_run_id=run_id, tier="assigned")
    assert floored["data"] == []
    assert floored["partition_samples"] == earlier["partition_samples"]


async def test_the_search_splits_on_the_count_the_ledger_serves(
    async_session_factory, partition_batch, monkeypatch
):
    modes = partition_batch.modes
    expected = {(modes[polarity], unit): n for (polarity, unit), n in EXPECTED.items()}
    # What the search's split is read over, as the search hands it on.
    seen = {}

    def spy(counts, spectra):
        seen["spectra"] = dict(spectra)
        return persistent_anchors(counts, spectra)

    monkeypatch.setattr(batch_untargeted, "persistent_anchors", spy)
    async with async_session_factory() as session:
        counts = await partition_sample_counts(session, partition_batch.batch_id)
        await batch_untargeted._occurrence_table(session, partition_batch.batch_id)
    assert counts == expected
    assert seen["spectra"] == expected
