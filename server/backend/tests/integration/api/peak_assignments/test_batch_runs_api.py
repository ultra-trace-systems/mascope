"""Integration tests for batch runs: the implicit fold run, the snapshot a new
run takes of the current one, reads of the ledger and the series as an earlier
run left them, the in-flight refusal, retention, and the rebuild as a run.

Two samples in a batch of their own, folded. See ``batch_runs.py``.
"""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from asyncpg.exceptions import TooManyConnectionsError
from sqlalchemy import event, select, update

from mascope_backend.api.new.peak_assignments import batch_peaks_routes, batch_runs
from mascope_backend.api.new.peak_assignments.batch_fold import rebuild_batch_ledger
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    CONTINUITY_GRADES,
    role_code,
    tier_code,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    fold_sample_into_batch_peaks,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    ACTION_FOLD,
    ACTION_REBUILD,
    ACTION_SEARCH,
    BATCH_RUN_KEEP,
    RUN_IN_FLIGHT_CODE,
    BatchRunInFlightException,
    complete_run,
    fail_run,
    in_batch_run,
    start_run,
)
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    BatchPeakRun,
    BatchPeakRunAnchor,
    PeakAssignment,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
    retry,
)
from mascope_backend.db.admin.peak_assignments.reset_running_runs import (
    reset_running_batch_peak_runs,
)
from mascope_backend.db.id import gen_id


pytestmark = pytest.mark.asyncio

# (peak id, mz, formula, ion formula, tier, fit, intensity)
_ROWS = {
    "S1": [
        ("p1", 181.0707, "C6H12O6", "C6H13O6+", "assigned", 0.95, 5000.0),
        ("p3", 200.1234, None, None, "unassigned", None, 300.0),
    ],
    "S2": [("p1", 181.0708, "C6H12O6", "C6H13O6+", "assigned", 0.90, 4000.0)],
}


async def _seed_sample(session, batch_id, name, rows, now):
    sample_file_id, sample_item_id, run_id = gen_id(), gen_id(), gen_id()
    session.add(
        SampleFile(
            sample_file_id=sample_file_id,
            filename=f"orbi-batch-runs-{name}-{sample_file_id}.zarr",
            instrument="orbi-test",
            datetime=datetime(2026, 7, 4, 12, 0, 0),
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
            sample_item_name=f"Batch runs {name}",
            sample_item_type="sample",
            polarity="+",
            sample_item_utc_created=now,
        )
    )
    session.add(
        PeakAssignmentRun(
            peak_assignment_run_id=run_id,
            sample_item_id=sample_item_id,
            engine_version="0.1.0-test",
            status="completed",
            peak_assignment_run_utc_created=now - timedelta(hours=1),
            peak_assignment_run_utc_completed=now - timedelta(minutes=50),
        )
    )
    for pid, mz, formula, ion, tier, fit, intensity in rows:
        session.add(
            PeakAssignment(
                peak_assignment_id=gen_id(32),
                peak_assignment_run_id=run_id,
                sample_item_id=sample_item_id,
                sample_peak_id=pid,
                sample_peak_mz=mz,
                sample_peak_intensity=intensity,
                role="M0" if formula else "unassigned",
                assigned_formula=formula,
                ion_formula=ion,
                source=("database" if formula else None),
                fit_score=fit,
                mz_error_ppm=(1.0 if formula else None),
                tier=tier,
            )
        )
    return sample_item_id


@pytest_asyncio.fixture
async def folded(async_session_factory, pa_test_data):
    now = datetime.now(timezone.utc)
    batch_id = gen_id()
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
                sample_batch_name=f"Batch runs {batch_id}",
                sample_batch_utc_created=now,
            )
        )
        s1 = await _seed_sample(session, batch_id, "S1", _ROWS["S1"], now)
        s2 = await _seed_sample(session, batch_id, "S2", _ROWS["S2"], now)
        await session.commit()
    assert await fold_sample_into_batch_peaks(s1) == batch_id
    assert await fold_sample_into_batch_peaks(s2) == batch_id
    return {"batch_id": batch_id, "s1": s1, "s2": s2}


@pytest.fixture
def assignment_enabled(monkeypatch):
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")


