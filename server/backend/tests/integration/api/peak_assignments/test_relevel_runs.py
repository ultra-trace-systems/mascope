"""The re-level of stored runs as the maintenance script runs it (MAS-1634).

The runs are seeded on the shared sample, one of each kind the script meets,
and deleted after each test. What a level reads is the unit tests'
(``test_relevel.py``); these are about which runs the script takes, what it
writes, and what it leaves.
"""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.exc import DBAPIError

from mascope_backend.api.new.peak_assignments.level_rules import RULES_VERSION
from mascope_backend.api.new.peak_assignments.relevel import relevel_run, stale_runs
from mascope_backend.db import PeakAssignment, PeakAssignmentRun
from mascope_backend.db.id import gen_id
from mascope_backend.db.scripts import relevel_runs as script


pytestmark = pytest.mark.asyncio

#: A level of the scale before peaky's, as its run stored it: it names no
#: rules' version.
OLD = {"level": "4b", "evidence": "the split is open", "lift": "settle it"}

#: What a run on a TOF recorded: a sample alone is not assessed there, so its
#: rows need no fact of their own.
TOF = {"instrument_class": {"class": "tof", "r200": 9000.0}}

#: Run -> what sets it apart. Only the first two are the script's to write: a
#: run that recorded what its level reads, and one that did not.
KINDS = {
    "recorded": {"config": {"measurement_model": TOF, "identification_level": {}}},
    "bare": {"config": {"run_untargeted": True}},
    "current": {
        "config": {
            "measurement_model": TOF,
            "identification_level": {"level_rules_version": RULES_VERSION},
        }
    },
    "imported": {"engine": "peaky-test", "config": {"measurement_model": TOF}},
    "failed": {"status": "failed", "config": {"measurement_model": TOF}},
}


@pytest_asyncio.fixture
async def runs(async_session_factory, pa_test_data, monkeypatch):
    """A run of each kind, its id by its name, with one row at the old
    scale's 4b. The script is held to these: the shared ledger's runs are
    stale too, and other tests read them."""
    created = datetime.now(timezone.utc) - timedelta(hours=2)
    ids = {name: gen_id() for name in KINDS}
    async with async_session_factory() as session:
        for name, run_id in ids.items():
            session.add(
                PeakAssignmentRun(
                    **{"engine": "mascope", "status": "completed", **KINDS[name]},
                    peak_assignment_run_id=run_id,
                    sample_item_id=pa_test_data["sample_item_id"],
                    engine_version="0.1.0-test",
                    peak_assignment_run_utc_created=created,
                    peak_assignment_run_utc_completed=created,
                )
            )
        await session.flush()
        for name, run_id in ids.items():
            session.add(
                PeakAssignment(
                    peak_assignment_id=gen_id(32),
                    peak_assignment_run_id=run_id,
                    sample_item_id=pa_test_data["sample_item_id"],
                    sample_peak_id=f"relevel-{name}",
                    sample_peak_mz=181.0707,
                    sample_peak_intensity=5000.0,
                    role="M0",
                    assigned_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    source="untargeted",
                    tier="assigned",
                    level="4b",
                    provenance={"evidence": 0.9, "identification_level": OLD},
                )
            )
        await session.commit()

    async def no_engine():
        pass

    async def stale_here(session, *, limit=None):
        found = [run for run in await stale_runs(session) if run in ids.values()]
        return found[:limit]

    monkeypatch.setattr(script, "configure_database_engine", no_engine)
    monkeypatch.setattr(script, "stale_runs", stale_here)
    yield ids
    async with async_session_factory() as session:
        await session.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.peak_assignment_run_id.in_(ids.values())
            )
        )
        await session.commit()


async def _stored(async_session_factory, runs: dict[str, str]) -> dict[str, tuple]:
    """Each run's row, as its level and provenance, and its config."""
    async with async_session_factory() as session:
        found = (
            await session.execute(
                select(
                    PeakAssignmentRun.peak_assignment_run_id,
                    PeakAssignment.level,
                    PeakAssignment.provenance,
                    PeakAssignmentRun.config,
                )
                .join(
                    PeakAssignment,
                    PeakAssignment.peak_assignment_run_id
                    == PeakAssignmentRun.peak_assignment_run_id,
                )
                .where(PeakAssignmentRun.peak_assignment_run_id.in_(runs.values()))
            )
        ).all()
    by_id = {run_id: tuple(read) for run_id, *read in found}
    return {name: by_id[run_id] for name, run_id in runs.items()}


async def test_each_stale_run_is_levelled_again_once(
    async_session_factory, runs, monkeypatch
):
    moved = {
        "runs": 2,
        "needs_rerun": 1,
        "moved": {"4b -> NA": 1, "4b -> None": 1},
    }
    before = await _stored(async_session_factory, runs)
    changed = []

    async def watched(session, run_id, **options):
        result = await relevel_run(session, run_id, **options)
        changed.append(bool(session.dirty))
        return result

    monkeypatch.setattr(script, "relevel_run", watched)
    monkeypatch.setenv("DRY_RUN", "1")
    assert await script.run_relevel() == moved
    assert await _stored(async_session_factory, runs) == before
    assert changed == [False, False]

    monkeypatch.delenv("DRY_RUN")
    assert await script.run_relevel() == moved
    assert changed[2:] == [True, True]
    after = await _stored(async_session_factory, runs)
    level, provenance, config = after["recorded"]
    assert level == provenance["identification_level"]["level"] == "NA"
    assert provenance["identification_level"]["rules_version"] == RULES_VERSION
    assert provenance["identification_level_before"] == OLD
    assert provenance["evidence"] == 0.9
    assert config["identification_level"]["level_rules_version"] == RULES_VERSION
    assert config["identification_level"]["levels"] == {"NA": 1}
    assert config["measurement_model"] == TOF
    # The run that recorded too little states no level, and says so.
    level, provenance, config = after["bare"]
    assert level is None
    assert provenance["identification_level_before"] == OLD
    assert config["identification_level"]["needs_rerun"] is True
    assert config["run_untargeted"] is True
    for name in ("current", "imported", "failed"):
        assert after[name] == before[name]

    assert await script.run_relevel() == {"runs": 0, "needs_rerun": 0, "moved": {}}


async def test_a_limit_takes_the_first_stale_runs(
    async_session_factory, runs, monkeypatch
):
    monkeypatch.setenv("RELEVEL_LIMIT", "1")
    assert (await script.run_relevel())["runs"] == 1
    async with async_session_factory() as session:
        stale = await stale_runs(session)
        assert len({runs["recorded"], runs["bare"]} & set(stale)) == 1
        assert await stale_runs(session, limit=1) == stale[:1]


async def test_a_re_level_locks_the_rows_it_writes(async_session_factory, runs):
    """A person's edit of a row waits for the re-level, which would otherwise
    write back the provenance it read before the edit. A dry run locks none."""
    edited = (
        select(PeakAssignment.peak_assignment_id)
        .where(PeakAssignment.peak_assignment_run_id == runs["recorded"])
        .with_for_update(nowait=True)
    )
    async with async_session_factory() as session, async_session_factory() as editor:
        await relevel_run(session, runs["recorded"], dry_run=True)
        assert len((await editor.execute(edited)).all()) == 1
        await editor.rollback()
        await relevel_run(session, runs["recorded"])
        with pytest.raises(DBAPIError, match="could not obtain lock"):
            await editor.execute(edited)
        await editor.rollback()
        await session.rollback()
