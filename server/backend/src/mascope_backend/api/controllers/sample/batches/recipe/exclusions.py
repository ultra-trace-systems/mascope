"""
A copy deleted from a batch built from a filter stays out of it.

The documented habit is to build a batch and delete what does not belong
(``docs/dev/sample_filters_and_metadata.md``, section 4.3, "Exclusions"). A
refresh must not bring those samples back, so deleting a copy that carries an
origin key records the key in its batch's recipe, under ``excluded``; the
refresh preview counts them and offers them back.

Its own module, with nothing of the copy path in it: the sample delete calls
it, and the recipe's service imports the copy path.
"""

from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.db import SampleBatch, SampleItem


async def record_exclusions(session: AsyncSession, items: Iterable[SampleItem]) -> None:
    """Add the origin keys of *items*, about to be deleted, to their batches'
    exclusion lists.

    Only a batch with a recipe keeps one: a batch built by hand stays as it is.
    The stored recipe is edited as stored, not read through its model, so a
    recipe no longer readable never fails a delete. Each batch row is locked
    for the caller's transaction, so an exclusion and a recipe edit at once
    cannot lose either's write.

    :param session: The transaction the items are deleted in; it commits the
        exclusions with the delete.
    :param items: The items about to be deleted.
    """
    keys: dict[str, set[str]] = defaultdict(set)
    for item in items:
        if item.origin_key is not None:
            keys[item.sample_batch_id].add(item.origin_key)
    if not keys:
        return
    batches = await session.scalars(
        select(SampleBatch)
        .where(
            SampleBatch.sample_batch_id.in_(keys),
            SampleBatch.source_filter.is_not(None),
        )
        .with_for_update()
    )
    for batch in batches:
        recipe = dict(batch.source_filter)
        excluded = set(recipe.get("excluded") or [])
        recipe["excluded"] = sorted(excluded | keys[batch.sample_batch_id])
        batch.source_filter = recipe
