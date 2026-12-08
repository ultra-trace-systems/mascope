"""Integration tests for the batch peak's sample count on a sample's detail row
(MAS-1092): ``batch_n_present`` and ``batch_n_samples``, which the inspector
card's *Batch* tile reads as "n of N".

Seeds one batch straight into the ledger over two partitions, two ionization
modes of one instrument type. The first holds three samples and three batch
peaks, in three, one and two of them; the second holds two other samples and
one batch peak in both. A sixth sample of the batch was never folded.

The first sample has a run with an M0 row on the first batch peak, a reagent
row on the second, an artifact row on the third and an M0 row on a peak in no
batch peak; a sample of the second partition has an M0 row on its batch peak; a
third sample has no run, so its rows are derived from the ledger.

What is proven: every row on a batch peak serves that batch peak's
``n_present`` and its own partition's folded samples, whatever the row reads
its peak as; a derived row serves its anchor's numbers; a row in no batch peak
serves None for both; and the N is the one the batch ledger serves for that
partition (``partition_samples``), counted for that partition alone, also
for a partition whose ionization mode was deleted or whose instrument type
was never stamped (a NULL key, which a filter that drops NULL keys, such as an
``=`` on a bound parameter, would miss).
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update

from mascope_backend.api.new.peak_assignments.batch_peaks import tier_code
from mascope_backend.api.new.peak_assignments.batch_untargeted import (
    partition_sample_counts,
)
from mascope_backend.api.new.peak_assignments.fold_view import fold_assignment_id
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMode,
    PeakAssignment,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
)
from mascope_backend.db.id import gen_id


pytestmark = pytest.mark.asyncio

ORBI = "sum_peak_heights"

#: The batch peaks, by name: ionization mode, m/z and the samples holding a
#: member of it.
ANCHORS = {
    "wide": ("pos", 150.0, ("x", "y", "z")),
    "narrow": ("pos", 160.0, ("x",)),
    "lobe": ("pos", 165.0, ("x", "y")),
    "other_mode": ("neg", 170.0, ("u", "v")),
}

#: Each partition's folded samples.
N = {"pos": 3, "neg": 2}

#: The run rows: name -> (sample, role, the batch peak its peak sits in).
ROWS = {
    "m0": ("x", "M0", "wide"),
    "reagent": ("x", "reagent", "narrow"),
    "artifact": ("x", "artifact", "lobe"),
    "loose": ("x", "M0", None),
    "other_m0": ("u", "M0", "other_mode"),
}


async def _add_sample(session, batch_id, name, polarity, now):
    sample_file_id, sample_item_id = gen_id(), gen_id()
    session.add(
        SampleFile(
            sample_file_id=sample_file_id,
            filename=f"tile-{name}-{sample_file_id}.zarr",
            instrument="orbi-test",
            datetime=datetime(2026, 12, 1, 12, 0, 0),
            datetime_utc=now,
            length=60.0,
            range=[50.0, 500.0],
            polarity=polarity,
        )
    )
    session.add(
        SampleItem(
            sample_item_id=sample_item_id,
            sample_batch_id=batch_id,
            sample_file_id=sample_file_id,
            sample_item_name=f"Tile {name}",
            sample_item_type="sample",
            polarity=polarity,
            sample_item_utc_created=now,
        )
    )
    return sample_item_id


def _assignment(row_id, run_id, sample_item_id, name, role, mz):
    measured = role == "M0"
    return PeakAssignment(
        peak_assignment_id=row_id,
        peak_assignment_run_id=run_id,
        sample_item_id=sample_item_id,
        sample_peak_id=f"p-{name}",
        sample_peak_mz=mz,
        sample_peak_intensity=1e5,
        role=role,
        assigned_formula="C6H12O6" if measured else None,
        ion_formula="C6H13O6+"
        if measured
        else ("BrH2O-" if role == "reagent" else None),
        isotope_label="M0" if measured else None,
        source="database" if measured else role,
        fit_score=0.9 if measured else None,
        mz_error_ppm=0.3,
        tier="assigned" if measured else role,
    )


@pytest_asyncio.fixture
async def tile_batch(async_session_factory, pa_test_data):
    now = datetime.now(timezone.utc)
    batch_id = gen_id()
    modes = {"pos": gen_id(), "neg": gen_id()}
    ids = {name: gen_id() for name in ANCHORS}
    rows = {name: gen_id(32) for name in ROWS}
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
                sample_batch_name=f"Tile {batch_id}",
                sample_batch_utc_created=now,
            )
        )
        for polarity, mode_id in modes.items():
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=f"Tile test {mode_id}",
                    ionization_mode_polarity="+" if polarity == "pos" else "-",
                    ionization_mechanism_ids=[],
                )
            )
        # "w" is in the batch and was never folded: it is in no N.
        samples = {}
        for name, polarity in (
            ("x", "+"),
            ("y", "+"),
            ("z", "+"),
            ("u", "-"),
            ("v", "-"),
            ("w", "+"),
        ):
            samples[name] = await _add_sample(session, batch_id, name, polarity, now)
        await session.flush()
        for name, (mode, mz, held) in ANCHORS.items():
            session.add(
                BatchPeak(
                    batch_peak_id=ids[name],
                    sample_batch_id=batch_id,
                    ionization_mode_id=modes[mode],
                    intensity_variable=ORBI,
                    mz=mz,
                    mz_tol_ppm=3.0,
                    consensus_formula="C6H12O6",
                    consensus_ion_formula="C6H13O6+",
                    consensus_tier="assigned",
                    n_present=len(held),
                )
            )
        await session.flush()

        run_of = {}
        for sample in ("x", "u"):
            run_of[sample] = gen_id()
            session.add(
                PeakAssignmentRun(
                    peak_assignment_run_id=run_of[sample],
                    sample_item_id=samples[sample],
                    engine_version="0.1.0-test",
                    status="completed",
                    config={},
                    peak_assignment_run_utc_created=now,
                    peak_assignment_run_utc_completed=now,
                )
            )
        await session.flush()
        on_peak = {}
        for name, (sample, role, anchor) in ROWS.items():
            mz = ANCHORS[anchor][1] if anchor else 190.0
            session.add(
                _assignment(rows[name], run_of[sample], samples[sample], name, role, mz)
            )
            if anchor is not None:
                on_peak[(anchor, sample)] = (f"p-{name}", rows[name])
        await session.flush()
        for name, (_, _, held) in ANCHORS.items():
            for sample in held:
                peak_id, row_id = on_peak.get(
                    (name, sample), (f"p-{name}-{sample}", None)
                )
                session.add(
                    BatchPeakOccurrence(
                        batch_peak_id=ids[name],
                        sample_item_id=samples[sample],
                        sample_peak_id=peak_id,
                        peak_assignment_id=row_id,
                        mz_delta_ppm=0.0,
                        intensity=1e5,
                        tier=tier_code("assigned"),
                        fit_score=0.9,
                    )
                )
        await session.commit()
    return SimpleNamespace(
        batch_id=batch_id, ids=ids, samples=samples, rows=rows, modes=modes
    )


async def _detail(client, sample_item_id, peak_assignment_id):
    response = await client.get(
        f"/api/peak-assignments/sample/{sample_item_id}/assignment/{peak_assignment_id}"
    )
    assert response.status_code == 200, response.text
    [row] = response.json()["data"]
    return row


def _counts(row):
    return row["batch_n_present"], row["batch_n_samples"]


async def test_a_run_s_own_rows_serve_the_batch_peak_s_count(guest_client, tile_batch):
    x, rows = tile_batch.samples["x"], tile_batch.rows
    assert _counts(await _detail(guest_client, x, rows["m0"])) == (3, N["pos"])
    # A reagent and an artifact row read their peak as no analyte; the batch
    # peak it sits in still has its count.
    assert _counts(await _detail(guest_client, x, rows["reagent"])) == (1, N["pos"])
    assert _counts(await _detail(guest_client, x, rows["artifact"])) == (2, N["pos"])


async def test_the_n_is_the_row_s_own_partition_s(guest_client, tile_batch):
    row = await _detail(
        guest_client, tile_batch.samples["u"], tile_batch.rows["other_m0"]
    )
    # Two of the second mode's two, not of the batch's six samples nor of the
    # first mode's three.
    assert _counts(row) == (2, N["neg"])


async def test_a_derived_row_serves_its_anchor_s_numbers(guest_client, tile_batch):
    row = await _detail(
        guest_client,
        tile_batch.samples["y"],
        fold_assignment_id(tile_batch.ids["wide"]),
    )
    assert row["provenance"]["batch_peak"]["n_present"] == 3
    assert _counts(row) == (3, N["pos"])


async def test_a_row_in_no_batch_peak_serves_none(guest_client, tile_batch):
    row = await _detail(guest_client, tile_batch.samples["x"], tile_batch.rows["loose"])
    assert row["batch_groups"] is None
    assert _counts(row) == (None, None)


async def test_the_n_is_the_ledger_s(guest_client, tile_batch):
    response = await guest_client.get(
        f"/api/batch-peaks/batch/{tile_batch.batch_id}", params={"min_n_present": 1}
    )
    assert response.status_code == 200, response.text
    ledger = {
        entry["ionization_mode_id"]: entry["n_samples"]
        for entry in response.json()["partition_samples"]
    }
    for sample, row in (("x", "m0"), ("u", "other_m0")):
        detail = await _detail(
            guest_client, tile_batch.samples[sample], tile_batch.rows[row]
        )
        mode = "pos" if sample == "x" else "neg"
        assert detail["batch_n_samples"] == ledger[tile_batch.modes[mode]]


async def test_a_row_s_partition_is_counted_alone(async_session_factory, tile_batch):
    # The detail asks for its own partition's samples, not every partition's.
    mode = tile_batch.modes["neg"]
    async with async_session_factory() as session:
        counts = await partition_sample_counts(
            session, tile_batch.batch_id, (mode, ORBI)
        )
        whole = await partition_sample_counts(session, tile_batch.batch_id)
    assert counts == {(mode, ORBI): N["neg"]}
    assert whole == {(tile_batch.modes["pos"], ORBI): N["pos"], (mode, ORBI): N["neg"]}


async def test_a_partition_with_null_keys_is_counted(
    async_session_factory, guest_client, tile_batch
):
    # Deleting an ionization mode leaves its batch peaks in partition
    # (None, unit) (``ondelete="SET NULL"``); an unstamped instrument type is
    # None too. The ledger groups those peaks under the None key, and the
    # detail must count the same partition. A filter that drops NULL keys,
    # such as an ``=`` on a bound parameter, would miss it.
    mode = tile_batch.modes["neg"]
    async with async_session_factory() as session:
        await session.execute(
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == mode)
        )
        await session.execute(
            update(BatchPeak)
            .where(BatchPeak.batch_peak_id == tile_batch.ids["other_mode"])
            .values(intensity_variable=None)
        )
        await session.commit()
        assert (
            await session.execute(
                select(BatchPeak.ionization_mode_id).where(
                    BatchPeak.batch_peak_id == tile_batch.ids["other_mode"]
                )
            )
        ).scalar_one() is None
        counts = await partition_sample_counts(
            session, tile_batch.batch_id, (None, None)
        )
    assert counts == {(None, None): N["neg"]}

    response = await guest_client.get(
        f"/api/batch-peaks/batch/{tile_batch.batch_id}", params={"min_n_present": 1}
    )
    assert response.status_code == 200, response.text
    ledger = {
        entry["ionization_mode_id"]: entry["n_samples"]
        for entry in response.json()["partition_samples"]
    }
    row = await _detail(
        guest_client, tile_batch.samples["u"], tile_batch.rows["other_m0"]
    )
    assert _counts(row) == (2, N["neg"])
    assert row["batch_n_samples"] == ledger[None]
