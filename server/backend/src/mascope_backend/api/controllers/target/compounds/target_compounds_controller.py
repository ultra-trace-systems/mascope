import asyncio
from collections.abc import Iterable
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.api.controllers.sample.batches.status.service import (
    update_sample_batch_status,
)
from mascope_backend.api.controllers.target.collections.lib.util import (
    calibrated_batch_ids,
)
from mascope_backend.api.controllers.target.compounds.target_compound_identity import (
    check_inchi_formula,
)
from mascope_backend.api.controllers.target.ions.target_ions_controller import (
    create_target_ions,
)
from mascope_backend.api.controllers.target.lib.fetch.target_compounds_fetch import (
    fetch_compound_collections_and_batches,
)
from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.lib.sorting import count_rows, order_by_clauses
from mascope_backend.api.models.target.compounds.target_compound_pydantic_model import (
    TargetCompoundBase,
    TargetCompoundSortColumn,
    TargetCompoundUpdate,
)
from mascope_backend.api.new.workspaces.dependencies import (
    WorkspaceScope,
    where_collection_visible,
)
from mascope_backend.db import (
    IonizationMechanism,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    async_session,
    owned_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.socket.records.service import emit_record_reload
from mascope_file.string import norm


# The structure identity of a compound (FAIR I3): written together, cleared
# together when a formula change makes the row another substance.
_IDENTITY_FIELDS = ("inchikey", "inchi", "smiles")


# TODO_target_compound_management refactor to use same strucutre as other controllers


@api_controller()
async def get_target_compounds(
    target_compound_name: Optional[str] = None,
    target_compound_formula: Optional[str] = None,
    sample_batch_id: Optional[str] = None,
    target_collection_id: Optional[str] = None,
    show_target_collection: bool = False,
    accessible_workspace_ids: WorkspaceScope | None = None,
    sort: str = None,
    order: str = None,
    page: int | None = None,
    limit: int | None = None,
) -> dict:
    """
    Retrieves a list of target compounds optionally filtered by name, formula, sample batch,
    or target collection ID. The results can include related collection data, be sorted,
    and paginated according to the provided parameters.

    Steps:
    1. Construct the initial query based on the TargetCompound model.
    2. Apply filters for compound name and formula if provided.
    3. Extend the query to include related collections if required by filters or flags.
    4. Count the total results for pagination, before sorting.
    5. Apply sorting if specified.
    6. Apply pagination settings and execute the query.
    7. Format the fetched data into a list of dictionaries for the response.

    :param target_compound_name: Filter compounds by their name, defaults to None.
    :type target_compound_name: str | None, optional
    :param target_compound_formula: Filter compounds by their chemical formula, defaults to None.
    :type target_compound_formula: str | None, optional
    :param sample_batch_id: Filter compounds associated with a specific sample batch ID, defaults to None.
    :type sample_batch_id: str | None, optional
    :param target_collection_id: Filter compounds associated with a specific target collection ID, defaults to None.
    :type target_collection_id: str | None, optional
    :param show_target_collection: Include target collection data in the response, defaults to False.
    :type show_target_collection: bool, optional
    :param accessible_workspace_ids: With ``show_target_collection``, list only the
        collections of these workspaces and the global ones; ``ALL_WORKSPACES``
        lists every collection (superusers and internal callers). Required with
        ``show_target_collection``: left out, the list raises ``TypeError``.
    :type accessible_workspace_ids: WorkspaceScope | None, optional
    :param sort: Column name to sort by, defaults to None.
    :type sort: str, optional
    :param order: Direction to sort the results ('asc' or 'desc'), defaults to None.
    :type order: str, optional
    :param page: Page number for pagination, defaults to None (no pagination).
    :type page: int | None, optional
    :param limit: Number of items per page, defaults to None (no pagination).
    :type limit: int | None, optional
    :return: A dictionary containing the total number of results, and a list of compounds.
    :rtype: dict
    """
    # Validate pagination parameters
    if (page is None) != (limit is None):
        raise ValueError(
            "Both 'page' and 'limit' must be provided together or both omitted."
        )
    async with async_session() as session:
        # Step 1: Define the main query for target compounds
        stmt = select(TargetCompound)

        # Step 2: Apply name and formula filters
        if target_compound_name:
            stmt = stmt.filter(
                TargetCompound.target_compound_name == target_compound_name
            )
        if target_compound_formula:
            stmt = stmt.filter(
                TargetCompound.target_compound_formula == target_compound_formula
            )

        # Step 3: Adjust the query based non-basic filters
        if sample_batch_id or target_collection_id or show_target_collection:
            stmt = stmt.join(
                TargetCompoundInTargetCollection,
                TargetCompoundInTargetCollection.target_compound_id
                == TargetCompound.target_compound_id,
            ).distinct()

            # Filter compounds by sample_batch_id if specified
            if sample_batch_id:
                stmt = stmt.join(
                    TargetCollectionInSampleBatch,
                    TargetCollectionInSampleBatch.target_collection_id
                    == TargetCompoundInTargetCollection.target_collection_id,
                ).where(
                    TargetCollectionInSampleBatch.sample_batch_id == sample_batch_id
                )
            # Filter compounds by target_collection_id if specified
            if target_collection_id:
                stmt = stmt.filter(
                    TargetCompoundInTargetCollection.target_collection_id
                    == target_collection_id
                )

            # Add the target_collection_id to be shown
            if show_target_collection:
                stmt = stmt.join(
                    TargetCollection,
                    TargetCollection.target_collection_id
                    == TargetCompoundInTargetCollection.target_collection_id,
                )
                # Restrict to collections the caller can see (workspace ACL).
                stmt = where_collection_visible(stmt, accessible_workspace_ids)
                stmt = stmt.add_columns(
                    TargetCompoundInTargetCollection.target_collection_id,
                    TargetCollection.target_collection_name,
                    TargetCollection.target_collection_type,
                )

        # Step 4: Count total results, before ordering (count_rows says why)
        total = await count_rows(session, stmt)

        # Step 5: Apply sorting if specified
        # A paged request is ordered even with no sort, by the row's key, so
        # its pages neither repeat nor skip a row (order_by_clauses says why).
        # With show_target_collection a compound is listed once per
        # collection, so the collection follows its id.
        paged = page is not None and limit is not None
        if sort or paged:
            extra = (
                [TargetCompoundInTargetCollection.target_collection_id]
                if show_target_collection
                else []
            )
            stmt = stmt.order_by(
                *order_by_clauses(
                    TargetCompound, sort, order, TargetCompoundSortColumn, extra
                )
            )

        # Step 6: Apply pagination and execute
        if paged:
            stmt = stmt.offset(page * limit).limit(limit)
        result = await session.execute(stmt)

    # Step 7: Construct the response data
    data = []
    for row in result.all():
        # When show_target_collection is true, include target_collection_id
        compound_data = row.TargetCompound.to_dict()
        if show_target_collection:
            compound_data["target_collection_id"] = row.target_collection_id
            compound_data["target_collection_name"] = row.target_collection_name
            compound_data["target_collection_type"] = row.target_collection_type
        data.append(compound_data)

    return {
        "message": "Target compounds retrieved successfully.",
        "results": total,
        "data": data,
    }


@api_controller()
async def get_target_compound(target_compound_id: str) -> dict:
    """
    Retrieves a single target compound by its unique ID.

    Steps:
    1. Execute a query to fetch the target compound with the specified ID.
    2. Check if the target compound exists. If not, raise a NotFoundException.
    3. Return the target compound's details as a dictionary.

    :param sample_batch_id: Unique identifier of the target compound to retrieve.
    :type sample_batch_id: str
    :raises NotFoundException: If the target compound with the given ID is not found.
    :return: The requested target compound's details.
    :rtype: dict
    """
    async with async_session() as session:
        # Step 1: Fetch target compound by ID
        target_compound = await session.get(TargetCompound, target_compound_id)

        if not target_compound:
            # Step 2: If target compound not found, raise exception
            raise NotFoundException(
                f"Target compound with ID '{target_compound_id}' not found"
            )
    # Step 3: Return target compound details
    return {
        "message": f"Details for target compound '{target_compound.target_compound_name}' retrieved.",
        "data": target_compound.to_dict(),
    }


@api_controller()
async def create_target_compound(
    target_compounds: list[TargetCompoundBase],
    independent_transaction: bool = False,
    session: AsyncSession | None = None,
) -> dict:
    """Create target compounds, and the target ions and isotopes of each new one.

    Each compound sent either reuses a stored compound or is created, matched
    as :func:`_find_stored_compound` says: by InChIKey when the compound sent
    and a stored one both carry one, else by CAS number, then by name and
    formula. A compound sent with an InChIKey never reuses a stored compound
    with another, so isomers that share a name and a formula are kept apart.

    A reused compound keeps its structure identity (InChIKey, InChI, SMILES)
    as it is: one sent with it is not written, and its message log says so.
    Filling a stored compound's identity is *Find structure* in Edit compound.
    A missing CAS number is filled from the compound sent, as before.

    The message log has an entry per compound sent, keyed by its place in the
    request from 1: ``outcome`` is ``"created"`` or ``"reused"``, and
    ``status_code`` 201 or 200 with it.

    :param target_compounds: list of target compounds to create
    :type target_compounds: list[TargetCompoundBase]
    :param independent_transaction: Flag indicating whether the create target compound is an independent transaction, defaults to False
    :type independent_transaction: bool, optional
    :param session: Database session, must be given if not an independent transaction, defaults to None
    :type session: SQLAlchemy.AsyncSession, optional
    :raises HTTPException: 422 when a compound's InChI does not describe its
        formula (``check_inchi_formula``); 409 when a compound's CAS number is
        that of a stored compound with another InChIKey. Either refuses the
        whole call, which writes nothing.
    :return: The id of the compound each one sent resolved to, in their
        order; the compounds created; the stored compounds reused; the
        message log
    :rtype: dict
    """
    async with owned_session(independent_transaction, session) as session:
        # initialize list of targets to return
        target_compound_ids = []
        existing_target_compounds = []
        # initalized lists of targets to create
        target_compounds_to_create = []
        # Initialize message log
        message_log = {}
        # Ionization mechanisms are the same for every compound in this call;
        # fetched once on first need instead of per created compound
        ionization_mechanisms: list[IonizationMechanism] | None = None

        for i, target_compound in enumerate(target_compounds):
            # Initialize messages list
            message_log[i + 1] = {
                "status_code": 0,
                "outcome": None,
                "messages": [],
            }
            # Refuse an identity that is not this formula's before anything is
            # written: the whole call is one transaction and rolls back.
            check_inchi_formula(
                target_compound.inchi, target_compound.target_compound_formula
            )
            # STEP 1: the stored compound this one is, if any. A compound
            # created earlier in this call is in the session already, so a
            # second sending of it reuses the first.
            target_compound_old = await _find_stored_compound(session, target_compound)
            if target_compound_old is None:
                # save the new compound for creation if it doesn't exist
                target_compound = TargetCompound(
                    target_compound_id=gen_id(),
                    target_compound_name=norm(_name_of(target_compound)),
                    target_compound_formula=norm(
                        target_compound.target_compound_formula
                    ),
                    cas_number=(
                        norm(target_compound.cas_number)
                        if target_compound.cas_number
                        else None
                    ),
                    inchikey=target_compound.inchikey,
                    inchi=target_compound.inchi,
                    smiles=target_compound.smiles,
                )

                target_compounds_to_create.append(target_compound)
                target_compound_ids.append(target_compound.target_compound_id)

                message_log[i + 1]["status_code"] = 201
                message_log[i + 1]["outcome"] = "created"
                message_log[i + 1]["messages"].append(
                    f"New target compound with target_compound_id: {target_compound.target_compound_id} created"
                )
            else:
                existing_target_compounds.append(target_compound_old)
                # Check if CAS number update needed
                if (
                    target_compound_old.cas_number is None
                    and target_compound.cas_number is not None
                ):
                    target_compound_old.cas_number = target_compound.cas_number
                    await update_target_compound(
                        [TargetCompoundUpdate(**target_compound_old.to_dict())]
                    )
                identity_message = _unused_identity(
                    target_compound_old, target_compound
                )
                if identity_message:
                    message_log[i + 1]["messages"].append(identity_message)
                target_compound_ids.append(target_compound_old.target_compound_id)

                message_log[i + 1]["status_code"] = 200
                message_log[i + 1]["outcome"] = "reused"
                message_log[i + 1]["messages"].append(
                    f"Existing target compound {target_compound_old.target_compound_name} with target_compound_id: {target_compound_old.target_compound_id} used"
                )
                continue  # as ions & isotopes are already there in this case

            # STEP2: Proceed to creating new target compound record and generating target ions and isotopes for the compound
            # Add the compound to session (before creating ions that reference it)
            session.add(target_compound)

            # Create target ions for the compound
            # Read as rows, not through the listing controller: its response
            # carries fields computed for the API (``shipped``) that are not
            # columns, and the model does not accept them back.
            if ionization_mechanisms is None:
                ionization_mechanisms = (
                    await session.scalars(select(IonizationMechanism))
                ).all()

            await create_target_ions(
                target_compound=target_compound,
                ionization_mechanisms=ionization_mechanisms,
                independent_transaction=False,
                session=session,
            )

        if independent_transaction:
            await session.commit()

            # reload target.compound list (compound not in any collections yet)
            await emit_record_reload(record_type="target_compound")
        else:
            await session.flush()

        return {
            "target_compound_ids": target_compound_ids,
            "created_compounds": target_compounds_to_create,
            "existing_compounds": existing_target_compounds,
            "message_logs": message_log,
        }


def compound_outcomes(result: dict) -> list[dict]:
    """What a create did with each compound sent, in the order they were sent.

    :param result: What :func:`create_target_compound` answered.
    :return: One ``{"target_compound_id", "outcome"}`` per compound sent:
        the id it resolved to, and ``"created"`` or ``"reused"``.
    """
    logs = result["message_logs"]
    return [
        {"target_compound_id": compound_id, "outcome": logs[i + 1]["outcome"]}
        for i, compound_id in enumerate(result["target_compound_ids"])
    ]


def _name_of(compound: TargetCompoundBase | TargetCompoundUpdate) -> str:
    """The name a compound sent carries, a null read as no name.

    The name field is nullable, and ``norm`` takes a string: a create that
    sends ``null`` stores the empty string it would store for a name left
    out, and an update that clears the name while changing the formula
    recreates the compound with no name.
    """
    return compound.target_compound_name or ""


async def _find_stored_compound(
    session: AsyncSession, incoming: TargetCompoundBase
) -> TargetCompound | None:
    """The stored compound a compound sent for creation is, if any.

    In this order:

    1. Sent with an InChIKey: a stored compound with that key. A stored
       compound with another key is never this one, whatever its name,
       formula or CAS number say.
    2. Sent with a CAS number: a stored compound with that number. One CAS
       number names one substance, so a stored compound with that number and
       another InChIKey contradicts the one sent, and the call is refused.
    3. A stored compound of the name and the formula sent, case aside, but
       for one whose InChIKey differs from the one sent.

    Among several of one step, the first by id, so the choice is stable.

    :param session: The call's session; it sees the compounds created earlier
        in the call.
    :param incoming: The compound sent.
    :raises HTTPException: 409 on the CAS contradiction, naming both compounds.
    :return: The stored compound, or None when the compound is new.
    """
    key = incoming.inchikey

    async def first(*conditions) -> TargetCompound | None:
        return await session.scalar(
            select(TargetCompound)
            .where(*conditions)
            .order_by(TargetCompound.target_compound_id)
            .limit(1)
        )

    if key:
        same_key = await first(TargetCompound.inchikey == key)
        if same_key is not None:
            return same_key
    # Without a key of its own, or with one no stored compound has: a stored
    # compound with another key is another substance.
    other_key = (
        and_(TargetCompound.inchikey.is_not(None), TargetCompound.inchikey != key)
        if key
        else None
    )
    if incoming.cas_number:
        same_cas = TargetCompound.cas_number == norm(incoming.cas_number)
        if other_key is not None:
            contradicting = await first(same_cas, other_key)
            if contradicting is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"The compound '{incoming.target_compound_name}' "
                        f"({incoming.target_compound_formula}, InChIKey {key}) "
                        f"has the CAS number {norm(incoming.cas_number)} of the "
                        f"stored compound '{contradicting.target_compound_name}' "
                        f"({contradicting.target_compound_formula}, InChIKey "
                        f"{contradicting.inchikey}, id "
                        f"{contradicting.target_compound_id}). One CAS number "
                        "names one substance: correct the CAS number or the "
                        "InChIKey."
                    ),
                )
        found = await first(same_cas)
        if found is not None:
            return found
    same_name_and_formula = and_(
        func.lower(TargetCompound.target_compound_formula)
        == norm(incoming.target_compound_formula, lower=True),
        func.lower(TargetCompound.target_compound_name)
        == norm(_name_of(incoming), lower=True),
    )
    if key:
        return await first(same_name_and_formula, TargetCompound.inchikey.is_(None))
    return await first(same_name_and_formula)


