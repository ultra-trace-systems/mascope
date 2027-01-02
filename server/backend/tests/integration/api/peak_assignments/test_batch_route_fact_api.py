"""Integration tests for the route fact on the batch ledger (MAS-1704).

Seeds a negative batch of 24 samples folded into the ledger: five CHO neutrals
each through ``[M-H]-`` and ``[M+NO3]-``, the two routes following one
abundance of the neutral's own; an N neutral the same way; filler on
``[M-H]-``; every trace following the run's common trend. One sample is
folded from a run of its own that resolved the nitrate profile. In one sample
the first neutral's ``[M-H]-`` member reads another formula. What is proven
here is the batch-level contract through *Read co-variation*: the route fact
is recorded on both routes of each CHO neutral, a member that does not commit
the reading is no point of its trace, the N neutral records why it has no
fact, the run's summary keeps the bar, nothing moves, and a later read
replaces the records. The rule's arithmetic is the library's
(``test_route_fact.py``). See ``route_facts.py``.
"""

import json
import math
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest
import pytest_asyncio
from pass_runs import step_outcome  # the tests root, on sys.path
from sqlalchemy import select

from mascope_backend.api.new.peak_assignments import batch_coherence
from mascope_backend.api.new.peak_assignments.batch_coherence import (
    run_batch_co_variation,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    CO_VARIATION_KEY,
    ROUTE_FACT_KEY,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    fold_sample_into_batch_peaks,
)
from mascope_backend.api.new.peak_assignments.batch_runs import ACTION_CO_VARIATION
from mascope_backend.api.new.peak_assignments.fold_view import fold_run_id
from mascope_backend.db import (
    BatchPeak,
    BatchPeakRun,
    IonizationMechanism,
    PeakAssignment,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
)
from mascope_backend.db.id import gen_id
from mascope_tools.composition.route_fact import NEIGHBOUR_DELTAS


pytestmark = pytest.mark.asyncio

BASE, CLUSTER = "[M-H]-", "[M+NO3]-"
N_SAMPLES = 24
RUN_SAMPLE = "S00"
#: The sample whose first-neutral [M-H]- member reads another formula.
OTHER_SAMPLE = "S05"
CHO = ["C5H8O4", "C7H10O5", "C9H14O6", "C11H16O7", "C13H20O8"]
N_NEUTRAL = "C4H7NO5"
FILLER = [f"C{n}H{2 * n}O2" for n in range(20, 28)]


def _peaks():
    """Peak id -> (m/z, formula, notation, trace)."""
    rng = np.random.default_rng(17)
    trend = np.cumsum(rng.normal(0, 0.4, N_SAMPLES))

    def trace(signal):
        return [math.exp(9 + t + x + rng.normal(0, 0.2)) for t, x in zip(trend, signal)]

    peaks = {}
    mz = 100.0
    for formula in [*CHO, N_NEUTRAL]:
        signal = rng.normal(0, 1, N_SAMPLES)
        for notation in (BASE, CLUSTER):
            mz += 7.0
            peaks[f"{formula}{notation}"] = (mz, formula, notation, trace(signal))
    for formula in FILLER:
        mz += 7.0
        peaks[f"{formula}{BASE}"] = (
            mz,
            formula,
            BASE,
            trace(rng.normal(0, 1, N_SAMPLES)),
        )
    return peaks


async def _mechanisms(session):
    """Notation -> a mechanism of this test's own.

    A mechanism's notation is unique, and another suite makes ``[M-H]-`` in
    the same database: each is stored as its notation and its id
    (``"[M-H]- <id>"``, as ``test_deposit_package.py`` does), and
    :func:`_plain_notations` reads it back as the notation alone.
    """
    out = {}
    for notation in (BASE, CLUSTER):
        mechanism_id = f"mrt-{gen_id(8)}"
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism_polarity="-",
                ionization_mechanism=f"{notation} {mechanism_id}",
            )
        )
        out[notation] = mechanism_id
    return out


@pytest.fixture(autouse=True)
def _plain_notations(monkeypatch):
    """The stage reads each of this test's mechanisms as its notation alone."""
    real = batch_coherence._load_batch

    async def load(sample_batch_id):
        batch = await real(sample_batch_id)
        batch.notation_by_id = {
            key: notation.split(" ")[0]
            for key, notation in batch.notation_by_id.items()
        }
        return batch

    monkeypatch.setattr(batch_coherence, "_load_batch", load)


