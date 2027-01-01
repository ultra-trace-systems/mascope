from fastapi import APIRouter, BackgroundTasks, Depends, Query

from mascope_backend.api.controllers.sample.batches.recipe.schema import (
    BatchFromFilterBody,
    BatchRecipeBody,
    BatchRefreshBody,
)
from mascope_backend.api.controllers.sample.batches.recipe.service import (
    append_from_recipe,
    check_refresh,
    count_new_samples,
    create_batch_from_filter,
    preview_refresh,
    put_batch_recipe,
)
from mascope_backend.api.controllers.sample.batches.sample_batches_controller import (
    copy_sample_batch,
    create_sample_batch,
    delete_sample_batch,
    get_batch_targets,
    get_sample_batch,
    get_sample_batch_peaks,
    get_sample_batches,
    import_sample_items,
    move_sample_batch,
    sample_batch_export_peaks,
    update_sample_batch,
)
from mascope_backend.api.controllers.sample.batches.status.service import (
    update_sample_batch_status,
)
from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.models.sample.batches.sample_batch_pydantic_model import (
    GetSampleBatchesQueryParams,
    GetSampleBatchTargetsQueryParams,
    SampleBatchCopyBody,
    SampleBatchCreate,
    SampleBatchImportSamplesBody,
    SampleBatchMoveBody,
    SampleBatchUpdate,
    SampleBatchUpdateStatusBody,
)
from mascope_backend.api.new.auth.access_rules import locked_access
from mascope_backend.api.new.auth.dependencies import (
    current_active_user,
)
from mascope_backend.api.new.ms2.routes import ms2_batch_router
from mascope_backend.api.new.workspaces.dependencies import (
    check_batch_access_bulk,
    check_dataset_access,
    check_sample_file_instrument_or_item_access_bulk,
    require_batch_role,
)
from mascope_backend.api.routes.sample.batches.export.routes import (
    sample_batches_export_router,
)
from mascope_backend.db import Dataset, SampleBatch
from mascope_backend.db.id import gen_id


sample_batches_router = APIRouter(prefix="/api/sample/batches", tags=["Sample Batches"])
sample_batches_router.include_router(sample_batches_export_router)
sample_batches_router.include_router(ms2_batch_router)


@sample_batches_router.get("")
@api_route(token_access=True)
async def get_sample_batches_route(
    query_params: GetSampleBatchesQueryParams = Query(),
    user=Depends(current_active_user),
):
    """Retrieve a list of sample batches.

    :param query_params: Query parameters for sorting, filtering, and pagination.
    :type query_params: GetSampleBatchesQueryParams
    :param user: The current authenticated user with guest permissions.
    :type user: User
    :return: A dictionary containing total count and list of sample batches.
    :rtype: dict
    """
    await check_dataset_access(query_params.dataset_id, user, "guest")
    return await get_sample_batches(**query_params.model_dump())


@sample_batches_router.get("/{sample_batch_id}")
@api_route(token_access=True)
async def get_sample_batch_route(
    sample_batch_id: str,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("guest")),
):
    """Retrieve details of a specific sample batch by ID.

    :param sample_batch_id: The unique identifier of the sample batch.
    :type sample_batch_id: str
    :param user: The current authenticated user with guest permissions.
    :type user: User
    :return: A dictionary containing the sample batch details.
    :rtype: dict
    """
    return await get_sample_batch(sample_batch_id)


@sample_batches_router.get("/{sample_batch_id}/targets")
@api_route()
async def get_batch_targets_route(
    sample_batch_id: str,
    query_params: GetSampleBatchTargetsQueryParams = Depends(),
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("guest")),
):
    """Retrieve all targets associated with a specific sample batch.

    :param sample_batch_id: ID of the sample batch for which targets are being retrieved
    :type sample_batch_id: str
    :param query_params: Query parameters for deduplication and pagination.
    :type query_params: GetSampleBatchTargetsQueryParams
    :param user: The current authenticated user with guest permissions.
    :type user: User
    :return: A dictionary containing the target collections, compounds, ions, isotopes.
    :rtype: dict
    """
    return await get_batch_targets(sample_batch_id, **query_params.model_dump())