def _unused_identity(
    existing: TargetCompound, incoming: TargetCompoundBase
) -> str | None:
    """Say so when a reused compound did not take the identity sent with it.

    A stored compound keeps its structure identity: a create that reuses it
    writes none, whether the stored compound has one or not. Its InChIKey,
    InChI and SMILES are changed in Edit compound, where *Find structure*
    fills them from the reference lists. A compound reused by the InChIKey
    sent is that structure, so nothing goes unsaid.

    :param existing: The stored compound the create reused.
    :param incoming: The compound the create sent.
    :return: A line for the message log when an identity was sent and not
        used, else None.
    """
    if not any(getattr(incoming, field) for field in _IDENTITY_FIELDS):
        return None
    if incoming.inchikey and incoming.inchikey == existing.inchikey:
        return None
    if any(getattr(existing, field) for field in _IDENTITY_FIELDS):
        return (
            f"Existing target compound {existing.target_compound_id} already "
            "has a structure identity; the one sent was not used"
        )
    return (
        f"Existing target compound {existing.target_compound_id} has no "
        "structure identity, and the one sent was not added to it: give it "
        "one in Edit compound"
    )


async def _flag_compound_batches(
    target_collection_ids: Iterable[str], sample_batch_ids: Iterable[str]
) -> None:
    """Flag the batches a compound's new formula, or its deletion, leaves stale.

    A collection some mode calibrates on is an input of that mode's fits, so
    the batches of its files need the m/z re-fit, attached to the collection
    or not: "recalibrate", as an edit of the collection's compounds sets. The
    other batches matched against the compound's collections lost its match
    rows and get "rematch".

    :param target_collection_ids: The collections that hold the compound.
    :param sample_batch_ids: The batches those collections are attached to.
    """
    recalibrate_ids: set[str] = set()
    for target_collection_id in target_collection_ids:
        recalibrate_ids |= await calibrated_batch_ids(target_collection_id)
    if recalibrate_ids:
        await update_sample_batch_status(
            sorted(recalibrate_ids),
            "recalibrate",
            independent_transaction=True,
        )
    rematch_ids = set(sample_batch_ids) - recalibrate_ids
    if rematch_ids:
        await update_sample_batch_status(
            sorted(rematch_ids),
            "rematch",
            independent_transaction=True,
            never_lower=True,
        )


