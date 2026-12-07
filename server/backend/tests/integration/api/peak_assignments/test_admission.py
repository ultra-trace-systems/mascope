"""Integration tests for the cross-process assignment claim.

The claim is a session-level Postgres advisory lock, so its semantics - a
second holder refused while the first holds, release on context exit,
independence across kinds and resources - can only be pinned against a real
Postgres. Each claim opens its own pooled connection, which is exactly the
cross-process shape: two claims here are indistinguishable from two claims in
two different workers.
"""

import asyncio

import anyio
import pytest
from sqlalchemy import text

from mascope_backend.api.new.peak_assignments import admission as claim_module
from mascope_backend.api.new.peak_assignments.admission import assignment_claim
from mascope_backend.db import async_session


async def _held(kind: str, resource_id: str) -> int:
    """How many connections hold the resource's claim in Postgres."""
    async with async_session() as session:
        return await session.scalar(
            text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'"
                " AND classid = hashtext('mascope_peak_assignment')::oid"
                " AND objid = hashtext(:key)::oid AND objsubid = 2"
            ),
            {"key": f"{kind}:{resource_id}"},
        )


@pytest.mark.asyncio
async def test_second_claim_is_refused_while_the_first_holds():
    async with assignment_claim("sample", "adm-si-1") as first:
        assert first is True
        async with assignment_claim("sample", "adm-si-1") as second:
            assert second is False
        # An inner refusal must not have released the outer holder's lock.
        async with assignment_claim("sample", "adm-si-1") as third:
            assert third is False


@pytest.mark.asyncio
async def test_claim_is_released_on_exit():
    async with assignment_claim("sample", "adm-si-2") as first:
        assert first is True
    async with assignment_claim("sample", "adm-si-2") as again:
        assert again is True


@pytest.mark.asyncio
async def test_kinds_and_resources_are_independent():
    async with assignment_claim("sample", "adm-x") as sample_claim:
        assert sample_claim is True
        # The same id under a different kind is a different lock.
        async with assignment_claim("batch", "adm-x") as batch_claim:
            assert batch_claim is True
        # A different id under the same kind is too.
        async with assignment_claim("sample", "adm-y") as other_sample:
            assert other_sample is True


@pytest.mark.asyncio
async def test_claim_is_released_when_the_body_raises():
    with pytest.raises(RuntimeError):
        async with assignment_claim("sample", "adm-si-3") as acquired:
            assert acquired is True
            raise RuntimeError("boom")
    async with assignment_claim("sample", "adm-si-3") as again:
        assert again is True


@pytest.mark.asyncio
@pytest.mark.parametrize("taken", [True, False], ids=["held", "refused"])
async def test_a_cancelled_claim_closes_its_session(monkeypatch, taken):
    """The app runs an assignment inside the http middlewares' anyio task
    group, whose cancellation is level-triggered: every await of the
    cancelled task raises again, so a release made of two shielded awaits
    stops at the first and never closes the session (#3544)."""
    sessions = []
    invalidated = []

    def recording_session():
        session = async_session()
        sessions.append(session)
        invalidate = session.invalidate

        async def recording_invalidate():
            invalidated.append(session)
            await invalidate()

        session.invalidate = recording_invalidate
        return session

    monkeypatch.setattr(claim_module, "async_session", recording_session)
    sample = f"adm-si-cancel-{taken}"
    holder = None
    if not taken:
        # Another request holds the sample, so the cancelled claim is refused
        holder = assignment_claim("sample", sample)
        assert await holder.__aenter__() is True
    inside = asyncio.Event()

    async def run():
        async with assignment_claim("sample", sample) as acquired:
            assert acquired is taken
            inside.set()
            await asyncio.Event().wait()

    before = asyncio.all_tasks()
    async with anyio.create_task_group() as tg:
        tg.start_soon(run)
        await inside.wait()
        tg.cancel_scope.cancel()
    # The shielded release runs on past the cancelled task: wait for it
    await asyncio.gather(*(asyncio.all_tasks() - before - {asyncio.current_task()}))

    if holder is not None:
        await holder.__aexit__(None, None, None)
    # The cancelled claim's session (the last one, a held claim's only one)
    # has given its connection back, and no claim is left in Postgres
    cancelled = sessions[-1]
    assert not cancelled.in_transaction()
    assert await _held("sample", sample) == 0
    # Released by its unlock, not by dropping the connection
    assert invalidated == []


@pytest.mark.asyncio
async def test_a_failed_unlock_drops_the_connection_and_its_lock(monkeypatch):
    """An unlock that raises may leave the lock on its connection, and the
    pool's reset (a rollback) does not release a session-level lock: the
    release must drop that connection, not hand it back to the pool."""
    sessions = []

    def failing_unlock_session():
        session = async_session()
        sessions.append(session)
        execute = session.execute

        async def execute_failing_unlock(statement, *args, **kwargs):
            if "pg_advisory_unlock" in str(statement):
                raise RuntimeError("unlock failed")
            return await execute(statement, *args, **kwargs)

        session.execute = execute_failing_unlock
        return session

    monkeypatch.setattr(claim_module, "async_session", failing_unlock_session)
    sample = "adm-si-failed-unlock"
    with pytest.raises(RuntimeError, match="unlock failed"):
        async with assignment_claim("sample", sample) as acquired:
            assert acquired is True
            assert await _held("sample", sample) == 1
    session = sessions[-1]
    assert not session.in_transaction()
    assert await _held("sample", sample) == 0
    monkeypatch.undo()
    async with assignment_claim("sample", sample) as again:
        assert again is True
