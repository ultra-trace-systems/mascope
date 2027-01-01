"""
A worker queues the sample runs its pool cannot carry at once.

Every sample run pins one pooled connection for its sample's claim, from the
claim to the run's end, and needs another for its own reads and writes. With
nothing bounding the runs one worker takes, several at once on the shipped
production pool left them and the requests starving for connections: runs
failed on the pool's timeout, requests answered 503, and a run whose task
failed before adopting it stayed ``pending`` until a restart (mascope#4164).

These tests run on a small pool of their own with a short timeout, through the
real route, the real claim and the real run rows, with a stand-in for the
engine that adopts its run, works in short checkouts of its own for longer
than the pool's timeout, as the engine does, and completes it.
"""

import asyncio
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mascope_backend import db as db_module
from mascope_backend.api.new.peak_assignments import admission
from mascope_backend.api.new.peak_assignments import service as service_module
from mascope_backend.db import (
    Dataset,
    InstrumentFunction,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
    async_session,
    session_permits,
)
from mascope_backend.db.id import gen_id


POOL_SIZE = 2
MAX_OVERFLOW = 6
# Short, so a run starved of a connection fails within the test rather than
# after the shipped two minutes.
POOL_TIMEOUT_S = 2
# A run works this long, in checkouts of WORK_S each: longer than the pool's
# timeout, so runs that pinned every connection with their claims would starve
# each other's work past it.
WORK_S = 0.1
HOLD_S = POOL_TIMEOUT_S + 1
SLOTS = admission.sample_run_permits(POOL_SIZE, MAX_OVERFLOW)
# As many runs as the pool has connections: their claims alone would pin it.
RUNS = POOL_SIZE + MAX_OVERFLOW


@pytest.fixture
def feature_enabled(monkeypatch):
    """Force the peak assignment feature on for the test."""
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")


@pytest_asyncio.fixture
async def small_pool(async_engine, monkeypatch):
    """A worker on a pool of ``POOL_SIZE`` + ``MAX_OVERFLOW`` connections.

    Its request permits and sample-run slots are the ones those sizes give,
    each a fresh semaphore, so one left held by a failing test cannot reach
    the next. Yields the engine, whose pool says what is checked out.
    """
    engine = create_async_engine(
        async_engine.url,
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_timeout=POOL_TIMEOUT_S,
    )
    monkeypatch.setattr(
        db_module,
        "ASYNC_SESSION_MAKER",
        async_sessionmaker(engine, expire_on_commit=False, autoflush=False),
    )
    monkeypatch.setattr(
        db_module,
        "db_semaphore",
        asyncio.Semaphore(session_permits(POOL_SIZE, MAX_OVERFLOW)),
    )
    monkeypatch.setattr(admission, "_sample_run_gate", asyncio.Semaphore(SLOTS))
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def measured_samples(async_session_factory, pa_test_data):
    """``RUNS`` measured samples in a batch of their own, removed afterwards."""
    now = datetime.now(timezone.utc)
    dataset_id, sample_batch_id = gen_id(), gen_id()
    instrument_function_id = gen_id(32)
    file_ids = [gen_id() for _ in range(RUNS)]
    sample_ids = [gen_id() for _ in range(RUNS)]

    async with async_session_factory() as session:
        session.add(
            Dataset(
                dataset_id=dataset_id,
                workspace_id=pa_test_data["workspace_id"],
                dataset_name="Run Gate Dataset",
                dataset_utc_created=now,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=sample_batch_id,
                dataset_id=dataset_id,
                sample_batch_name="Run Gate Batch",
                sample_batch_utc_created=now,
            )
        )
        session.add(
            InstrumentFunction(
                instrument_function_id=instrument_function_id,
                instrument="orbi-test",
                method_file="run-gate.meth",
                datetime_utc=now,
            )
        )
        for index, (file_id, sample_id) in enumerate(zip(file_ids, sample_ids)):
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    instrument_function_id=instrument_function_id,
                    filename=f"run-gate-{file_id}.zarr",
                    instrument="orbi-test",
                    datetime=datetime(2026, 12, 21, 12, index, 0),
                    datetime_utc=now,
                    length=60.0,
                    range=[50.0, 500.0],
                    polarity="+",
                )
            )
            session.add(
                SampleItem(
                    sample_item_id=sample_id,
                    sample_batch_id=sample_batch_id,
                    sample_file_id=file_id,
                    sample_item_name=f"Run Gate Sample {index}",
                    sample_item_type="sample",
                    polarity="+",
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=now,
                )
            )
        await session.commit()

    yield sample_ids

    async with async_session_factory() as session:
        await session.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.sample_item_id.in_(sample_ids)
            )
        )
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_item_id.in_(sample_ids))
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(file_ids))
        )
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument_function_id == instrument_function_id
            )
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == sample_batch_id)
        )
        await session.execute(delete(Dataset).where(Dataset.dataset_id == dataset_id))
        await session.commit()