async def _runs(client, batch_id):
    response = await client.get(f"/api/batch-peaks/batch/{batch_id}/runs")
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _ledger(client, batch_id, **params):
    response = await client.get(
        f"/api/batch-peaks/batch/{batch_id}", params={"min_n_present": 1, **params}
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_the_first_fold_mints_the_current_fold_run(guest_client, folded):
    runs = await _runs(guest_client, folded["batch_id"])
    assert len(runs) == 1
    [run] = runs
    assert run["action"] == ACTION_FOLD
    assert run["status"] == "completed"
    assert run["current"] is True
    assert run["engine"] == "mascope"
    # The live ledger is that run: reading it by id is reading the live ledger.
    live = await _ledger(guest_client, folded["batch_id"])
    by_run = await _ledger(
        guest_client, folded["batch_id"], batch_peak_run_id=run["batch_peak_run_id"]
    )
    assert by_run == live
    assert len(live) == 2
    # Each row counts the samples whose run read a formula, and those of them
    # that read the consensus; an anchor with no consensus counts none.
    counts = {r["consensus_formula"]: (r["n_assigned"], r["n_winner"]) for r in live}
    assert counts == {"C6H12O6": (2, 2), None: (None, None)}


async def test_a_new_run_snapshots_the_current_one_and_takes_over_when_complete(
    guest_client, async_session_factory, folded
):
    batch_id = folded["batch_id"]
    [fold_run] = await _runs(guest_client, batch_id)
    run_id = await start_run(batch_id, ACTION_SEARCH, config={"mz_precision_ppm": 2})
    runs = await _runs(guest_client, batch_id)
    assert [(r["action"], r["status"], r["current"]) for r in runs] == [
        (ACTION_SEARCH, "running", False),
        (ACTION_FOLD, "completed", True),
    ]
    assert runs[0]["config"] == {"mz_precision_ppm": 2}
    # The fold run's state is captured, anchor by anchor, members as arrays.
    async with async_session_factory() as session:
        captured = (
            (
                await session.execute(
                    select(BatchPeakRunAnchor).where(
                        BatchPeakRunAnchor.batch_peak_run_id
                        == fold_run["batch_peak_run_id"]
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(captured) == 2
        glucose = next(a for a in captured if a.consensus_formula == "C6H12O6")
        assert sorted(glucose.members["sample_item_ids"]) == sorted(
            [folded["s1"], folded["s2"]]
        )
        assert glucose.members["sample_peak_ids"] == ["p1", "p1"]
        assert glucose.n_present == 2
        assert (
            await session.get(BatchPeakRun, fold_run["batch_peak_run_id"])
        ).snapshot_utc
    # Meanwhile the live ledger moves on: the search rewrites the consensus.
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeak)
            .where(
                BatchPeak.sample_batch_id == batch_id,
                BatchPeak.consensus_formula == "C6H12O6",
            )
            .values(consensus_formula="C7H14O7")
        )
        await session.commit()
    await complete_run(batch_id, run_id, summary={"anchors_annotated": 1})
    runs = await _runs(guest_client, batch_id)
    assert [(r["action"], r["status"], r["current"]) for r in runs] == [
        (ACTION_SEARCH, "completed", True),
        (ACTION_FOLD, "completed", False),
    ]
    assert runs[0]["summary"] == {"anchors_annotated": 1}
    # Reading the ledger as the fold run left it comes off the snapshot.
    live = await _ledger(guest_client, batch_id)
    assert {r["consensus_formula"] for r in live} == {"C7H14O7", None}
    before = await _ledger(
        guest_client, batch_id, batch_peak_run_id=fold_run["batch_peak_run_id"]
    )
    assert {r["consensus_formula"] for r in before} == {"C6H12O6", None}
    # An earlier run's rows count them off the snapshot's members.
    assert {
        r["consensus_formula"]: (r["n_assigned"], r["n_winner"]) for r in before
    } == {"C6H12O6": (2, 2), None: (None, None)}
    assert all(r["batch_peak_run_id"] == fold_run["batch_peak_run_id"] for r in before)
    assert [r["mz"] for r in before] == sorted(r["mz"] for r in before)
    # ... and so does the series.
    response = await guest_client.post(
        "/api/batch-peaks/records/series",
        json={
            "sample_batch_id": batch_id,
            "min_n_present": 1,
            "batch_peak_run_id": fold_run["batch_peak_run_id"],
        },
    )
    assert response.status_code == 200, response.text
    series = {r["consensus_formula"]: r["peak_series"] for r in response.json()["data"]}
    assert sorted(series["C6H12O6"]["intensities"]) == [4000.0, 5000.0]
    assert series["C6H12O6"]["tiers"] == ["assigned", "assigned"]
    # The snapshot keeps each member's own role, and serves it beside its tier.
    assert series["C6H12O6"]["roles"] == ["M0", "M0"]
    # Narrowed to one sample, the arrays narrow with it.
    response = await guest_client.post(
        "/api/batch-peaks/records/series",
        json={
            "sample_item_ids": [folded["s2"]],
            "batch_peak_run_id": fold_run["batch_peak_run_id"],
        },
    )
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert [
        r["peak_series"]["sample_item_ids"] for r in rows if r["consensus_formula"]
    ] == [[folded["s2"]]]


async def test_a_snapshot_is_written_in_whole_chunks(
    guest_client, async_session_factory, async_engine, folded, monkeypatch
):
    """A chunk is one INSERT however its rows differ in their empty columns,
    and the run reads back from it as the live ledger read."""
    batch_id = folded["batch_id"]
    # Beside the two folded anchors, five whose sets of None columns differ
    # from one to the next.
    optional = {
        "best_fit_score": 0.5,
        "max_intensity": 1000.0,
        "engine_tier": "assigned",
        "engine_claim": "a claim",
        "continuity_grade": CONTINUITY_GRADES[0],
    }
    async with async_session_factory() as session:
        for i, (column, value) in enumerate(optional.items()):
            session.add(
                BatchPeak(
                    batch_peak_id=gen_id(),
                    sample_batch_id=batch_id,
                    mz=300.0 + i,
                    mz_tol_ppm=10.0,
                    consensus_tier="unassigned",
                    n_present=1,
                    **{column: value},
                )
            )
        await session.commit()
    [fold_run] = await _runs(guest_client, batch_id)
    fold_run_id = fold_run["batch_peak_run_id"]

    async def read_series(**params):
        response = await guest_client.post(
            "/api/batch-peaks/records/series",
            json={"sample_batch_id": batch_id, "min_n_present": 1, **params},
        )
        assert response.status_code == 200, response.text
        rows = response.json()["data"]
        # By member: a snapshot keeps them by sample id, the live series in
        # acquisition order.
        return {
            r["batch_peak_id"]: {
                sample: {k: v[i] for k, v in r["peak_series"].items()}
                for i, sample in enumerate(r["peak_series"]["sample_item_ids"])
            }
            for r in rows
        }

    live = await _ledger(guest_client, batch_id)
    live_series = await read_series()
    assert len(live) == len(live_series) == 7

    monkeypatch.setattr(batch_runs, "_INSERT_CHUNK", 4)
    inserts = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO batch_peak_run_anchor"):
            inserts.append(len(parameters) if executemany else 1)

    event.listen(async_engine.sync_engine, "before_cursor_execute", capture)
    try:
        run_id = await start_run(batch_id, ACTION_SEARCH)
    finally:
        event.remove(async_engine.sync_engine, "before_cursor_execute", capture)
    assert inserts == [4, 3]

    await complete_run(batch_id, run_id)
    async with async_session_factory() as session:
        captured = (
            (
                await session.execute(
                    select(BatchPeakRunAnchor).where(
                        BatchPeakRunAnchor.batch_peak_run_id == fold_run_id,
                        BatchPeakRunAnchor.mz >= 300.0,
                    )
                )
            )
            .scalars()
            .all()
        )
    # Each row holds its own value and NULL in the others' columns.
    assert [
        {column: getattr(row, column) for column in optional}
        for row in sorted(captured, key=lambda row: row.mz)
    ] == [
        {column: value if column == own else None for column in optional}
        for own, value in optional.items()
    ]
    # An earlier run's rows name their run; nothing else of them differs.
    earlier = await _ledger(guest_client, batch_id, batch_peak_run_id=fold_run_id)
    assert earlier == [{**row, "batch_peak_run_id": fold_run_id} for row in live]
    assert await read_series(batch_peak_run_id=fold_run_id) == live_series


async def test_an_earlier_run_serves_the_runners_up_its_vote_left(
    guest_client, async_session_factory, folded
):
    batch_id = folded["batch_id"]
    earlier = [{"formula": "C6H12O5", "evidence_share": 0.25, "n": 1}]
    later = [{"formula": "C7H14O6", "evidence_share": 0.4, "n": 1}]

    async def store(alternatives):
        async with async_session_factory() as session:
            await session.execute(
                update(BatchPeak)
                .where(
                    BatchPeak.sample_batch_id == batch_id,
                    BatchPeak.consensus_formula == "C6H12O6",
                )
                .values(alternatives=alternatives)
            )
            await session.commit()

    def runners_up(rows):
        return {r["consensus_formula"]: r["alternatives"] for r in rows}

    # The fold's vote ranked a runner-up; a search's vote then ranks another.
    await store(earlier)
    [fold_run] = await _runs(guest_client, batch_id)
    run_id = await start_run(batch_id, ACTION_SEARCH)
    await store(later)
    await complete_run(batch_id, run_id, summary={})
    # The anchor no member read a formula for stores an empty list.
    assert runners_up(await _ledger(guest_client, batch_id)) == {
        "C6H12O6": later,
        None: [],
    }
    fold_run_id = fold_run["batch_peak_run_id"]
    assert runners_up(
        await _ledger(guest_client, batch_id, batch_peak_run_id=fold_run_id)
    ) == {"C6H12O6": earlier, None: []}
    # A snapshot row from before the column was kept serves none, and reads.
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeakRunAnchor)
            .where(BatchPeakRunAnchor.batch_peak_run_id == fold_run_id)
            .values(alternatives=None)
        )
        await session.commit()
    assert runners_up(
        await _ledger(guest_client, batch_id, batch_peak_run_id=fold_run_id)
    ) == {"C6H12O6": None, None: None}


async def test_the_live_series_serves_each_members_own_role_in_sample_order(
    guest_client, async_session_factory, folded
):
    # A batch stage claimed S2's member for the source; its run row says M0.
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeakOccurrence)
            .where(
                BatchPeakOccurrence.sample_item_id == folded["s2"],
                BatchPeakOccurrence.sample_peak_id == "p1",
            )
            .values(role=role_code("reagent"), tier=tier_code("unassigned"))
        )
        await session.commit()
    response = await guest_client.post(
        "/api/batch-peaks/records/series",
        json={"sample_batch_id": folded["batch_id"], "min_n_present": 1},
    )
    assert response.status_code == 200, response.text
    series = {r["consensus_formula"]: r["peak_series"] for r in response.json()["data"]}
    glucose = series["C6H12O6"]
    roles = dict(zip(glucose["sample_item_ids"], glucose["roles"], strict=True))
    tiers = dict(zip(glucose["sample_item_ids"], glucose["tiers"], strict=True))
    assert roles == {folded["s1"]: "M0", folded["s2"]: "reagent"}
    assert tiers == {folded["s1"]: "assigned", folded["s2"]: "unassigned"}
    # The unassigned peak's member says so; every array is one per member.
    assert series[None]["roles"] == ["unassigned"]
    assert len({len(values) for values in glucose.values()}) == 1