@sample_batches_router.post("")
@api_route(status_code=201)
async def create_sample_batch_route(
    body: SampleBatchCreate,
    user=Depends(current_active_user),
):
    """Create a new sample batch.

    :param body: The data required to create a sample batch.
    :type body: SampleBatchCreate
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: A dictionary containing the newly created sample batch's details.
    :rtype: dict
    """
    await check_dataset_access(body.dataset_id, user, "editor")
    return await create_sample_batch(sample_batch=body, independent_transaction=True)


@sample_batches_router.post("/from-filter")
@api_route(status_code=202)
async def create_sample_batch_from_filter_route(
    body: BatchFromFilterBody,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
):
    """Build an analysis batch from a sample filter, and remember the filter.

    The filter is the finder's (``POST /api/samples/search``), run over the
    acquisition record the caller reads. The batch is made at once in the
    dataset, with the target collections and the filter as its recipe
    (``source_filter``), and the samples are copied into it in the
    background, as a copy of samples is; the copies need matching against
    the batch's collections, and the batch is flagged for it.

    Above ``confirm_above`` samples (100 unless the body says otherwise)
    nothing is made: the answer is a 409 whose detail has the code
    ``confirmation_required`` and the ``count``. Send the same body with
    ``confirm_above`` at or above the count, or null, to build it.

    :return: ``data``, the new batch; ``count``, the samples the filter
        selects; ``process_id``, the copy's process.
    """
    await check_dataset_access(body.dataset_id, user, "editor")
    await locked_access(user, Dataset, body.dataset_id)
    created = await create_batch_from_filter(body=body, user=user)
    process_id = gen_id(8)
    background_tasks.add_task(
        append_from_recipe,
        sample_batch_id=created["data"]["sample_batch_id"],
        user_id=user.id,
        refresh=False,
        independent_transaction=True,
        process_id=process_id,
    )
    return {**created, "process_id": process_id}


@sample_batches_router.get("/refresh/counts")
@api_route()
async def count_sample_batch_refreshes_route(
    dataset_id: str = Query(description="The dataset whose batches are counted."),
    user=Depends(current_active_user),
):
    """Count what a refresh would add to each batch built from a filter.

    One entry per batch of the dataset that has a recipe, with ``new``: the
    count the batch's refresh preview gives the caller, over the acquisition
    record the caller reads, without its samples. A batch whose samples are
    being added from its filter right now is left out until they are in, and
    so is one whose recipe this server cannot read.
    """
    await check_dataset_access(dataset_id, user, "guest")
    return await count_new_samples(dataset_id=dataset_id, user=user)


@sample_batches_router.get("/{sample_batch_id}/refresh")
@api_route()
async def preview_sample_batch_refresh_route(
    sample_batch_id: str,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("guest")),
):
    """Preview a refresh of a batch built from a filter: what it would add.

    The recipe's filter is run again over the acquisition record the caller
    reads. ``new`` is what a refresh appends: the samples it selects whose
    origin key the batch neither holds nor has excluded. ``excluded`` is
    what it selects that the exclusion list keeps out (copies deleted from
    the batch), each with its ``origin_key``, which the refresh's
    ``re_include`` takes. Each has its ``count``, the span of the samples'
    starts and the first 1000 samples. ``changed`` lists the copies whose
    acquisition sample now reads under another ionization mode, a corrected
    chemistry, which a refresh leaves as they are.

    A batch without a recipe answers 409 with the code ``no_recipe``.
    """
    return await preview_refresh(sample_batch_id=sample_batch_id, user=user)