class _Engine:
    """Stands in for the engine: adopts its run, works for ``HOLD_S`` in
    checkouts of ``WORK_S``, and completes the run. Counts the runs at work."""

    def __init__(self):
        self.at_work = 0
        self.most_at_work = 0
        self.started: list[str] = []

    async def __call__(self, *, sample_item_id, run_id, **_):
        self.started.append(sample_item_id)
        await service_module._adopt_run(run_id)
        self.at_work += 1
        self.most_at_work = max(self.most_at_work, self.at_work)
        try:
            for _ in range(round(HOLD_S / WORK_S)):
                async with async_session() as session:
                    await session.execute(text("SELECT pg_sleep(:s)"), {"s": WORK_S})
        finally:
            self.at_work -= 1
        await service_module._finalize_run(run_id, "completed")
        return {"status": "success", "message": "stubbed"}


@pytest.fixture
def engine(monkeypatch):
    stand_in = _Engine()
    monkeypatch.setattr(service_module, "_run_sample_assignment", stand_in)
    return stand_in


def _assign_url(sample_item_id: str) -> str:
    return f"/api/peak-assignments/sample/{sample_item_id}/assign"


async def _run_states(run_ids) -> dict[str, tuple[str, str | None]]:
    async with async_session() as session:
        rows = await session.execute(
            select(
                PeakAssignmentRun.peak_assignment_run_id,
                PeakAssignmentRun.status,
                PeakAssignmentRun.error,
            ).where(PeakAssignmentRun.peak_assignment_run_id.in_(run_ids))
        )
        return {run_id: (status, error) for run_id, status, error in rows}


async def _claims_held(sample_item_id: str) -> int:
    """How many connections hold the sample's claim in Postgres."""
    async with async_session() as session:
        return await session.scalar(
            text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'"
                " AND classid = hashtext('mascope_peak_assignment')::oid"
                " AND objid = hashtext(:key)::oid AND objsubid = 2"
            ),
            {"key": f"sample:{sample_item_id}"},
        )


async def _pending_run(sample_item_id: str) -> str:
    """A run created as the assign route creates it."""
    run = await service_module.create_pending_run(sample_item_id)
    return run.peak_assignment_run_id


def test_runs_per_worker_follow_the_pool():
    """Requests keep two connections per permit, runs take two each."""
    # The shipped production pool: 10 connections, 6 for the 3 request permits
    assert admission.sample_run_permits(3, 7) == 2
    # The dev pool: 15 connections, 10 for the 5 request permits
    assert admission.sample_run_permits(5, 10) == 2
    assert admission.sample_run_permits(10, 20) == 5
    # A pool the rule leaves nothing for still runs its samples one at a time
    assert admission.sample_run_permits(3, 2) == 1
    assert admission.sample_run_permits(1, 0) == 1


