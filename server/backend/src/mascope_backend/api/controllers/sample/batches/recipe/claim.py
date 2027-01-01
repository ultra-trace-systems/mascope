"""
Cross-process claim on appending to a batch from its recipe.

Building a batch from a filter and refreshing it both append what the
recipe selects and the batch does not hold yet. What it holds is read, then
the copies are made over many transactions (the copy path), so two appends
to one batch at once would each read the other's copies as missing and copy
them again. Each append holds this claim from the read to the last copy, on
every worker that shares the database, and a second one that cannot take it
is refused rather than left to wait.

The claim is a **session-level Postgres advisory lock**, as the rematch's is
(``api/controllers/match/lib/rematch_claim.py``, which says why it is
released as it is): the claim keeps its session open for the append and
unlocks on that same connection before returning it to the pool. If the
process dies, its connection dies with it and Postgres releases the lock.
"""

import asyncio
from collections.abc import Iterable
from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy import ARRAY, String, bindparam, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.db import async_session


#: Hashed into the first int of the two-int advisory lock key space, so these
#: claims cannot collide with the other advisory lock users.
_RECIPE_CLAIM_NAMESPACE = "mascope_batch_recipe_append"


def _key(sample_batch_id: str):
    return (
        func.hashtext(_RECIPE_CLAIM_NAMESPACE),
        func.hashtext(sample_batch_id),
    )


@asynccontextmanager
async def recipe_claim(sample_batch_id: str) -> AsyncIterator[bool]:
    """
    Try to claim appending to a batch from its recipe, across all workers.

    Yields True when the claim was taken, and the caller alone appends to the
    batch from its recipe until the context exits; False when another append
    holds it, and the caller must refuse rather than wait.

    :param sample_batch_id: The batch appended to.
    """
    session = async_session()
    acquired = False
    try:
        acquired = bool(
            await session.scalar(
                select(func.pg_try_advisory_lock(*_key(sample_batch_id)))
            )
        )
        yield acquired
    finally:
        # Shielded as a whole, for the reason rematch_claim gives.
        await asyncio.shield(_release(session, sample_batch_id, acquired))


#: The ids whose claim some session of this database holds: a two-int advisory
#: lock shows in ``pg_locks`` as its two ints, with ``objsubid`` 2.
_CLAIMED = text(
    """
    SELECT batch.id FROM unnest(:ids) AS batch (id)
    WHERE EXISTS (
        SELECT 1 FROM pg_locks
        JOIN pg_database ON pg_database.oid = pg_locks.database
        WHERE pg_database.datname = current_database()
          AND pg_locks.locktype = 'advisory'
          AND pg_locks.objsubid = 2
          AND pg_locks.granted
          AND pg_locks.classid = hashtext(:namespace)::oid
          AND pg_locks.objid = hashtext(batch.id)::oid
    )
    """
).bindparams(bindparam("ids", type_=ARRAY(String)))


async def appending_batches(
    session: AsyncSession, sample_batch_ids: Iterable[str]
) -> set[str]:
    """
    The batches samples are being appended to from their recipe right now.

    It looks and takes nothing, so it never makes an append find its batch
    claimed, as trying the claim would.

    :param session: The session to ask in.
    :param sample_batch_ids: The batches asked about.
    """
    return set(
        await session.scalars(
            _CLAIMED,
            {"ids": list(sample_batch_ids), "namespace": _RECIPE_CLAIM_NAMESPACE},
        )
    )


async def _release(session, sample_batch_id: str, acquired: bool) -> None:
    """Unlock the claim when it was taken, and close the session whatever the
    unlock does; a connection whose unlock raised is invalidated, so it never
    goes back to the pool still holding the claim."""
    try:
        if acquired:
            await session.execute(
                select(func.pg_advisory_unlock(*_key(sample_batch_id)))
            )
    except BaseException:
        await session.invalidate()
        raise
    finally:
        await session.close()