async def test_a_second_operation_is_refused_while_one_runs(
    editor_client, folded, assignment_enabled
):
    batch_id = folded["batch_id"]
    run_id = await start_run(batch_id, ACTION_REBUILD)
    with pytest.raises(BatchRunInFlightException):
        await start_run(batch_id, ACTION_SEARCH)
    # The routes refuse on the request, before any task is launched.
    response = await editor_client.post(f"/api/batch-peaks/batch/{batch_id}/backfill")
    assert response.status_code == 409, response.text
    assert RUN_IN_FLIGHT_CODE in response.text
    response = await editor_client.post(
        f"/api/batch-peaks/batch/{batch_id}/search-untargeted"
    )
    assert response.status_code == 409, response.text
    # A failed run frees the ledger and never becomes current.
    await fail_run(batch_id, run_id, "the engine exploded")
    runs = await _runs(editor_client, batch_id)
    assert runs[0]["status"] == "failed"
    assert runs[0]["error"] == "the engine exploded"
    assert runs[0]["current"] is False
    assert runs[1]["current"] is True
    assert await start_run(batch_id, ACTION_SEARCH)


async def test_completion_prunes_beyond_the_keep(guest_client, folded):
    batch_id = folded["batch_id"]
    for _ in range(BATCH_RUN_KEEP + 3):
        run_id = await start_run(batch_id, ACTION_SEARCH)
        await complete_run(batch_id, run_id)
    runs = await _runs(guest_client, batch_id)
    assert len(runs) == BATCH_RUN_KEEP + 1
    assert runs[0]["current"] is True
    assert all(r["current"] is False for r in runs[1:])
    # The implicit fold run was the oldest and is gone.
    assert all(r["action"] == ACTION_SEARCH for r in runs)