def _rows(sample_item_id, index, name, mechanisms, *, run_id=None):
    rows = []
    for peak_id, (mz, formula, notation, trace) in _peaks().items():
        if name == OTHER_SAMPLE and peak_id == f"{CHO[0]}{BASE}":
            formula = "C4H4N2O3"
        rows.append(
            dict(
                peak_assignment_id=gen_id(32),
                peak_assignment_run_id=run_id or fold_run_id(sample_item_id),
                sample_item_id=sample_item_id,
                sample_peak_id=peak_id,
                sample_peak_mz=mz,
                sample_peak_intensity=trace[index],
                role="M0",
                assigned_formula=formula,
                ion_formula=f"{formula}-ion",
                ionization_mechanism_id=mechanisms[notation],
                source="untargeted",
                tier="assigned",
                fit_score=0.9,
                mz_error_ppm=0.1,
                owner_peak_assignment_id=None,
                provenance=None,
            )
        )
    return rows


@pytest_asyncio.fixture
async def route_batch(async_session_factory, pa_test_data):
    now = datetime.now(timezone.utc)
    batch_id = gen_id()
    samples = {}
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
                sample_batch_name=f"Route fact {batch_id}",
                sample_batch_utc_created=now,
            )
        )
        mechanisms = await _mechanisms(session)
        for i in range(N_SAMPLES):
            name = f"S{i:02d}"
            sample_file_id, sample_item_id = gen_id(), gen_id()
            session.add(
                SampleFile(
                    sample_file_id=sample_file_id,
                    filename=f"tof-route-{name}-{sample_file_id}.zarr",
                    instrument="tof-test",
                    datetime=datetime(2026, 12, 16, i % 24, 0, 0),
                    datetime_utc=now,
                    length=60.0,
                    range=[40.0, 500.0],
                    polarity="-",
                )
            )
            session.add(
                SampleItem(
                    sample_item_id=sample_item_id,
                    sample_batch_id=batch_id,
                    sample_file_id=sample_file_id,
                    sample_item_name=f"Route {name}",
                    sample_item_type="sample",
                    polarity="-",
                    sample_item_utc_created=now,
                )
            )
            samples[name] = sample_item_id
        run_id = gen_id()
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=run_id,
                sample_item_id=samples[RUN_SAMPLE],
                engine_version="0.1.0-test",
                status="completed",
                config={"resolved_profile": {"profile": "NO3"}},
                peak_assignment_run_utc_created=now,
                peak_assignment_run_utc_completed=now,
            )
        )
        for row in _rows(samples[RUN_SAMPLE], 0, RUN_SAMPLE, mechanisms, run_id=run_id):
            session.add(PeakAssignment(**row))
        await session.commit()
    for i in range(N_SAMPLES):
        name = f"S{i:02d}"
        if name == RUN_SAMPLE:
            folded = await fold_sample_into_batch_peaks(samples[name])
        else:
            folded = await fold_sample_into_batch_peaks(
                samples[name],
                rows=[
                    SimpleNamespace(**r)
                    for r in _rows(samples[name], i, name, mechanisms)
                ],
                persisted=False,
            )
        assert folded == batch_id
    return {"batch_id": batch_id, "samples": samples, "mechanisms": mechanisms}


async def _anchors(session_factory, batch_id):
    """Peak id -> its anchor, by the m/z each peak was seeded at."""
    async with session_factory() as session:
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(BatchPeak.sample_batch_id == batch_id)
                )
            )
            .scalars()
            .all()
        )
    by_mz = {round(anchor.mz, 2): anchor for anchor in anchors}
    return {peak_id: by_mz[round(mz, 2)] for peak_id, (mz, *_) in _peaks().items()}


def _record(anchor):
    return (anchor.provenance or {}).get(ROUTE_FACT_KEY)