@pytest.mark.asyncio
async def test_more_runs_than_the_worker_carries_all_complete(
    editor_client, measured_samples, feature_enabled, small_pool, engine
):
    """Launched at once, the runs past the worker's slots wait and then run:
    every launch answers 202 and every run completes."""
    # The transport returns a response only once its background task is done,
    # so each launch is a task of its own.
    launches = [
        asyncio.create_task(editor_client.post(_assign_url(sample_id)))
        for sample_id in measured_samples
    ]
    rounds = -(-RUNS // SLOTS)
    done, stuck = await asyncio.wait(launches, timeout=rounds * HOLD_S + 30)
    for launch in stuck:
        launch.cancel()
    await asyncio.gather(*launches, return_exceptions=True)
    assert not stuck, f"{len(stuck)} launches never answered"

    responses = [launch.result() for launch in launches]
    assert [r.status_code for r in responses] == [202] * RUNS, [
        r.text for r in responses
    ]
    run_ids = [r.json()["data"][0]["peak_assignment_run_id"] for r in responses]
    states = await _run_states(run_ids)
    assert {status for status, _ in states.values()} == {"completed"}, states
    assert sorted(engine.started) == sorted(measured_samples)
    # The slots bounded the runs at work, and the queue used them all
    assert engine.most_at_work == SLOTS


@pytest.mark.asyncio
async def test_a_waiting_run_stays_pending_holds_nothing_and_can_be_cancelled(
    measured_samples, feature_enabled, small_pool, engine
):
    sample_id = measured_samples[0]
    run_id = await _pending_run(sample_id)
    # Every slot taken
    for _ in range(SLOTS):
        await admission._sample_run_gate.acquire()
    task = asyncio.create_task(
        service_module.assign_sample_peaks(
            sample_item_id=sample_id, independent_transaction=True, run_id=run_id
        )
    )
    try:
        await asyncio.sleep(0.5)
        assert not task.done()
        assert engine.started == []
        assert await _run_states([run_id]) == {run_id: ("pending", None)}
        # No claim taken, and no connection held while it waits
        assert await _claims_held(sample_id) == 0
        assert small_pool.pool.checkedout() == 0

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        for _ in range(SLOTS):
            admission._sample_run_gate.release()

    assert await _run_states([run_id]) == {run_id: ("cancelled", "Run was cancelled")}
    # The cancelled wait took no slot with it
    assert not admission._sample_run_gate.locked()
    assert sample_id not in admission._sample_assignments_in_flight


@pytest.mark.asyncio
async def test_a_second_cancel_does_not_stop_the_cancelled_run_from_ending(
    measured_samples, feature_enabled, small_pool, engine, monkeypatch
):
    """A shutdown's drain can cancel a task again while it writes the run's
    end: the write is shielded, so the run still ends ``cancelled``."""
    sample_id = measured_samples[0]
    run_id = await _pending_run(sample_id)
    writing, go_on, written = asyncio.Event(), asyncio.Event(), asyncio.Event()
    end_unadopted_run = service_module._end_unadopted_run

    async def held_write(*args):
        writing.set()
        await go_on.wait()
        await end_unadopted_run(*args)
        written.set()

    monkeypatch.setattr(service_module, "_end_unadopted_run", held_write)
    for _ in range(SLOTS):
        await admission._sample_run_gate.acquire()
    task = asyncio.create_task(
        service_module.assign_sample_peaks(
            sample_item_id=sample_id, independent_transaction=True, run_id=run_id
        )
    )
    try:
        await asyncio.sleep(0.1)
        task.cancel()
        await asyncio.wait_for(writing.wait(), timeout=10)
        # The second cancel lands while the write is under way
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        go_on.set()
        await asyncio.wait_for(written.wait(), timeout=10)
    finally:
        for _ in range(SLOTS):
            admission._sample_run_gate.release()

    assert await _run_states([run_id]) == {run_id: ("cancelled", "Run was cancelled")}


@pytest.mark.asyncio
async def test_an_automatic_run_starts_at_once_with_every_slot_taken(
    measured_samples, feature_enabled, small_pool, monkeypatch
):
    """The automatic run of sample processing has no run row until it starts.
    Waiting for a slot it would be invisible: an assign of its sample would be
    accepted and then refused, and the processing would hang on the queue."""
    sample_id = measured_samples[0]
    started = []

    async def starts(*, sample_item_id, run_id, **_):
        started.append((sample_item_id, run_id))
        return {"status": "success", "message": "stubbed"}

    monkeypatch.setattr(service_module, "_run_sample_assignment", starts)
    monkeypatch.setattr(service_module, "peak_assignment_on_ingest", lambda: True)
    monkeypatch.setattr(service_module, "peak_assignment_ingest_max_peaks", lambda: 0)
    monkeypatch.setattr(
        service_module, "peak_assignment_ingest_ledger", lambda: "sample"
    )
    for _ in range(SLOTS):
        await admission._sample_run_gate.acquire()
    try:
        await asyncio.wait_for(
            service_module.auto_assign_sample_peaks(sample_id), timeout=10
        )
        assert started == [(sample_id, None)]
        # It took no slot, so it gave none back
        assert admission._sample_run_gate.locked()
    finally:
        for _ in range(SLOTS):
            admission._sample_run_gate.release()


@pytest.mark.asyncio
async def test_a_task_that_fails_before_adopting_its_run_ends_it_failed(
    editor_client, measured_samples, feature_enabled, monkeypatch
):
    """The case of mascope#4164: the task took the claim, then the pool timed
    out before it adopted the run, and the run stayed pending until a
    restart, refusing its sample to every later run."""
    sample_id = measured_samples[0]
    failing = PoolTimeout("QueuePool limit of size 3 overflow 7 reached")

    async def times_out_before_adopting(**_):
        raise failing

    monkeypatch.setattr(
        service_module, "_run_sample_assignment", times_out_before_adopting
    )
    reloaded = []

    async def record_reload(sample_batch_id):
        reloaded.append(sample_batch_id)

    monkeypatch.setattr(service_module, "emit_batch_ledger_reload", record_reload)
    response = await editor_client.post(_assign_url(sample_id))
    assert response.status_code == 202, response.text
    run_id = response.json()["data"][0]["peak_assignment_run_id"]

    assert await _run_states([run_id]) == {run_id: ("failed", str(failing))}
    # The batch's open views are told the run is over
    async with async_session() as session:
        batch_id = await session.scalar(
            select(SampleItem.sample_batch_id).where(
                SampleItem.sample_item_id == sample_id
            )
        )
    assert reloaded == [batch_id]
    # The sample is free: its claim released, and a new run accepted
    assert await _claims_held(sample_id) == 0
    again = await editor_client.post(_assign_url(sample_id))
    assert again.status_code == 202, again.text


@pytest.mark.asyncio
async def test_a_run_refused_at_its_start_ends_failed(
    measured_samples, feature_enabled, engine
):
    """A holder that came after the request created the run - a fold, an
    import's write - still holds the claim when the task takes it. The task
    refuses and never adopts the run, so it ends the run rather than leave it
    pending."""
    sample_id = measured_samples[0]
    run_id = await _pending_run(sample_id)
    async with admission.assignment_claim("sample", sample_id) as held:
        assert held is True
        result = await service_module.assign_sample_peaks(
            sample_item_id=sample_id, independent_transaction=True, run_id=run_id
        )

    assert result["status"] == "skipped"
    assert engine.started == []
    status, error = (await _run_states([run_id]))[run_id]
    assert status == "failed"
    assert "Another request held the sample" in error


@pytest.mark.asyncio
async def test_a_run_refused_by_this_workers_in_flight_sample_ends_failed(
    measured_samples, feature_enabled, engine
):
    """The same refusal one step earlier: this worker already has the sample
    in flight (a fold standing in front of it)."""
    sample_id = measured_samples[0]
    run_id = await _pending_run(sample_id)
    admission._sample_assignments_in_flight.add(sample_id)
    try:
        result = await service_module.assign_sample_peaks(
            sample_item_id=sample_id, independent_transaction=True, run_id=run_id
        )
    finally:
        admission._sample_assignments_in_flight.discard(sample_id)

    assert result["status"] == "skipped"
    assert engine.started == []
    assert (await _run_states([run_id]))[run_id][0] == "failed"


@pytest.mark.asyncio
async def test_a_run_the_engine_ended_keeps_its_status_when_the_task_fails_after(
    measured_samples, feature_enabled, monkeypatch
):
    """Only a run still pending is the task's to end: one the engine adopted
    and ended keeps what the engine wrote, whatever fails after it."""
    sample_id = measured_samples[0]
    run_id = await _pending_run(sample_id)

    async def completes_then_fails(*, run_id, **_):
        await service_module._adopt_run(run_id)
        await service_module._finalize_run(run_id, "completed")
        raise RuntimeError("the fold after the run failed")

    monkeypatch.setattr(service_module, "_run_sample_assignment", completes_then_fails)
    await service_module.assign_sample_peaks(
        sample_item_id=sample_id, independent_transaction=True, run_id=run_id
    )

    assert await _run_states([run_id]) == {run_id: ("completed", None)}