@api_controller()
async def update_target_compound(
    target_compounds: list[TargetCompoundUpdate],
) -> dict[str, list | dict]:
    """
    Updates multiple target compounds with validation and change tracking.

    Handles formula changes by recreating compounds and re-associating them
    with target collections. Emits appropriate reload events for affected
    collections.

    Steps:
    - Validate each compound exists
    - Check if changes were made
    - Refuse (422) an InChI that does not describe the formula the row will
      have: the new formula when it changes, the stored one otherwise
    - For formula changes: delete old, create new, re-associate collections;
      the new compound has only the structure identity the update gives
    - For other changes: update fields directly
    - Track affected target collections
    - For formula changes: flag the batches calibrated on a collection of the
      compound for recalibration, the others using one for rematch
    - Emit reload events to update UI

    :param target_compounds: List of target compound updates to process
    :type target_compounds: list[TargetCompoundUpdate]
    :return: Dictionary containing categorized compounds and message logs
    :rtype: dict[str, list | dict]
    """
    not_changed_target_compounds = []
    not_updated_target_compounds = []
    existing_target_compounds = []
    updated_target_compounds = []
    affected_target_collection_ids = set()
    reformulated_collection_ids = set()
    reformulated_batch_ids = set()
    message_log = {}
    async with async_session() as session:
        for i, target_compound in enumerate(target_compounds):
            # Initialize message log for this compound
            message_log[i + 1] = {"status_code": 0, "messages": []}

            # Check if target compound exists
            existing_compound = await session.execute(
                select(TargetCompound).where(
                    TargetCompound.target_compound_id
                    == target_compound.target_compound_id
                )
            )
            existing_compound = existing_compound.scalar_one_or_none()

            if not existing_compound:
                message_log[i + 1]["status_code"] = 404
                message_log[i + 1]["messages"].append(
                    f"Target compound not found. ID: {target_compound.target_compound_id}, Name: {target_compound.target_compound_name}"
                )
                continue

            # An InChI sent must describe the formula the row will have: the
            # new one when the formula changes, the stored one otherwise.
            # Raising here leaves the whole request uncommitted.
            if target_compound.inchi is not None:
                check_inchi_formula(
                    target_compound.inchi,
                    target_compound.target_compound_formula
                    or existing_compound.target_compound_formula,
                )

            # Check if target compound was actually edited
            update_data = target_compound.model_dump(exclude_unset=True)
            if all(
                getattr(existing_compound, key, None) == value
                for key, value in update_data.items()
            ):
                not_changed_target_compounds.append(existing_compound)  # no change
                message_log[i + 1]["status_code"] = 304
                message_log[i + 1]["messages"].append(
                    f"No changes in compound {existing_compound.target_compound_name} detected."
                )
                continue  # Skip this compound update, proceed to the next

            # Get affected target collections and batches before any modifications
            (
                compound_batch_ids,
                target_collections_ids,
            ) = await fetch_compound_collections_and_batches(
                target_compound.target_compound_id
            )
            affected_target_collection_ids.update(target_collections_ids)

            # Handle formula changes (requires compound recreation)
            if (
                target_compound.target_compound_formula
                and existing_compound.target_compound_formula
                != target_compound.target_compound_formula
            ):
                # Check if the new formula already exists in other TargetCompound records with the same name
                existing_formula_compound = await session.execute(
                    select(TargetCompound).where(
                        and_(
                            func.lower(TargetCompound.target_compound_formula)
                            == norm(
                                target_compound.target_compound_formula, lower=True
                            ),
                            func.lower(TargetCompound.target_compound_name)
                            == norm(_name_of(target_compound), lower=True),
                        )
                    )
                )
                existing_formula_compound = (
                    existing_formula_compound.scalar_one_or_none()
                )

                if existing_formula_compound:
                    not_updated_target_compounds.append(target_compound)
                    existing_target_compounds.append(existing_formula_compound)
                    message_log[i + 1]["status_code"] = 409
                    message_log[i + 1]["messages"].append(
                        f"The compound with name {target_compound.target_compound_name} and formula {target_compound.target_compound_formula} is already exists as {existing_formula_compound.target_compound_name} (target_compound_id: {existing_formula_compound.target_compound_id}). Use this compound instead of {target_compound.target_compound_name}"
                    )
                    continue  # Skip this compound update, proceed to the next

                # Each collection's optional-anchor mark lives on the link,
                # which the delete below takes with it: read the marks first
                # and carry them onto the new links.
                optional_anchor_by_collection = dict(
                    (
                        await session.execute(
                            select(
                                TargetCompoundInTargetCollection.target_collection_id,
                                TargetCompoundInTargetCollection.optional_anchor,
                            ).where(
                                TargetCompoundInTargetCollection.target_compound_id
                                == target_compound.target_compound_id
                            )
                        )
                    ).all()
                )

                # If compound formula has changed, delete the compound and recreate it with new formula.
                # A different formula is a different substance: the new row
                # takes the structure identity this update gives, if any,
                # never the old row's.
                await delete_target_compound(
                    target_compound_id=target_compound.target_compound_id,
                    independent_transaction=False,
                    session=session,
                )

                # Create new compound with updated formula
                new_compound_result = await create_target_compound(
                    target_compounds=[target_compound],
                    independent_transaction=False,
                    session=session,
                )

                # Process creation result
                if (
                    "created_compounds" in new_compound_result
                    and len(new_compound_result["created_compounds"]) == 1
                ):
                    new_compound = new_compound_result["created_compounds"][0]
                    message_log[i + 1]["status_code"] = 201
                    message_log[i + 1]["messages"].append(
                        f"New target compound '{new_compound.target_compound_name}' created "
                        f"(ID: {new_compound.target_compound_id})"
                    )
                elif (
                    "existing_compounds" in new_compound_result
                    and len(new_compound_result["existing_compounds"]) == 1
                ):
                    new_compound = new_compound_result["existing_compounds"][0]
                    message_log[i + 1]["status_code"] = 200
                    message_log[i + 1]["messages"].append(
                        f"Existing target compound '{new_compound.target_compound_name}' used "
                        f"(ID: {new_compound.target_compound_id})"
                    )

                else:
                    raise HTTPException(
                        status_code=500,
                        detail="Error creating target compound",
                    )

                # Check if the compound already exists in target collections
                existing_target_compound_in_target_collection = await session.execute(
                    select(TargetCompoundInTargetCollection).where(
                        and_(
                            TargetCompoundInTargetCollection.target_compound_id
                            == new_compound.target_compound_id,
                            TargetCompoundInTargetCollection.target_collection_id.in_(
                                target_collections_ids
                            ),
                        )
                    )
                )
                existing_target_compound_in_target_collection = (
                    existing_target_compound_in_target_collection.scalar_one_or_none()
                )

                # Re-add the new compound to target collections if the new compound is not already associated with the target collections
                if not existing_target_compound_in_target_collection:
                    for target_collection_id in target_collections_ids:
                        new_target_compound_in_target_collection = (
                            TargetCompoundInTargetCollection(
                                target_compound_id=new_compound.target_compound_id,
                                target_collection_id=target_collection_id,
                                optional_anchor=optional_anchor_by_collection.get(
                                    target_collection_id, False
                                ),
                            )
                        )
                        session.add(new_target_compound_in_target_collection)
                updated_target_compounds.append(new_compound)
                # The delete+recreate cascade removed every match row derived
                # from the old compound; flag the batches so a refresh
                # recomputes the new formula's ions, and those calibrated on
                # the compound so their files are fitted on the new formula.
                reformulated_collection_ids.update(target_collections_ids)
                reformulated_batch_ids.update(compound_batch_ids)

            else:
                # If compound formula has not changed, just update the fields
                for key, value in update_data.items():
                    setattr(existing_compound, key, value)

                updated_target_compounds.append(existing_compound)
                message_log[i + 1]["status_code"] = 200
                message_log[i + 1]["messages"].append(
                    f"Compound '{existing_compound.target_compound_name}' updated"
                )

        await session.commit()

        # Formula changes wiped match data via cascade and changed what the
        # modes calibrating on the compound fit; flag the affected batches so
        # both are visible and recomputable.
        await _flag_compound_batches(
            reformulated_collection_ids, reformulated_batch_ids
        )

        # -- Emit reload events ---
        reload_events = []

        # 1. Reload for each affected collection (both stores subscribed to same rooms)
        for collection_id in affected_target_collection_ids:
            reload_events.extend(
                [
                    emit_record_reload(
                        record_type="target_collection", room=collection_id
                    ),  # target.collection store detailed
                    emit_record_reload(
                        record_type="match_ion", room=collection_id
                    ),  # match.ion store list
                ]
            )

        # 2. Reload compound list globally
        reload_events.append(emit_record_reload(record_type="target_compound"))

        if reload_events:
            await asyncio.gather(*reload_events)

        return {
            "not_changed_compounds": not_changed_target_compounds,
            "updated_compounds": updated_target_compounds,
            "not_updated_compounds": not_updated_target_compounds,
            "existing_compounds": existing_target_compounds,
            "message_logs": message_log,
        }