async def test_an_unknown_or_foreign_run_is_not_found(
    guest_client, folded, pa_test_data
):
    response = await guest_client.get(
        f"/api/batch-peaks/batch/{folded['batch_id']}",
        params={"min_n_present": 1, "batch_peak_run_id": "nope"},
    )
    assert response.status_code == 404, response.text
    [run] = await _runs(guest_client, folded["batch_id"])
    response = await guest_client.get(
        f"/api/batch-peaks/batch/{pa_test_data['sample_batch_id']}",
        params={"min_n_present": 1, "batch_peak_run_id": run["batch_peak_run_id"]},
    )
    assert response.status_code == 404, response.text


async def test_a_rebuild_is_a_run(guest_client, folded):
    batch_id = folded["batch_id"]
    outcome = await rebuild_batch_ledger(batch_id, user_id=None)
    assert outcome["status"] == "success", outcome
    runs = await _runs(guest_client, batch_id)
    assert [(r["action"], r["status"], r["current"]) for r in runs] == [
        (ACTION_REBUILD, "completed", True),
        (ACTION_FOLD, "completed", False),
    ]
    assert runs[0]["summary"] == {"samples_folded": 2, "samples_failed": 0}
    # The ledger the rebuild produced is the live one, and the fold run's
    # state is readable behind it.
    before = await _ledger(
        guest_client, batch_id, batch_peak_run_id=runs[1]["batch_peak_run_id"]
    )
    assert len(before) == 2


