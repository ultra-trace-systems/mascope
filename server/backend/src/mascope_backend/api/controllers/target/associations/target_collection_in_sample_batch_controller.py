from sqlalchemy import (
    select,
)

from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.sorting import count_rows, order_by_clauses
from mascope_backend.api.models.target.collections.target_collection_pydantic_model import (
    TargetCollectionInSampleBatchSortColumn,
)
from mascope_backend.api.new.workspaces.dependencies import (
    WorkspaceScope,
    where_collection_batch_reachable,
)
from mascope_backend.db import TargetCollectionInSampleBatch, async_session


@api_controller()
async def get_target_collections_in_sample_batch(
    *,
    batch_scope: WorkspaceScope,
    sample_batch_id: str | None = None,
    target_collection_id: str | None = None,
    sort: str | None = None,
    order: str | None = None,
    page: int | None = None,
    limit: int | None = None,
):
    """List which target collections are associated with which sample batches.

    :param batch_scope: List and count only the associations whose batch is in
        these workspaces (``collection_batch_scope``); ``ALL_WORKSPACES`` lists
        them all. Required: left out, the list raises ``TypeError``.
    :param sample_batch_id: Only this batch's associations.
    :param target_collection_id: Only this collection's associations.
    :param sort: Column to sort by.
    :param order: Sorting order, ``asc`` or ``desc``.
    :param page: Page number, given together with ``limit``.
    :param limit: Number of associations per page.
    :return: The total count and the associations' ids.
    """
    # Validate pagination parameters
    if (page is None) != (limit is None):
        raise ValueError(
            "Both 'page' and 'limit' must be provided together or both omitted."
        )
    async with async_session() as session:
        stmt = select(TargetCollectionInSampleBatch)

        if sample_batch_id:
            stmt = stmt.filter(
                TargetCollectionInSampleBatch.sample_batch_id == sample_batch_id
            )

        if target_collection_id:
            stmt = stmt.filter(
                TargetCollectionInSampleBatch.target_collection_id
                == target_collection_id
            )

        stmt = where_collection_batch_reachable(stmt, batch_scope)

        # Count before ordering: a count needs no order, and counting an
        # ordered statement sorts every row it keeps.
        total = await count_rows(session, stmt)

        # The key is both ids: either alone repeats across rows.
        # A paged request is ordered even with no sort, by the row's key, so
        # its pages neither repeat nor skip a row (order_by_clauses says why).
        paged = page is not None and limit is not None
        if sort or paged:
            stmt = stmt.order_by(
                *order_by_clauses(
                    TargetCollectionInSampleBatch,
                    sort,
                    order,
                    TargetCollectionInSampleBatchSortColumn,
                )
            )

        # Get paginated results
        if paged:
            stmt = stmt.offset(page * limit).limit(limit)
        result = await session.execute(stmt)
        target_collections_in_sample_batch = result.scalars().all()

        return {
            "message": "Target collections in sample batch retrieved successfully.",
            "results": total,
            "data": [
                target_collection_in_sample_batch.to_dict()
                for target_collection_in_sample_batch in target_collections_in_sample_batch
            ],
        }