@sample_batches_router.post("/{sample_batch_id}/refresh")
@api_route(status_code=202)
async def refresh_sample_batch_route(
    sample_batch_id: str,
    body: BatchRefreshBody,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Refresh a batch built from a filter: append what its filter adds.

    In the background, the samples the preview calls ``new`` when it runs,
    with those of ``re_include`` taken off the exclusion list first, are
    copied into the batch, which is flagged for matching. A refresh never
    removes a sample, never copies one the batch holds again, and never
    changes a copy.

    409 with the code ``no_recipe`` for a batch without a recipe, and with
    ``append_running`` while samples are being added to it from its filter;
    422 for a key to re-include that the exclusion list does not hold.
    """
    await locked_access(user, SampleBatch, sample_batch_id)
    await check_refresh(sample_batch_id=sample_batch_id, re_include=body.re_include)
    process_id = gen_id(8)
    background_tasks.add_task(
        append_from_recipe,
        sample_batch_id=sample_batch_id,
        user_id=user.id,
        re_include=body.re_include,
        independent_transaction=True,
        process_id=process_id,
    )
    return {"message": "Refreshing the batch, please wait.", "process_id": process_id}


@sample_batches_router.put("/{sample_batch_id}/recipe")
@api_route()
async def put_sample_batch_recipe_route(
    sample_batch_id: str,
    body: BatchRecipeBody,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Set the filter a batch is refreshed from.

    An edit changes what the next refresh adds and removes nothing; the
    exclusion list stays. An analysis batch built by hand gets a recipe, and
    its first refresh appends what the filter selects and it does not hold.

    :return: ``data``, the recipe as stored.
    """
    await locked_access(user, SampleBatch, sample_batch_id)
    return await put_batch_recipe(
        sample_batch_id=sample_batch_id, sample_filter=body.filter, user=user
    )


@sample_batches_router.patch("/status")
@api_route()
async def update_sample_batch_status_route(
    body: SampleBatchUpdateStatusBody,
    user=Depends(current_active_user),
):
    """
    Update the status of multiple sample batches.

    Only batches with different current status
    are updated.

    :param body: Request body containing batch IDs and target status
    :type body: SampleBatchUpdateStatusBody
    :param user: The current authenticated user with editor permissions
    :type user: User
    :return: Update results with count of affected batches and details
    :rtype: dict
    """
    await check_batch_access_bulk(body.sample_batch_ids, user, "editor")
    return await update_sample_batch_status(
        sample_batch_ids=body.sample_batch_ids,
        status=body.status,
        independent_transaction=True,
    )


@sample_batches_router.patch("/{sample_batch_id}")
@api_route(token_access=True)
async def update_sample_batch_route(
    sample_batch_id: str,
    body: SampleBatchUpdate,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Update details of an existing sample batch.

    :param sample_batch_id: The unique identifier of the sample batch to be updated.
    :type sample_batch_id: str
    :param body: The update data for the sample batch.
    :type body: SampleBatchUpdate
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: Update results details
    :rtype: dict
    """
    # Check if locked sample batch - only admins or higher can update
    await locked_access(user, SampleBatch, sample_batch_id, min_role="admin")

    return await update_sample_batch(
        sample_batch_id=sample_batch_id,
        sample_batch_update=body,
        independent_transaction=True,
    )


@sample_batches_router.delete("/{sample_batch_id}")
@api_route(status_code=202, token_access=True)
async def delete_sample_batch_route(
    sample_batch_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Delete a specific sample batch by ID.

    :param sample_batch_id: The unique identifier of the sample batch.
    :type sample_batch_id: str
    :param background_tasks: Background task handler.
    :type background_tasks: BackgroundTasks
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: A dictionary containing a message and process ID.
    :rtype: dict
    """
    # Fetch sample batch to have access to dataset_id and verify sample batch existence
    sample_batch_result = await get_sample_batch(sample_batch_id)
    sample_batch = sample_batch_result.get("data")
    sample_batch_name = sample_batch["sample_batch_name"]

    # Check if locked sample batch - only owners can delete
    await locked_access(user, SampleBatch, sample_batch_id, min_role="owner")

    process_id = gen_id(8)

    background_tasks.add_task(
        delete_sample_batch,
        sample_batch_id=sample_batch_id,
        dataset_id=sample_batch["dataset_id"],
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )

    return {
        "message": f"Deleting batch '{sample_batch_name}', please wait.",
        "process_id": process_id,
    }


@sample_batches_router.post("/{sample_batch_id}/import")
@api_route(status_code=202)
async def import_sample_items_route(
    sample_batch_id: str,
    body: SampleBatchImportSamplesBody,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Import sample items into a specific sample batch.

    :param sample_batch_id: The unique identifier of the sample batch.
    :type sample_batch_id: str
    :param body: Data for importing sample items.
    :type body: SampleBatchImportSamplesBody
    :param background_tasks: Background task handler.
    :type background_tasks: BackgroundTasks
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: A dictionary containing a message and process ID.
    :rtype: dict
    """
    # Can't import to locked sample batch
    await locked_access(user, SampleBatch, sample_batch_id)

    # Ensure that sample_batch_id in path matches sample_batch_id in sample_items
    if any(si.sample_batch_id != sample_batch_id for si in body.sample_items):
        raise ValueError("The sample_batch_id in the route and sample_items must match")

    # Every file the samples are made from is one the caller may read, by the
    # rule PATCH /api/sample/items/{id} applies to a changed file.
    await check_sample_file_instrument_or_item_access_bulk(
        [si.sample_file_id for si in body.sample_items], user, "guest"
    )

    # Verify the existence of sample batch
    sample_batch_result = await get_sample_batch(sample_batch_id)
    sample_batch = sample_batch_result.get("data")
    sample_batch_name = sample_batch["sample_batch_name"]

    process_id = gen_id(8)

    background_tasks.add_task(
        import_sample_items,
        sample_batch_id=sample_batch_id,
        sample_items=body.sample_items,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )
    return {
        "message": (
            f"Importing {len(body.sample_items)} samples to the sample batch "
            f"'{sample_batch_name}', please wait."
        ),
        "process_id": process_id,
    }


@sample_batches_router.post("/{sample_batch_id}/copy")
@api_route(status_code=202, token_access=True)
async def copy_sample_batch_route(
    sample_batch_id: str,
    body: SampleBatchCopyBody,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Copy an existing sample batch to a new dataset.

    A copy of a batch built from a filter keeps the filter and the list of
    samples removed from it, so it refreshes as the original does. Its recipe
    says it was built now, by the caller.

    :param sample_batch_id: The unique identifier of the sample batch to copy.
    :type sample_batch_id: str
    :param body: Data required to copy the sample batch.
    :type body: SampleBatchCopyBody
    :param background_tasks: Background task handler.
    :type background_tasks: BackgroundTasks
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: A dictionary containing a message and process ID.
    :rtype: dict
    """
    # Check ACL on destination dataset before checking lock status
    await check_dataset_access(body.dataset_id, user, "editor")
    # Can't copy to locked dataset
    await locked_access(user, Dataset, body.dataset_id)

    process_id = gen_id(8)

    background_tasks.add_task(
        copy_sample_batch,
        sample_batch_id=sample_batch_id,
        dataset_id=body.dataset_id,
        sample_batch_name=body.sample_batch_name,
        sample_batch_description=body.sample_batch_description,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )
    return {
        "message": f"Copying batch '{body.sample_batch_name}', please wait.",
        "process_id": process_id,
    }


@sample_batches_router.post("/{sample_batch_id}/move")
@api_route(token_access=True)
async def move_sample_batch_route(
    sample_batch_id: str,
    body: SampleBatchMoveBody,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Move a sample batch, with everything in it, into another dataset.

    The batch keeps its ID, its samples, their matches and its collections;
    only the dataset it belongs to changes, in one transaction. Source
    membership (editor) is enforced by require_batch_role, and again on the
    dataset the batch is read in, which the controller re-verifies inside the
    move transaction (closing the TOCTOU window between authorization and
    mutation, as the dataset move does). Locked batches and
    the datasets they leave require global admin, matching batch update and
    dataset move. Target membership (editor) is checked explicitly since the
    target comes from the body, and a locked target takes no batch, as for a
    batch copy.

    :param sample_batch_id: The unique identifier of the sample batch to move.
    :type sample_batch_id: str
    :param body: The move request carrying the target dataset ID.
    :type body: SampleBatchMoveBody
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: A dictionary containing the moved sample batch's details.
    :rtype: dict
    """
    # Locked batches: only global admins can move (consistent with update)
    await locked_access(user, SampleBatch, sample_batch_id, min_role="admin")
    # The dataset it leaves, read once and pinned: checked here, and the
    # controller moves the batch only if it is still there (TOCTOU)
    source_dataset_id = (await get_sample_batch(sample_batch_id))["data"]["dataset_id"]
    await check_dataset_access(source_dataset_id, user, "editor")
    # The dataset it leaves changes too: locked, only global admins
    await locked_access(user, Dataset, source_dataset_id, min_role="admin")
    # Target-side RBAC - body param, so checked explicitly not as a dependency
    await check_dataset_access(body.dataset_id, user, "editor")
    # Can't move into a locked dataset
    await locked_access(user, Dataset, body.dataset_id)

    return await move_sample_batch(
        sample_batch_id=sample_batch_id,
        source_dataset_id=source_dataset_id,
        dataset_id=body.dataset_id,
        independent_transaction=True,
    )


@sample_batches_router.post("/{sample_batch_id}/export_peaks")
@api_route(status_code=202)
async def sample_batch_export_peaks_route(
    sample_batch_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Export peak data for a specific sample batch.

    :param sample_batch_id: The unique identifier of the sample batch.
    :type sample_batch_id: str
    :param background_tasks: Background task handler.
    :type background_tasks: BackgroundTasks
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: A dictionary containing a message and process ID.
    :rtype: dict
    """
    # Verify the existence of sample batch
    sample_batch_result = await get_sample_batch(sample_batch_id)
    sample_batch = sample_batch_result.get("data")
    sample_batch_name = sample_batch["sample_batch_name"]

    process_id = gen_id(8)

    background_tasks.add_task(
        sample_batch_export_peaks,
        sample_batch_id=sample_batch_id,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )
    return {
        "message": f"Exporting peak data for batch '{sample_batch_name}', please wait.",
        "process_id": process_id,
    }


# POST, not GET: this enqueues background peak aggregation, and the
# SameSite=lax auth cookie rides on cross-site top-level GET navigations - as
# a GET, a crafted link could spawn the work with a signed-in user's ambient
# credentials. Companion to the other enqueue/export routes converted here.
@sample_batches_router.post("/{sample_batch_id}/peaks")
@api_route(status_code=202)
async def get_sample_batch_peaks_route(
    sample_batch_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
    membership=Depends(require_batch_role("editor")),
):
    """Get batch peaks.

    Average peaks are collected from all samples in the batch.
    The peaks are aligned, then total heights are computed if the instrument is orbi
    and total areas if the instrument is tof.

    :param sample_batch_id: The unique identifier of the sample batch.
    :type sample_batch_id: str
    :param background_tasks: Background task handler.
    :type background_tasks: BackgroundTasks
    :param user: The current authenticated user with editor permissions.
    :type user: User
    :return: A dictionary containing a message and process ID.
    :rtype: dict
    """
    # Verify the existence of sample batch
    await get_sample_batch(sample_batch_id)

    process_id = gen_id(8)

    background_tasks.add_task(
        get_sample_batch_peaks,
        sample_batch_id=sample_batch_id,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )

    return {
        "message": f"Aggregating peaks for the batch '{sample_batch_id}', please wait.",
        "process_id": process_id,
    }