async def test_the_route_stub_is_not_needed_for_the_runs_read(
    guest_client, folded, monkeypatch
):
    """The runs listing is a plain read, open to a guest, unaffected by the
    task routes' stubs."""
    monkeypatch.setattr(batch_peaks_routes, "compute_batch_peaks", None)
    assert len(await _runs(guest_client, folded["batch_id"])) == 1


@pytest.fixture
def refusing(monkeypatch):
    """Makes the batch runs' sessions refuse ``times`` connections, the
    retry's waits zero; answers the refusals counted so far."""
    real_session = batch_runs.async_session
    refusals = []
    monkeypatch.setattr(retry, "CONNECTION_RETRY_DELAYS_S", (0,) * 6)

    def _refuse(times):
        def _session():
            if len(refusals) < times:
                refusals.append("refused")
                raise TooManyConnectionsError("sorry, too many clients already")
            return real_session()

        monkeypatch.setattr(batch_runs, "async_session", _session)

    _refuse.refusals = refusals
    return _refuse


async def test_a_run_whose_failure_the_database_first_refuses_is_failed(
    guest_client, folded, refusing
):
    """The incident this replays: Postgres runs out of connections, the step
    fails on that, and so do the first attempts at recording the failure. The
    run has to end failed once the database answers again, not stay running
    and refuse every later pass on its batch."""
    batch_id = folded["batch_id"]

    async def _work(run_id):
        refusing(2)
        raise TooManyConnectionsError("sorry, too many clients already")

    with pytest.raises(TooManyConnectionsError):
        await in_batch_run(batch_id, ACTION_SEARCH, _work)

    assert len(refusing.refusals) == 2
    runs = await _runs(guest_client, batch_id)
    assert runs[0]["status"] == "failed"
    assert "too many clients" in runs[0]["error"]
    assert runs[0]["current"] is False
    assert runs[1]["current"] is True
    assert await start_run(batch_id, ACTION_SEARCH)


async def test_a_completion_the_database_first_refuses_completes(
    guest_client, folded, refusing
):
    batch_id = folded["batch_id"]
    run_id = await start_run(batch_id, ACTION_SEARCH)
    refusing(2)

    await complete_run(batch_id, run_id, summary={"searched": 2})

    assert len(refusing.refusals) == 2
    runs = await _runs(guest_client, batch_id)
    assert (runs[0]["batch_peak_run_id"], runs[0]["status"]) == (run_id, "completed")
    assert runs[0]["current"] is True
    assert runs[0]["summary"] == {"searched": 2}


async def test_a_close_refused_past_the_retries_is_left_to_the_reaper(
    guest_client, folded, refusing, async_session_factory
):
    """What the step raised is the error raised, not the close's; the run is
    left as the startup reaper reclaims it: running, never current."""
    batch_id = folded["batch_id"]

    async def _work(run_id):
        refusing(len(retry.CONNECTION_RETRY_DELAYS_S) + 1)
        raise RuntimeError("the step broke")

    with pytest.raises(RuntimeError, match="the step broke"):
        await in_batch_run(batch_id, ACTION_SEARCH, _work)

    assert len(refusing.refusals) == len(retry.CONNECTION_RETRY_DELAYS_S) + 1
    runs = await _runs(guest_client, batch_id)
    assert (runs[0]["status"], runs[0]["current"]) == ("running", False)
    with pytest.raises(BatchRunInFlightException):
        await start_run(batch_id, ACTION_SEARCH)

    await reset_running_batch_peak_runs()

    runs = await _runs(guest_client, batch_id)
    assert (runs[0]["status"], runs[0]["current"]) == ("failed", False)
    assert runs[1]["current"] is True
    assert await start_run(batch_id, ACTION_SEARCH)