async def test_the_route_fact_is_recorded_and_moves_nothing(
    async_session_factory, route_batch
):
    batch_id = route_batch["batch_id"]
    before = await _anchors(async_session_factory, batch_id)
    summary = await run_batch_co_variation(batch_id, batch_peak_run_id="run-route")
    anchors = await _anchors(async_session_factory, batch_id)

    base = _record(anchors[f"{CHO[1]}{BASE}"])
    assert base["formula"] == CHO[1]
    assert base["ionization_mechanism_id"] == route_batch["mechanisms"][BASE]
    assert base["fact"] is True and base["two_routes"] is True
    assert base["batch_peak_run_id"] == "run-route"
    (route,) = base["routes"]
    assert route["partner_id"] == anchors[f"{CHO[1]}{CLUSTER}"].batch_peak_id
    assert route["n_spectra"] == N_SAMPLES and route["clears"] is True
    assert route["n_files_together"] == N_SAMPLES
    assert _record(anchors[f"{CHO[1]}{CLUSTER}"])["fact"] is True

    # The member that reads another formula in one sample is no point of the
    # first neutral's trace.
    first = _record(anchors[f"{CHO[0]}{BASE}"])["routes"][0]
    assert first["n_spectra"] == N_SAMPLES - 1
    assert first["n_files_together"] == N_SAMPLES - 1
    assert route_batch["samples"][OTHER_SAMPLE] not in first["files_together"]

    n_row = _record(anchors[f"{N_NEUTRAL}{BASE}"])
    assert n_row["fact"] is False
    assert n_row["exclusions"] == [{"kind": "twin_element", "elements": ["N"]}]
    # Filler reads on no route pair.
    assert _record(anchors[f"{FILLER[0]}{BASE}"]) is None

    route_summary = summary["route_fact"]
    (part,) = route_summary["partitions"]
    assert part["profiles"] == ["NO3"] and part["instrument_type"] == "tof"
    (bar,) = part["bars"]
    assert bar["bar"] is not None and bar["base"] == BASE
    assert bar["n_neutrals"] == len(CHO) + len(FILLER)
    assert route_summary["rows_with_fact"] == 2 * len(CHO)

    # Nothing moved, and the co-variation record is the reading's own.
    for peak_id, anchor in anchors.items():
        assert anchor.consensus_tier == before[peak_id].consensus_tier
        assert anchor.consensus_formula == before[peak_id].consensus_formula
    assert (anchors[f"{CHO[1]}{BASE}"].provenance or {}).get(CO_VARIATION_KEY)


async def test_the_stored_summary_keeps_the_counts_and_no_list(
    editor_client,
    async_session_factory,
    route_batch,
    monkeypatch,
    only_its_own_stage,
):
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")
    batch_id = route_batch["batch_id"]
    accepted = await editor_client.post(
        f"/api/batch-peaks/batch/{batch_id}/read-co-variation"
    )
    assert accepted.status_code == 202, accepted.text
    async with async_session_factory() as session:
        runs = (
            await session.execute(
                select(BatchPeakRun).where(BatchPeakRun.sample_batch_id == batch_id)
            )
        ).scalars()
        [run] = [run for run in runs if run.action == ACTION_CO_VARIATION]
    data = step_outcome(run, "co_variation")["data"]
    # The counts the app's stage line reads.
    assert data["co_varying"] + data["not_co_varying"] > 0
    (bar,) = data["route_fact"]["partitions"][0]["bars"]
    assert bar["n_neutrals"] == len(CHO) + len(FILLER)
    assert set(bar["n_decoys"]) == set(NEIGHBOUR_DELTAS)
    assert all(isinstance(n, int) for n in bar["n_decoys"].values())
    assert not any(formula in json.dumps(data["route_fact"]) for formula in CHO)


async def test_a_new_read_replaces_the_records(async_session_factory, route_batch):
    batch_id = route_batch["batch_id"]
    await run_batch_co_variation(batch_id, batch_peak_run_id="run-1")
    async with async_session_factory() as session:
        run = (
            await session.execute(
                select(PeakAssignmentRun).where(
                    PeakAssignmentRun.sample_item_id
                    == route_batch["samples"][RUN_SAMPLE]
                )
            )
        ).scalar_one()
        run.config = {}
        await session.commit()
    # With no run naming its profile, the batch has no route cluster: the
    # records come off.
    summary = await run_batch_co_variation(batch_id, batch_peak_run_id="run-2")
    anchors = await _anchors(async_session_factory, batch_id)
    assert all(_record(anchor) is None for anchor in anchors.values())
    assert summary["route_fact"]["partitions"][0]["reason"] == "no_route_cluster"


async def test_a_later_fold_keeps_the_record(async_session_factory, route_batch):
    batch_id = route_batch["batch_id"]
    await run_batch_co_variation(batch_id, batch_peak_run_id="run-1")
    record = _record(
        (await _anchors(async_session_factory, batch_id))[f"{CHO[1]}{BASE}"]
    )
    # Folding a sample again recomputes the consensus, which keeps the record.
    name = "S03"
    await fold_sample_into_batch_peaks(
        route_batch["samples"][name],
        rows=[
            SimpleNamespace(**r)
            for r in _rows(
                route_batch["samples"][name], 3, name, route_batch["mechanisms"]
            )
        ],
        persisted=False,
    )
    anchors = await _anchors(async_session_factory, batch_id)
    assert _record(anchors[f"{CHO[1]}{BASE}"]) == record