@api_controller()
async def delete_target_compound(
    target_compound_id: str,
    independent_transaction: bool = False,
    session: AsyncSession | None = None,
) -> dict[str, str]:
    """
    Deletes a target compound and emits reload events for affected collections.

    When a compound is deleted, all target collections that contained this
    compound need to reload their ion data. The compound-collection associations
    are automatically removed via cascade delete.

    Steps:
    - Fetch the target compound to verify existence
    - Find all target collections containing this compound
    - Delete the compound (cascade removes associations and match rows)
    - Flag the batches calibrated on those collections for recalibration, and
      the others using them for rematch (standalone deletes only; nested
      callers set the flag themselves)
    - Emit reload events to affected collections

    :param target_compound_id: ID of the target compound to delete
    :type target_compound_id: str
    :param independent_transaction: Whether to manage transaction independently
    :type independent_transaction: bool
    :param session: Optional SQLAlchemy session for nested transactions
    :type session: AsyncSession | None
    :raises NotFoundException: When target compound is not found
    :return: Success message with deleted compound name
    :rtype: dict[str, str]
    """
    async with owned_session(independent_transaction, session) as session:
        # Fetch the target compound
        target_compound = await session.get(TargetCompound, target_compound_id)
        if not target_compound:
            raise NotFoundException(
                f"Target compound with ID '{target_compound_id}' not found"
            )

        # Fetch the target collections where the deleting compound was present
        result = await session.execute(
            select(TargetCompoundInTargetCollection.target_collection_id).filter(
                TargetCompoundInTargetCollection.target_compound_id
                == target_compound_id
            )
        )
        affected_target_collection_ids = result.scalars().all()

        # Resolve the batches using those collections before the delete cascades
        affected_batch_ids: list[str] = []
        if affected_target_collection_ids:
            result = await session.execute(
                select(TargetCollectionInSampleBatch.sample_batch_id)
                .where(
                    TargetCollectionInSampleBatch.target_collection_id.in_(
                        affected_target_collection_ids
                    )
                )
                .distinct()
            )
            affected_batch_ids = result.scalars().all()

        # Delete the compound (associations removed by cascade)
        await session.delete(target_compound)

        if independent_transaction:
            await session.commit()

            # The cascade wiped the compound's match rows in every batch using
            # it, and took a calibrant from the modes calibrating on it; flag
            # those batches. Nested callers (e.g. formula updates) set the
            # flag themselves.
            await _flag_compound_batches(
                affected_target_collection_ids, affected_batch_ids
            )

            # Emit reload events
            reload_events = []

            # 1. Reload for each affected collection (both stores subscribed to same rooms)
            for collection_id in affected_target_collection_ids:
                reload_events.extend(
                    [
                        emit_record_reload(
                            record_type="target_collection", room=collection_id
                        ),  # target.collection store detailed
                        emit_record_reload(
                            record_type="match_ion", room=collection_id
                        ),  # match.ion store list
                    ]
                )

            # 2. Reload compound list globally
            reload_events.append(emit_record_reload(record_type="target_compound"))
            if reload_events:
                await asyncio.gather(*reload_events)
        else:
            await session.flush()

        return {
            "message": f"Target compound '{target_compound.target_compound_name}' was deleted.",
        }
