import asyncio

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import set_committed_value

from mascope_backend.api.controllers.sample.batches.status.service import (
    update_sample_batch_status,
)
from mascope_backend.api.controllers.target.collections.lib.util import (
    detect_target_collection_changes,
    validate_batch_scope_for_collection,
    validate_scope_change,
)
from mascope_backend.api.controllers.target.compounds.target_compounds_controller import (
    compound_outcomes,
    create_target_compound,
    delete_target_compound,
)
from mascope_backend.api.controllers.target.lib.fetch.target_collections_fetch import (
    fetch_target_collection,
    validate_sample_batches_for_collection,
)
from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
)
from mascope_backend.api.lib.sorting import count_rows, order_by_clauses
from mascope_backend.api.models.target.collections.target_collection_pydantic_model import (
    TargetCollectionCreate,
    TargetCollectionRead,
    TargetCollectionSortColumn,
    TargetCollectionUpdate,
)
from mascope_backend.api.new.ionization.modes.versions import (
    held_by_earlier_versions,
    lineage,
    still_held,
)
from mascope_backend.api.new.reference.service import (
    active_versions,
    reference_update_available,
)
from mascope_backend.api.new.workspaces.dependencies import (
    WorkspaceScope,
    reachable_collection_batch_ids,
    where_collection_batch_reachable,
    where_collection_visible,
)
from mascope_backend.db import (
    IonizationMode,
    SampleBatch,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    async_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.runtime import runtime
from mascope_backend.socket.records.service import (
    emit_record_reload,
)


# How many unknown ids a refusal names in its message; the rest are counted.
_MISSING_IDS_SHOWN = 10


async def read_target_collections(
    target_collections: list[TargetCollection],
) -> list[dict]:
    """Serialize collections for the read routes, with their reference status.

    Each collection's columns, ``reference_update_available`` added: whether
    the reference source it was built from has another version active now
    (:func:`reference_update_available`). The active versions are read once,
    and only when a collection is list-backed.

    :param target_collections: The collections to serialize.
    :return: One :class:`TargetCollectionRead` dump per collection, in order.
    """
    names = {
        collection.reference_source_name
        for collection in target_collections
        if collection.reference_source_name is not None
    }
    active = await active_versions(names)
    return [
        TargetCollectionRead.model_validate(
            {
                **collection.to_dict(),
                "reference_update_available": reference_update_available(
                    collection.reference_source_name,
                    collection.reference_source_version,
                    active,
                ),
            }
        ).model_dump()
        for collection in target_collections
    ]


async def calibrated_batch_ids(target_collection_id: str) -> set[str]:
    """The batches whose files a mode calibrates on this collection.

    The batches holding samples under any version of a mode whose current
    version names the collection its calibration collection. A sample an
    earlier version left on its version moves onto the current one when it is
    re-processed, so it is calibrated on this collection then too, as the
    ionization mode edit reads it (``api/new/ionization/modes/service.py``).
    A mode whose current version calibrates on another collection is not
    counted: its batches were flagged when the mode was pointed away.

    :param target_collection_id: The collection.
    :return: The batch ids, empty when no mode calibrates on it.
    """
    async with async_session() as session:
        mode_ids = (
            (
                await session.execute(
                    select(IonizationMode.ionization_mode_id).where(
                        IonizationMode.calibration_collection_id
                        == target_collection_id,
                        IonizationMode.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        versions = set()
        for mode_id in mode_ids:
            versions.update(await lineage(session, mode_id))
        if not versions:
            return set()
        return set(
            (
                await session.execute(
                    select(SampleItem.sample_batch_id)
                    .where(SampleItem.ionization_mode_id.in_(versions))
                    .distinct()
                )
            )
            .scalars()
            .all()
        )


async def verify_target_compound_ids(target_compound_ids: list[str]) -> list[str]:
    """
    Return the distinct given compound ids, refusing any the library lacks.

    The collection's compound list is replaced by what a request names, so an
    unknown id dropped quietly would remove compounds no one meant to remove: a
    list of stale ids alone would empty the collection.

    :param target_compound_ids: The compound ids a request names
    :type target_compound_ids: list[str]
    :raises ApiException: 422 naming the ids no ``TargetCompound`` has
    :return: The ids, each once
    :rtype: list[str]
    """
    requested = list(dict.fromkeys(target_compound_ids))
    if not requested:
        return []
    async with async_session() as session:
        existing = set(
            (
                await session.execute(
                    select(TargetCompound.target_compound_id).where(
                        TargetCompound.target_compound_id.in_(requested)
                    )
                )
            ).scalars()
        )
    missing = [cid for cid in requested if cid not in existing]
    if missing:
        shown = ", ".join(f"'{cid}'" for cid in missing[:_MISSING_IDS_SHOWN])
        more = len(missing) - _MISSING_IDS_SHOWN
        msg = (
            f"{len(missing)} target compound ID(s) not found: {shown}"
            + (f" and {more} more" if more > 0 else "")
            + ". Nothing was changed."
        )
        # No log here: the raised ApiException is logged by the pipeline
        raise ApiException(
            user_message=msg,
            tech_message={"missing_target_compound_ids": missing},
            status_code=422,
        )
    return requested


@api_controller()
async def get_target_collections(
    target_collection_name: str | None = None,
    sample_batch_id: str | None = None,
    target_collection_type: list[str] | None = None,
    workspace_id: str | None = None,
    accessible_workspace_ids: WorkspaceScope | None = None,
    sort: str | None = None,
    order: str | None = None,
    page: int | None = None,
    limit: int | None = None,
) -> dict:
    """
    Retrieves a paginated list of target collections, optionally sorted by a specified
    column in either ascending or descending order.

    Steps:
    - Construct a SQLAlchemy query to select all target collections.
    - Apply filtering if specified by the parameters.
    - Apply sorting if specified by the sort and order parameters.
    - Apply pagination based on the page and limit parameters.
    - Execute the query to fetch the results.
    - Convert the results into a list of dictionaries for JSON serialization.

    :param target_collection_name: The name of the target collection for which you want
                                   to fetch the target collections, defaults to None
    :type target_collection_name: str | None, optional
    :param sample_batch_id: Filter collections associated with a specific sample batch
                            ID, defaults to None.
    :type sample_batch_id: str | None, optional
    :param workspace_id: Filter collections by workspace ID. Null-workspace (global)
                         collections are always included. Defaults to None.
    :type workspace_id: str | None, optional
    :param accessible_workspace_ids: List only the collections of these workspaces
        and the global ones; ``ALL_WORKSPACES`` lists every collection
        (superusers and internal callers). Required: left out, the list raises
        ``TypeError``.
    :type accessible_workspace_ids: WorkspaceScope
    :param target_collection_type: Filter by target collection types, can specify
    multiple types, defaults to None
    :type target_collection_type: list[str] | None, optional
    :param sort:  Column to sort by, defaults to "sample_item_utc_created"
    :type sort: str | None, optional
    :param order: Sorting order ('asc' for ascending, 'desc' for descending), defaults
                  to "asc"
    :type order: str | None, optional
    :param page: Page number for pagination, defaults to None (no pagination).
    :type page: int | None, optional
    :param limit: Number of items per page, defaults to None (no pagination).
    :type limit: int | None, optional
    :return: A dictionary with the total count and a list of target collections.
    :rtype: dict
    """
    # Validate pagination parameters
    if (page is None) != (limit is None):
        raise ValueError(
            "Both 'page' and 'limit' must be provided together or both omitted."
        )
    async with async_session() as session:
        stmt = select(TargetCollection)

        # Apply filters if specified
        if target_collection_name:
            stmt = stmt.where(
                TargetCollection.target_collection_name == target_collection_name
            )

        if sample_batch_id:
            stmt = stmt.join(
                TargetCollectionInSampleBatch,
                TargetCollectionInSampleBatch.target_collection_id
                == TargetCollection.target_collection_id,
            ).where(TargetCollectionInSampleBatch.sample_batch_id == sample_batch_id)

        if target_collection_type:
            stmt = stmt.where(
                TargetCollection.target_collection_type.in_(target_collection_type)
            )

        if workspace_id:
            stmt = stmt.where(
                or_(
                    TargetCollection.workspace_id == workspace_id,
                    TargetCollection.workspace_id.is_(None),
                )
            )

        # Restrict to collections the caller can see (workspace ACL).
        stmt = where_collection_visible(stmt, accessible_workspace_ids)

        # Get total count for pagination, before ordering (count_rows says why)
        total = await count_rows(session, stmt)

        # Apply sorting if specified
        # A paged request is ordered even with no sort, by the row's key, so
        # its pages neither repeat nor skip a row (order_by_clauses says why).
        paged = page is not None and limit is not None
        if sort or paged:
            stmt = stmt.order_by(
                *order_by_clauses(
                    TargetCollection, sort, order, TargetCollectionSortColumn
                )
            )

        # Apply pagination
        if paged:
            stmt = stmt.offset(page * limit).limit(limit)
        result = await session.execute(stmt)
        target_collections = result.scalars().all()

        return {
            "message": "Target collections retrieved successfully.",
            "results": total,
            "data": await read_target_collections(target_collections),
        }


@api_controller()
async def get_target_collection(
    target_collection_id: str, batch_scope: WorkspaceScope
) -> dict:
    """
    Retrieves a detailed targert collection by its unique ID.

    Steps:
    1. Initialize a database session and construct a query to fetch the target
       collection by the specified ID, including associated target compounds.
    2. Execute the query and retrieve the first result.
    3. Check if the target collection exists. If not, raise a NotFoundException.
    4. Convert the target collection and its associations (target compounds, and the
       sample batches in ``batch_scope``) to dictionaries.
    5. Return the target collection's details as a dictionary.

    :param target_collection_id: Unique identifier of the target collection to retrieve.
    :type target_collection_id: str
    :param batch_scope: List and count only the associated batches of these
        workspaces (``collection_batch_scope``); ``ALL_WORKSPACES`` lists them
        all. Required: a global collection is read by everyone and used in
        workspaces its reader is no member of.
    :type batch_scope: WorkspaceScope
    :raises NotFoundException: If the target collection with the given ID is not found.
    :return: The requested target collection's details including associated target
             compounds and sample batches.
    :rtype: dict
    """
    # Step 1: Initialize session and construct query
    async with async_session() as session:
        stmt = (
            select(TargetCollection)
            .options(
                # Load target compounds associated with target collection
                joinedload(TargetCollection.target_compound).joinedload(
                    TargetCompoundInTargetCollection.target_compound
                ),
            )
            .filter(TargetCollection.target_collection_id == target_collection_id)
        )
        # Step 2: Execute query and fetch result
        result = await session.execute(stmt)
        target_collection = result.scalars().first()

        # Step 3: Check for target collection existence
        if not target_collection:
            raise NotFoundException(
                f"Target collection with ID '{target_collection_id}' not found"
            )

        # Step 4: Convert target collection and associations to dictionaries
        (target_collection_dict,) = await read_target_collections([target_collection])

        # Add associated target compounds to the target collection dictionary
        target_compounds = [
            tc.target_compound.to_dict() for tc in target_collection.target_compound
        ]

        # Add the associated sample batches the caller can reach
        batch_rows = await session.execute(
            where_collection_batch_reachable(
                select(
                    SampleBatch.dataset_id,
                    SampleBatch.sample_batch_id,
                    SampleBatch.sample_batch_name,
                )
                .join(
                    TargetCollectionInSampleBatch,
                    TargetCollectionInSampleBatch.sample_batch_id
                    == SampleBatch.sample_batch_id,
                )
                .where(
                    TargetCollectionInSampleBatch.target_collection_id
                    == target_collection_id
                ),
                batch_scope,
            )
        )
        sample_batches = [dict(row) for row in batch_rows.mappings()]

        target_collection_dict["optional_anchor_compound_ids"] = sorted(
            tc.target_compound_id
            for tc in target_collection.target_compound
            if tc.optional_anchor
        )
        target_collection_dict["target_compounds_count"] = len(target_compounds)
        target_collection_dict["sample_batches_count"] = len(sample_batches)
        target_collection_dict["target_compounds"] = target_compounds
        target_collection_dict["sample_batches"] = sample_batches

        # Step 5: Return target collection details
        return {
            "message": (
                "Details for target collection "
                f"'{target_collection.target_collection_name}' retrieved."
            ),
            "data": target_collection_dict,
        }


@api_controller()
async def create_target_collection(
    target_collection_create: TargetCollectionCreate,
    independent_transaction: bool = False,
) -> dict:
    """
    Creates a new target collection with associated compounds and sample batches.
    Affected sample batches are set to "rematch" status.

    Steps:
    1. Validate sample batch type constraints
    2. Verify the given target compound IDs: an unknown one refuses the request
    3. Create new target compounds if provided
    4. Create new target collection with basic fields
    5. Associate compounds and sample batches with the collection
    6. Set rematch status for affected sample batches
    7. Emit appropriate reload events

    :param target_collection_create: Data for creating the new target collection
    :type target_collection_create: TargetCollectionCreate
    :param independent_transaction: Controls transaction and sio event behavior
    :type independent_transaction: bool
    :return: Created target collection data with success message
    :rtype: dict
    """
    # Unpack create fields
    sample_batch_ids = target_collection_create.sample_batch_ids or []
    target_compound_ids = target_collection_create.target_compound_ids or []
    target_compounds_to_create = target_collection_create.target_compounds_create or []

    # Step 1: Validate sample batch type and scope constraints
    if sample_batch_ids:
        await validate_sample_batches_for_collection(
            sample_batch_ids=sample_batch_ids,
            target_collection_type=target_collection_create.target_collection_type,
        )
        await validate_batch_scope_for_collection(
            sample_batch_ids=sample_batch_ids,
            workspace_id=target_collection_create.workspace_id,
        )

    # Step 2: Refuse compound IDs the library does not have, before anything
    # is created
    verified_target_compound_ids = await verify_target_compound_ids(target_compound_ids)

    # Step 3: Create new target compounds if provided
    created_target_compound_ids = []
    outcomes = []
    if target_compounds_to_create:
        compounds_result = await create_target_compound(
            target_compounds=target_compounds_to_create,
            independent_transaction=True,
        )
        created_target_compound_ids = compounds_result.get("target_compound_ids", [])
        outcomes = compound_outcomes(compounds_result)

    # Combine all (created and added) compound IDs
    # Empty set is valid - allows creating an empty collection to be
    # populated later via peak assignment or update.
    all_target_compound_ids = set(
        created_target_compound_ids + verified_target_compound_ids
    )

    # Step 4: Create new target collection with associations
    async with async_session() as session:
        # Create the target collection
        new_collection = TargetCollection(
            target_collection_id=gen_id(16),
            target_collection_name=target_collection_create.target_collection_name,
            target_collection_description=target_collection_create.target_collection_description,
            target_collection_type=target_collection_create.target_collection_type,
            workspace_id=target_collection_create.workspace_id,
        )
        session.add(new_collection)

        # Step 5: Associate compounds with the collection
        optional_anchor_ids = set(
            target_collection_create.optional_anchor_compound_ids or ()
        )
        for target_compound_id in all_target_compound_ids:
            session.add(
                TargetCompoundInTargetCollection(
                    target_compound_id=target_compound_id,
                    target_collection_id=new_collection.target_collection_id,
                    optional_anchor=target_compound_id in optional_anchor_ids,
                )
            )

        # Associate sample batches with the collection
        for sample_batch_id in sample_batch_ids:
            session.add(
                TargetCollectionInSampleBatch(
                    target_collection_id=new_collection.target_collection_id,
                    sample_batch_id=sample_batch_id,
                )
            )

        await session.commit()
        await session.refresh(new_collection)

    # Step 6: Set rematch status for affected sample batches
    # Skip when collection is empty - no targets changed
    batch_status_result = None
    if sample_batch_ids and all_target_compound_ids:
        batch_status_result = await update_sample_batch_status(
            sample_batch_ids=sample_batch_ids,
            status="rematch",
            independent_transaction=True,
            never_lower=True,
        )

    # Step 7: Emit reload events
    if independent_transaction:
        # Update target.collection list
        await emit_record_reload(record_type="target_collection")

        # Update match.collection list (MatchBrowser table)
        for batch_id in sample_batch_ids:
            await emit_record_reload(
                record_type="match_collection",
                room=batch_id,
            )

    # Fetch the created collection with associations for return
    created_collection = await fetch_target_collection(
        new_collection.target_collection_id
    )

    # Generate summary message
    message = (
        f"Target collection '{created_collection.target_collection_name}' was created"
    )

    message += _outcomes_message(outcomes)

    if sample_batch_ids and batch_status_result:
        message = f"{message}. {batch_status_result.get('message', '')}"

    runtime.logger.info(message)

    return {
        "status": "success",
        "message": message,
        "data": created_collection,
        "target_compounds_create": outcomes,
    }


@api_controller()
async def update_target_collection(
    target_collection_id: str,
    target_collection_update: TargetCollectionUpdate,
    batch_scope: WorkspaceScope,
    independent_transaction: bool = False,
) -> dict:
    """
    Updates a target collection's basic fields and modifies its associated
    sample batches or target compounds. Changes that affect matching set
    affected batches to "rematch" status; a change of the compounds of a
    collection some ionization mode calibrates on sets the batches of that
    mode's files to "recalibrate" (:func:`calibrated_batch_ids`), as does a
    change of its optional anchors (``optional_anchor_compound_ids``), which
    only a calibration reads.

    Steps:
    1. Fetch existing target collection with associations
    2. Validate new configurations when provided
    3. Verify the given target compound IDs: an unknown one refuses the request
    4. Create new target compounds if provided
    5. Detect changes between current and proposed state
    6. Update collection data and associations
    7. Set recalibrate status for the batches calibrated on the collection,
       rematch status for the other affected sample batches
    8. Emit appropriate reload events based on change types

    :param target_collection_id: ID of the target collection to update
    :type target_collection_id: str
    :param target_collection_update: Updated data for the target collection
    :type target_collection_update: TargetCollectionUpdate
    :param batch_scope: The workspaces whose batches the caller is shown
        (``collection_batch_scope``). ``sample_batch_ids`` replaces the
        associations in it; one outside it is never removed, since the caller
        could not know to name it. ``ALL_WORKSPACES`` replaces the whole list
        (a global admin, a superuser and internal callers).
    :type batch_scope: WorkspaceScope
    :param independent_transaction: Controls transaction and event behavior
    :type independent_transaction: bool
    :raises NotFoundException: When target collection is not found
    :raises ApiException: 422 when a target compound ID is not in the library
    :raises ValueError: When validation fails
    :return: Updated target collection data with success message; of its batch
        associations, those in ``batch_scope``
    :rtype: dict
    """
    # Unpack update fields
    sample_batches_update = target_collection_update.sample_batch_ids
    target_compounds_update = target_collection_update.target_compound_ids
    target_compounds_to_create = target_collection_update.target_compounds_create

    # Step 1: Fetch existing collection with associations
    target_collection_db = await fetch_target_collection(target_collection_id)
    sample_batches_db = {
        association.sample_batch_id for association in target_collection_db.sample_batch
    }

    # Step 1b: Validate scope change against existing batch associations
    if "workspace_id" in target_collection_update.model_fields_set:
        await validate_scope_change(
            target_collection_db, target_collection_update.workspace_id
        )

    # Step 2: Validate sample batch type constraints for new sample batch assignments
    if sample_batches_update is not None:
        # Use new collection type if being updated, otherwise existing
        collection_type = (
            target_collection_update.target_collection_type
            if target_collection_update.target_collection_type
            else target_collection_db.target_collection_type
        )
        await validate_sample_batches_for_collection(
            sample_batch_ids=sample_batches_update,
            target_collection_type=collection_type,
        )
        # Batches must stay within the collection's (possibly updated) workspace
        effective_workspace_id = (
            target_collection_update.workspace_id
            if "workspace_id" in target_collection_update.model_fields_set
            else target_collection_db.workspace_id
        )
        await validate_batch_scope_for_collection(
            sample_batch_ids=sample_batches_update,
            workspace_id=effective_workspace_id,
        )

    # Step 3: Refuse compound IDs the library does not have, before anything
    # is created or replaced
    verified_target_compound_ids = await verify_target_compound_ids(
        target_compounds_update or []
    )

    # Step 4: Create new target compounds if provided
    created_target_compound_ids = []
    outcomes = []
    if target_compounds_to_create and len(target_compounds_to_create) > 0:
        compounds_result = await create_target_compound(
            target_compounds=target_compounds_to_create,
            independent_transaction=True,
        )
        created_target_compound_ids = compounds_result.get("target_compound_ids", [])
        outcomes = compound_outcomes(compounds_result)

    # Step 5: Detect changes between current and proposed state
    updated_compound_ids = None
    if target_compounds_update is not None or target_compounds_to_create:
        updated_compound_ids = set(
            created_target_compound_ids + verified_target_compound_ids
        )

    changes = detect_target_collection_changes(
        target_collection_db,
        target_collection_update,
        updated_compound_ids,
        removable_batch_ids=await reachable_collection_batch_ids(
            target_collection_id, batch_scope
        ),
    )

    # Step 5b: The optional anchors, which are the collection's compounds
    # after the update. Left out of the request, the marks stay as they are.
    optional_anchors_db = {
        link.target_compound_id
        for link in target_collection_db.target_compound
        if link.optional_anchor
    }
    optional_anchors_update = target_collection_update.optional_anchor_compound_ids
    if optional_anchors_update is None:
        optional_anchors = optional_anchors_db
    else:
        optional_anchors = set(optional_anchors_update)
        held_after = (
            updated_compound_ids
            if updated_compound_ids is not None
            else {
                link.target_compound_id for link in target_collection_db.target_compound
            }
        )
        outside = sorted(optional_anchors - held_after)
        if outside:
            raise ApiException(
                user_message=(
                    "optional_anchor_compound_ids names compounds the "
                    "collection does not hold after the update: "
                    + ", ".join(outside[:_MISSING_IDS_SHOWN])
                    + (
                        f" and {len(outside) - _MISSING_IDS_SHOWN} more"
                        if len(outside) > _MISSING_IDS_SHOWN
                        else ""
                    )
                ),
                tech_message={"optional_anchors_not_held": outside},
                status_code=422,
            )
    # Whether the marks of the compounds that stay change. One the update
    # removes goes with its link, and one it adds is marked as it is linked,
    # a compound change of its own.
    kept_compound_ids = (
        updated_compound_ids
        if updated_compound_ids is not None
        else {link.target_compound_id for link in target_collection_db.target_compound}
    )
    optional_anchors_changed = (optional_anchors_db & kept_compound_ids) != (
        optional_anchors & kept_compound_ids
    )

    # Collect all affected sample batches based on change type
    affected_sample_batch_ids = set()

    if changes["compounds"]:
        # For compound changes, all currently associated batches need rematch
        affected_sample_batch_ids.update(sample_batches_db)

    if changes["batches"]:
        # For batch changes, only the batches being added/removed need rematch
        affected_sample_batch_ids.update(changes["batches_to_add"])
        affected_sample_batch_ids.update(changes["batches_to_remove"])

    if any([changes["collection_type"], changes["basic_fields"]]):
        # For basic field changes, all batches (current + new) need rematch
        affected_sample_batch_ids.update(sample_batches_db)
        if changes["batches"] and target_collection_update.sample_batch_ids:
            affected_sample_batch_ids.update(target_collection_update.sample_batch_ids)

    # Step 6: Update collection data and associations
    async with async_session() as session:
        # Re-fetch collection in this session for updates
        target_collection_db = await session.get(
            TargetCollection,
            target_collection_id,
            options=[
                joinedload(TargetCollection.sample_batch),
                joinedload(TargetCollection.target_compound),
            ],
        )
        if not target_collection_db:
            raise NotFoundException(
                f"Target collection '{target_collection_id}' not found"
            )

        # Update basic fields
        basic_fields = target_collection_update.model_dump(
            exclude={
                "target_compound_ids",
                "sample_batch_ids",
                "target_compounds_create",
                "optional_anchor_compound_ids",
            },
            exclude_unset=True,
        )
        for field, value in basic_fields.items():
            if hasattr(target_collection_db, field):
                setattr(target_collection_db, field, value)

        # Update sample batch associations if changed
        if changes["batches"]:
            if changes["batches_to_remove"]:
                await session.execute(
                    delete(TargetCollectionInSampleBatch).where(
                        and_(
                            TargetCollectionInSampleBatch.target_collection_id
                            == target_collection_id,
                            TargetCollectionInSampleBatch.sample_batch_id.in_(
                                changes["batches_to_remove"]
                            ),
                        )
                    )
                )
            for sample_batch_id in changes["batches_to_add"]:
                session.add(
                    TargetCollectionInSampleBatch(
                        target_collection_id=target_collection_id,
                        sample_batch_id=sample_batch_id,
                    )
                )

        # Update target compound associations if changed
        if changes["compounds"]:
            if changes["compounds_to_remove"]:
                await session.execute(
                    delete(TargetCompoundInTargetCollection).where(
                        and_(
                            TargetCompoundInTargetCollection.target_collection_id
                            == target_collection_id,
                            TargetCompoundInTargetCollection.target_compound_id.in_(
                                changes["compounds_to_remove"]
                            ),
                        )
                    )
                )

            for target_compound_id in changes["compounds_to_add"]:
                session.add(
                    TargetCompoundInTargetCollection(
                        target_compound_id=target_compound_id,
                        target_collection_id=target_collection_id,
                        optional_anchor=target_compound_id in optional_anchors,
                    )
                )

        # Mark the optional anchors among the compounds that stay
        if optional_anchors_changed:
            for link in target_collection_db.target_compound:
                if link.target_compound_id in kept_compound_ids:
                    link.optional_anchor = link.target_compound_id in optional_anchors
        await session.commit()
        await session.refresh(target_collection_db)

        post_update_compound_count = len(target_collection_db.target_compound)

    # The answer carries the collection's associations: keep those the
    # caller is shown. Set as loaded, so nothing is written back.
    shown_batch_ids = await reachable_collection_batch_ids(
        target_collection_id, batch_scope
    )
    set_committed_value(
        target_collection_db,
        "sample_batch",
        [
            association
            for association in target_collection_db.sample_batch
            if association.sample_batch_id in shown_batch_ids
        ],
    )

    # Step 7: Set recalibrate and rematch status for affected sample batches
    # TODO_match If collection type changes, all affected batches need new
    # match_collection, match_sample
    needs_rematch = (
        changes["compounds"] or changes["batches"] or changes["collection_type"]
    )

    # Skip rematch when the collection has no compounds and the compound set
    # didn't change in this request (e.g. batches-only update on an empty collection).
    empty_no_op = not changes["compounds"] and post_update_compound_count == 0

    # A collection some mode calibrates on is a calibration's input, not only
    # a match's: a change of its compounds leaves every file of those modes
    # fitted on the old ones, so their batches need the m/z re-fit, which
    # itself ends in a rematch. The stronger "recalibrate", as the mode edit
    # sets when a mode is pointed at another collection. A collection that
    # only matches keeps the rematch.
    # The optional anchors are a calibration's input alone: a change of them
    # moves the bar a fit is held to, and no match
    recalibrate_ids = (
        await calibrated_batch_ids(target_collection_id)
        if changes["compounds"] or optional_anchors_changed
        else set()
    )

    batch_status_results = []
    if recalibrate_ids:
        batch_status_results.append(
            await update_sample_batch_status(
                sample_batch_ids=sorted(recalibrate_ids),
                status="recalibrate",
                independent_transaction=True,
            )
        )
    rematch_ids = affected_sample_batch_ids - recalibrate_ids
    if needs_rematch and rematch_ids and not empty_no_op:
        batch_status_results.append(
            await update_sample_batch_status(
                sample_batch_ids=list(rematch_ids),
                status="rematch",
                independent_transaction=True,  # batches reloads to show rematch status
                never_lower=True,
            )
        )

    # Step 8: Emit reload events based on change types
    reload_events = []

    if independent_transaction:
        # emit target.collection reload if anything changed
        if any(
            [
                changes["compounds"],
                changes["batches"],
                changes["basic_fields"],
                optional_anchors_changed,
            ]
        ):
            reload_events.append(emit_record_reload(record_type="target_collection"))

        # Reload match_collection for affected batches
        if any([changes["batches"], changes["basic_fields"]]):
            reload_events.extend(
                [
                    emit_record_reload("match_collection", room=batch_id)
                    for batch_id in affected_sample_batch_ids
                ]
            )

    # Reload match.ion table data in the target collection
    if changes["compounds"]:
        reload_events.append(
            emit_record_reload(
                record_type="match_ion",
                room=target_collection_id,
            )
        )

    if reload_events:
        await asyncio.gather(*reload_events)

    # Generate summary message
    message = (
        f"Target collection '{target_collection_db.target_collection_name}' was updated"
    )

    message += _outcomes_message(outcomes)

    for batch_status_result in batch_status_results:
        message += f". {batch_status_result.get('message', '')}"

    runtime.logger.info(message)

    return {
        "status": "success",
        "message": message,
        "data": target_collection_db,
        "target_compounds_create": outcomes,
    }


def _outcomes_message(outcomes: list[dict]) -> str:
    """The save message's part on the compounds the request sent to create.

    A compound sent to create may be one the library holds already, which the
    save reuses: it is counted as reused, not as created, so the message says
    what the save did with the rows the collection dialog labelled.

    :param outcomes: :func:`compound_outcomes` of the create.
    :return: ``", N target compounds created, M reused"``, each part only when
        its count is not zero; empty when nothing was sent.
    """
    created = sum(1 for outcome in outcomes if outcome["outcome"] == "created")
    reused = len(outcomes) - created
    message = ""
    if created:
        message += f", {created} target compound{'s' if created != 1 else ''} created"
    if reused:
        message += (
            f", {reused} target compound{'s' if reused != 1 else ''} "
            "already in the library reused"
        )
    return message


@api_controller()
async def delete_target_collection(
    target_collection_id: str,
    delete_orphan_compounds: bool = False,
    independent_transaction: bool = False,
) -> dict:
    """
    Deletes a target collection and optionally its orphan compounds.
    Affected sample batches are set to "rematch" status.

    Steps:
    - Fetch target collection and identify affected batches, compounds and ionization
      modes
    - Identify orphan compounds if deletion is requested
    - Delete the target collection from database
    - Set rematch status for affected sample batches
    - Delete orphan compounds if requested
    - Emit appropriate socket events

    :param target_collection_id: ID of the target collection to delete
    :type target_collection_id: str
    :param delete_orphan_compounds: Whether to delete orphaned compounds
    :type delete_orphan_compounds: bool
    :param independent_transaction: Controls transaction and event behavior
    :type independent_transaction: bool
    :raises NotFoundException: When target collection is not found
    :return: Deletion results with success message
    :rtype: dict
    """
    # -- Fetch target collection and identify affected data --
    target_collection = await fetch_target_collection(target_collection_id)

    affected_sample_batch_ids = {
        assoc.sample_batch_id for assoc in target_collection.sample_batch
    }
    collection_compound_ids = {
        assoc.target_compound_id for assoc in target_collection.target_compound
    }

    # Query ionization modes that reference this collection (deletion not
    # allowed): current versions, and earlier ones samples are bound under. An
    # earlier version no sample holds is history; the delete clears its
    # reference (the foreign key sets it null).
    async with async_session() as session:
        affected_modes_result = await session.execute(
            select(IonizationMode).where(
                or_(
                    IonizationMode.calibration_collection_id == target_collection_id,
                    IonizationMode.diagnostic_collection_id == target_collection_id,
                ),
                still_held(),
            )
        )
        affected_ionization_modes = list(affected_modes_result.scalars())

    # -- Block deletion if collection is used by any ionization mode --
    if affected_ionization_modes:
        mode_names = [
            mode.ionization_mode_name
            for mode in affected_ionization_modes
            if mode.is_active
        ]
        associated = (
            f" because it is associated with ionization modes: {', '.join(mode_names)}."
            if mode_names
            else "."
        )
        raise ValueError(
            f"Cannot delete '{target_collection.target_collection_name}'"
            f"{associated}{held_by_earlier_versions(affected_ionization_modes)}"
        )

    # -- Identify orphan compounds if their deletion is requested --
    orphan_compound_ids = []
    if delete_orphan_compounds and collection_compound_ids:
        async with async_session() as session:
            for compound_id in collection_compound_ids:
                # Check if compound is used in other collections
                other_usage = await session.scalar(
                    select(func.count()).where(
                        and_(
                            TargetCompoundInTargetCollection.target_compound_id
                            == compound_id,
                            TargetCompoundInTargetCollection.target_collection_id
                            != target_collection_id,
                        )
                    )
                )

                if other_usage == 0:
                    orphan_compound_ids.append(compound_id)

    # -- Delete the target collection from database --
    async with async_session() as session:
        collection_to_delete = await session.get(TargetCollection, target_collection_id)
        await session.delete(collection_to_delete)
        await session.commit()

    # -- Set rematch status for affected sample batches --
    # Skip if the deleted collection had no compounds - no targets changed
    batch_status_result = None
    if affected_sample_batch_ids and collection_compound_ids:
        batch_status_result = await update_sample_batch_status(
            sample_batch_ids=list(affected_sample_batch_ids),
            status="rematch",
            independent_transaction=True,
            never_lower=True,
        )

    # -- Delete orphan compounds if requested --
    deleted_compound_count = 0
    if orphan_compound_ids:
        for compound_id in orphan_compound_ids:
            try:
                await delete_target_compound(
                    target_compound_id=compound_id,
                    independent_transaction=True,
                )
                deleted_compound_count += 1
            except ApiException as e:
                # INFO per compound: fires inside a per-item loop
                runtime.logger.info(
                    f"Failed to delete orphan compound {compound_id}: {e.user_message}"
                )

    # -- Emit reload events for independent transactions --
    if independent_transaction:
        # Update target.collection list
        await emit_record_reload(record_type="target_collection")

        # Update match.collection list (MatchBrowser table)
        for batch_id in affected_sample_batch_ids:
            await emit_record_reload(
                record_type="match_collection",
                room=batch_id,
            )

    # -- Build response message --
    message = (
        f"Target collection '{target_collection.target_collection_name}' was deleted"
    )

    if deleted_compound_count > 0:
        message += f", {deleted_compound_count} orphan compounds deleted"

    if affected_sample_batch_ids and batch_status_result:
        message = f"{message}. {batch_status_result.get('message', '')}"

    runtime.logger.info(message)

    return {
        "status": "success",
        "message": message,
    }
