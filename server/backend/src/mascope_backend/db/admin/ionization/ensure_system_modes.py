"""
Seed the ionization chemistry Mascope ships: its mechanisms, its modes, then
their collections.

Every deployment names its chemistries itself, so one reagent is spelled many
ways and nothing can refer to a chemistry as such. A mode carrying a
``system_key`` (:mod:`mascope_backend.ionization_catalogue`) is that name: the
same string on every server, so a method binding has an identity to point at.
And a run searches a channel only where the server holds its mechanism, so
the mechanisms a server holds decide the chemistry its runs search under.
Seeding them makes that the same on every server, a fresh one included, from
its first start.

Three passes, in this order, at every start (:func:`ensure_system_ionization`).
Each is idempotent, and they run in the main process before any worker
starts, so there is nothing to race with.

**Mechanisms** (:func:`ensure_system_ionization_mechanisms`). Each mechanism
the catalogue ships that the server does not hold is created under the
catalogue's fixed id, in a transaction of its own, through the path the API
creates one by (``add_ionization_mechanism``). That path builds the target ions
of every compound already in the library, because every compound gains ions
for every mechanism there is when it is created, and a library holding ions
for some mechanisms and not others matches nothing through the rest. It is the
one costly step, some seconds per mechanism on a library of a thousand
compounds, paid once, by the first start that lacks the mechanism, and each
mechanism logs its count and time. A mechanism is its standard notation, so a
row the server already holds under it, in either spelling, is the shipped one
and is kept as it is, under its own id. A row stored under the polarity its
notation does not make is a broken copy that no mode can hold and no run can
search: it is reported and left, and once it is deleted the next start creates
the mechanism as shipped.

**Modes** (:func:`ensure_system_ionization_modes`). A chemistry is seeded where
the mechanisms it names are present, which after the first pass is wherever
none of them failed or is stored broken. They are matched on name *and* the
polarity they are stored under, the name compared in the standard adduct
notation the column reads it in, so a row still holding the legacy spelling
(``+Br-`` for ``[M+Br]-``) counts.

Neither pass adds a mechanism to a deployment's own mode. A secondary channel
declared on a mode is that mode's own channel, which the engine searches
differently (``reagents.SecondaryChannel``); the row on its own only makes the
channel searchable. A shipped mode declares what its chemistry does, which a
release may change. For the modes themselves:

- a row already carrying the ``system_key`` is left as it is, collections and
  all, but for its name: one still under a name an earlier release seeded it
  under (``NAMED_BEFORE``) is given the chemistry's, in place, as an edit of a
  name is made. Not where another mode holds that name, and not where
  acquisition batches are named for either name, since a daily batch is found
  again by its mode's name and an edit of the name is refused there too. Both
  are logged, and the row keeps the name it has while either holds;
- a row carrying the key and still declaring the mechanisms an earlier
  release defined its chemistry with (``DECLARED_BEFORE``) is brought onto
  the ones it has now: in place while no sample is bound under it, else as
  its next version, as an edit of the mechanisms would make it, with the
  method bindings following it. Its samples keep the version their results
  came from until they are processed again, and their batches are not
  flagged. A deployment cannot change a shipped mode's mechanisms, so a row
  declaring anything else is logged and left;
- a row under the catalogue's own id but no key - what a downgrade leaves
  behind - is claimed rather than duplicated, but only while it is still what
  was seeded: name (this release's or an earlier one's, which is then renamed
  as above), polarity, no token, the same mechanisms or an earlier release's
  (then brought onto this one's as above). Edited in the meantime,
  it is left alone and logged, because claiming it would lock somebody's edit
  under the catalogue's key;
- a chemistry whose name some other mode already uses is skipped and logged,
  because ``create_ionization_mode`` refuses a duplicate name and answers
  ``MultipleResultsFound`` when two rows already share one.

**Collections** (:func:`ensure_system_ionization_collections`). Each seeded
chemistry with a reagent of its own gets a calibrant and a diagnostic
collection (``ionization_catalogue.seeded_collections``), global like the mode
that reads them, under a fixed id. A collection is the seed's while it holds
what a release of Mascope seeded it with, which its digest says:

- missing, it is created, its compounds through the path the API creates one
  by (``create_target_compound``), which builds their target ions for every
  mechanism; a compound the library already holds under the same name and
  formula is reused;
- holding what this release seeds, it is left;
- holding what an earlier release seeded (``SEEDED_BEFORE``), it is brought
  to this release's, through the path a person's edit takes
  (``update_target_collection``), so the batches it serves are flagged as
  after that edit: "recalibrate" where a mode calibrates on it, else
  "rematch";
- holding anything else, the deployment has edited it, and it is left as it
  is.

A seeded mode's current version is pointed at its collection only where it
points at none. A mode pointed at a collection of the deployment's keeps it:
the deployment chose it. The API cannot clear a mode's collection, so a mode
points at none only until the seed has pointed it, or once the collection it
pointed at has been deleted, and then the next start creates the seeded one
again and points the mode back at it, as it creates a deleted mechanism again.

A mode is a versioned setup (``api.new.ionization.modes.versions``), and a
collection is part of what a run computes from it. So the version is pointed
in place only while no sample is bound under it, when nothing has been
computed from it yet. Once one is - a deployment that routed files to a
shipped chemistry before it carried collections - the collections go on the
next version, as an edit's would, and the method bindings follow it. The
samples keep the version their results came from until they are processed
again, and their batches are not flagged: the seed is not the deployment's
edit.

Entry Points:
- Async: `ensure_system_ionization()` for every pass, as a start runs them
- Sync: `run_ensure_system_ionization()` for CLI and scripts
"""

import asyncio
import time

from sqlalchemy import exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from mascope_backend.api.controllers.ionization_mechanisms.ionization_mechanisms_controller import (
    add_ionization_mechanism,
)
from mascope_backend.api.controllers.target.collections.target_collections_controller import (
    update_target_collection,
)
from mascope_backend.api.controllers.target.compounds.target_compounds_controller import (
    create_target_compound,
)
from mascope_backend.api.models.target.collections.target_collection_pydantic_model import (
    TargetCollectionUpdate,
)
from mascope_backend.api.models.target.compounds.target_compound_pydantic_model import (
    TargetCompoundBase,
)
from mascope_backend.api.new.ionization.modes.service import named_for_mode
from mascope_backend.api.new.ionization.modes.versions import (
    make_version,
    repoint_routing,
)
from mascope_backend.api.new.workspaces.dependencies import ALL_WORKSPACES
from mascope_backend.db import (
    IonizationMechanism,
    IonizationMode,
    SampleBatch,
    SampleItem,
    TargetCollection,
    TargetCompoundInTargetCollection,
    async_session,
)
from mascope_backend.ionization_catalogue import (
    DECLARED_BEFORE,
    NAMED_BEFORE,
    SEEDED_BEFORE,
    SYSTEM_MODES,
    SeededCollection,
    collection_digest,
    seeded_collections,
    shipped_mechanisms,
)
from mascope_backend.runtime import runtime


async def ensure_system_ionization() -> dict[str, dict[str, int]]:
    """Seed the mechanisms Mascope ships, then its modes, then their collections.

    :return: Each pass's counts, under ``"mechanisms"``, ``"modes"`` and
        ``"collections"``.
    :rtype: dict[str, dict[str, int]]
    """
    mechanisms = await ensure_system_ionization_mechanisms()
    modes = await ensure_system_ionization_modes()
    collections = await ensure_system_ionization_collections()
    return {"mechanisms": mechanisms, "modes": modes, "collections": collections}


async def ensure_system_ionization_mechanisms() -> dict[str, int]:
    """Create the mechanisms the catalogue ships that this server does not hold.

    One transaction per mechanism, so a start that fails or is stopped partway
    keeps the mechanisms it finished and the next start creates the rest.

    :return: Counts of the mechanisms created, already held, held only under
        the wrong polarity, blocked by another row on the fixed id, and failed.
    :rtype: dict[str, int]
    """
    counts = {
        "created": 0,
        "held": 0,
        "wrong_polarity": 0,
        "id_taken": 0,
        "failed": 0,
    }

    async with async_session() as session:
        # Read through the column, which answers the standard notation for a
        # row in either spelling.
        rows = (
            await session.execute(
                select(
                    IonizationMechanism.ionization_mechanism_id,
                    IonizationMechanism.ionization_mechanism,
                    IonizationMechanism.ionization_mechanism_polarity,
                )
            )
        ).all()
    held: dict[str, dict[str, str]] = {}
    for mechanism_id, notation, polarity in rows:
        held.setdefault(notation, {})[polarity] = mechanism_id
    ids_in_use = {mechanism_id for mechanism_id, _, _ in rows}

    for shipped in shipped_mechanisms():
        stored = held.get(shipped.notation)
        if stored is not None:
            if shipped.polarity in stored:
                counts["held"] += 1
                continue
            broken = ", ".join(sorted(stored.values()))
            runtime.logger.warning(
                f"Ionization mechanism {shipped.notation} is stored here only "
                f"under polarity {', '.join(sorted(stored))} ({broken}), but it "
                f"makes a {shipped.polarity} ion, so no mode can hold it and no "
                "run can search it. Delete that row to let Mascope create the "
                "mechanism it ships at the next start."
            )
            counts["wrong_polarity"] += 1
            continue
        if shipped.mechanism_id in ids_in_use:
            runtime.logger.warning(
                f"Ionization mechanism {shipped.notation} was not created: the "
                f"id Mascope creates it under, {shipped.mechanism_id}, is held "
                "by another mechanism."
            )
            counts["id_taken"] += 1
            continue

        started = time.perf_counter()
        try:
            async with async_session() as session:
                compounds, ions = await add_ionization_mechanism(
                    session,
                    IonizationMechanism(
                        ionization_mechanism_id=shipped.mechanism_id,
                        ionization_mechanism_polarity=shipped.polarity,
                        ionization_mechanism=shipped.notation,
                    ),
                )
                await session.commit()
        except Exception as e:
            runtime.logger.error(
                f"Could not create the ionization mechanism {shipped.notation} "
                f"Mascope ships: {e}"
            )
            counts["failed"] += 1
            continue
        runtime.logger.info(
            f"Ionization mechanism {shipped.notation} created as "
            f"{shipped.mechanism_id}: {ions} target ions for {compounds} "
            f"compounds in {time.perf_counter() - started:.1f} s"
        )
        counts["created"] += 1

    # Every start, so the log says the pass ran on a server that needed nothing.
    exceptions = "".join(
        f", {counts[key]} {what}"
        for key, what in (
            ("wrong_polarity", "stored under the wrong polarity"),
            ("id_taken", "blocked by another row on their id"),
            ("failed", "failed"),
        )
        if counts[key]
    )
    runtime.logger.info(
        f"System ionization mechanisms: {counts['created']} created, "
        f"{counts['held']} held{exceptions}"
    )
    return counts


async def ensure_system_ionization_modes() -> dict[str, int]:
    """Create the catalogue's modes that this deployment can hold.

    :return: Counts of the modes seeded, claimed, renamed, left under an
        earlier name, and skipped for a missing mechanism, a name in use or an
        edit.
    :rtype: dict[str, int]
    """
    counts = {
        "seeded": 0,
        "claimed": 0,
        "renamed": 0,
        "not_renamed": 0,
        "redefined": 0,
        "versioned": 0,
        "not_redefined": 0,
        "no_mechanism": 0,
        "name_taken": 0,
        "edited": 0,
    }

    async with async_session() as session:
        # Keyed on name AND polarity: a legacy row stored under the wrong
        # polarity must not be adopted. Every PATCH of a mode revalidates its
        # mechanisms against its polarity, so a mode built on a mismatched row
        # could never be given its collections, or edited at all.
        mechanisms = {
            (name, polarity): mechanism_id
            for mechanism_id, name, polarity in (
                await session.execute(
                    select(
                        IonizationMechanism.ionization_mechanism_id,
                        IonizationMechanism.ionization_mechanism,
                        IonizationMechanism.ionization_mechanism_polarity,
                    )
                )
            ).all()
        }
        every_row = (await session.execute(select(IonizationMode))).scalars().all()
        # The current versions. A superseded one keeps the key and the name
        # its successor has, and claims nothing.
        existing = {
            mode.ionization_mode_id: mode for mode in every_row if mode.is_active
        }
        ids_in_use = {mode.ionization_mode_id for mode in every_row}
        keyed = {
            mode.system_key: mode
            for mode in existing.values()
            if mode.system_key is not None
        }
        names_in_use = {
            mode.ionization_mode_name: mode.ionization_mode_id
            for mode in existing.values()
        }
        # Every mechanism a shipped mode declares is on the shipped list.
        polarity_of = {
            shipped.notation: shipped.polarity for shipped in shipped_mechanisms()
        }
        notation_of = {
            mechanism_id: name for (name, _), mechanism_id in mechanisms.items()
        }

        for system_key, mode_id, name, polarity, wanted in SYSTEM_MODES:
            earlier_names = NAMED_BEFORE.get(system_key, frozenset())
            earlier_definitions = DECLARED_BEFORE.get(system_key, ())
            mechanism_ids = [
                mechanisms.get((mechanism, polarity_of[mechanism]))
                for mechanism in wanted
            ]
            missing = any(mechanism_id is None for mechanism_id in mechanism_ids)

            current = keyed.get(system_key)
            if current is not None:
                if current.ionization_mode_name in earlier_names:
                    renamed = await _rename(session, current, name, names_in_use)
                    counts["renamed" if renamed else "not_renamed"] += 1
                await _redefine(
                    session,
                    current,
                    None if missing else mechanism_ids,
                    _declared(current, notation_of),
                    set(wanted),
                    earlier_definitions,
                    counts,
                )
                continue

            if missing:
                counts["no_mechanism"] += 1
                continue

            claimable = existing.get(mode_id)
            if claimable is not None:
                # Only if the row is still what was seeded. A downgrade leaves
                # it editable like any other, and claiming a renamed or
                # re-pointed one would lock that edit under the catalogue's
                # key - which the guard then refuses to undo, token included.
                declared = _declared(claimable, notation_of)
                still_ours = (
                    claimable.ionization_mode_name in {name, *earlier_names}
                    and claimable.ionization_mode_polarity == polarity
                    and claimable.ionization_mode_token is None
                    and (declared == set(wanted) or declared in earlier_definitions)
                )
                if not still_ours:
                    runtime.logger.warning(
                        f"Ionization mode {mode_id} sits under the id the "
                        f"chemistry {system_key!r} uses but has been edited "
                        "since, so it was not claimed. Delete it, or restore "
                        "its seeded name, polarity and mechanisms and clear "
                        "its token, to let Mascope claim it again."
                    )
                    counts["edited"] += 1
                    continue
                await session.execute(
                    update(IonizationMode)
                    .where(IonizationMode.ionization_mode_id == mode_id)
                    .values(system_key=system_key)
                )
                counts["claimed"] += 1
                if claimable.ionization_mode_name != name:
                    renamed = await _rename(session, claimable, name, names_in_use)
                    counts["renamed" if renamed else "not_renamed"] += 1
                await _redefine(
                    session,
                    claimable,
                    mechanism_ids,
                    declared,
                    set(wanted),
                    earlier_definitions,
                    counts,
                )
                continue
            if mode_id in ids_in_use:
                # A superseded version holds the catalogue's id: the chemistry
                # was claimed, edited, and has since lost its key.
                runtime.logger.warning(
                    f"Ionization mode {mode_id} sits under the id the chemistry "
                    f"{system_key!r} uses but is a version an edit has replaced, "
                    "so the chemistry was not created."
                )
                counts["edited"] += 1
                continue

            taken_by = names_in_use.get(name)
            if taken_by is not None:
                runtime.logger.warning(
                    f"Ionization mode name {name!r} is already used by mode "
                    f"{taken_by}, so the chemistry {system_key!r} Mascope ships "
                    "was not created. Rename that mode to take it."
                )
                counts["name_taken"] += 1
                continue

            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=name,
                    ionization_mode_token=None,
                    ionization_mode_polarity=polarity,
                    ionization_mechanism_ids=mechanism_ids,
                    system_key=system_key,
                )
            )
            names_in_use[name] = mode_id
            counts["seeded"] += 1

        await session.commit()

    if (
        counts["seeded"]
        or counts["claimed"]
        or counts["renamed"]
        or counts["redefined"]
    ):
        runtime.logger.info(
            f"System ionization modes: {counts['seeded']} created, "
            f"{counts['claimed']} claimed, {counts['renamed']} renamed, "
            f"{counts['redefined']} brought onto their chemistry's mechanisms "
            f"({counts['versioned']} as a new version, samples are bound under "
            "the old one)"
        )
    if counts["no_mechanism"]:
        runtime.logger.warning(
            f"System ionization modes: {counts['no_mechanism']} not created, "
            "an ionization mechanism they need could not be created here"
        )
    return counts


def _declared(mode: IonizationMode, notation_of: dict[str, str]) -> frozenset[str]:
    """The mechanisms a mode declares, in the standard notation.

    :param mode: The mode.
    :param notation_of: Each mechanism's notation, by its id. A mechanism the
        server no longer holds reads as its id, which no definition names.
    :return: The notations.
    :rtype: frozenset[str]
    """
    return frozenset(
        notation_of.get(mechanism_id, mechanism_id)
        for mechanism_id in mode.ionization_mechanism_ids or []
    )


async def _redefine(
    session: AsyncSession,
    mode: IonizationMode,
    mechanism_ids: list[str] | None,
    declared: frozenset[str],
    wanted: set[str],
    earlier_definitions: tuple[frozenset[str], ...],
    counts: dict[str, int],
) -> None:
    """Bring a shipped mode still declaring what an earlier release defined
    its chemistry with onto the definition it has now.

    In place while no sample is bound under the version, when nothing has been
    computed from it; once one is, as the next version, as an edit of the
    mechanisms would make it, with the method bindings following it. The
    samples keep the version their results came from until they are processed
    again, and their batches are not flagged: the seed is not the deployment's
    edit. A mode declaring anything else is left as it is and logged: a
    deployment cannot change a shipped mode's mechanisms, so no release made
    it.

    :param session: The pass's transaction; the caller commits.
    :param mode: The current version, loaded in ``session``.
    :param mechanism_ids: The ids of the chemistry's mechanisms here, in the
        catalogue's order; None when one of them is missing.
    :param declared: What the mode declares now (:func:`_declared`).
    :param wanted: The chemistry's mechanisms.
    :param earlier_definitions: What earlier releases defined it with
        (``DECLARED_BEFORE``).
    :param counts: The pass's counts, updated.
    """
    if declared == wanted:
        return
    if declared not in earlier_definitions or mechanism_ids is None:
        why = (
            "a mechanism its chemistry declares now is missing here"
            if declared in earlier_definitions
            else "no release of Mascope defined its chemistry with those"
        )
        runtime.logger.warning(
            f"Ionization mode {mode.ionization_mode_id} ({mode.system_key or 'unkeyed'}) "
            f"declares {', '.join(sorted(declared)) or 'no mechanism'} and keeps "
            f"them: {why}. Its chemistry declares {', '.join(sorted(wanted))}."
        )
        counts["not_redefined"] += 1
        return

    counts["redefined"] += 1
    held = await session.scalar(
        select(exists().where(SampleItem.ionization_mode_id == mode.ionization_mode_id))
    )
    if not held:
        mode.ionization_mechanism_ids = mechanism_ids
        return
    successor = make_version(mode, {"ionization_mechanism_ids": mechanism_ids})
    mode.is_active = False
    await session.flush()
    session.add(successor)
    await session.flush()
    await repoint_routing(
        session, mode.ionization_mode_id, successor.ionization_mode_id
    )
    counts["versioned"] += 1


async def _rename(
    session: AsyncSession,
    mode: IonizationMode,
    name: str,
    names_in_use: dict[str, str],
) -> bool:
    """Give a shipped mode still under an earlier release's name the one its
    chemistry has now, in place, as an edit of the name is made.

    Not where another current mode holds that name, which would make two rows
    share it, and not where acquisition batches are named for either name: a
    file's daily batch is found by its mode's name, so the day's next file
    would start a second batch under the new one, or join a batch another
    mode's files went to under it. An edit of the name is refused there for
    the same reason (``update_ionization_mode``).

    :param session: The pass's transaction; the caller commits.
    :param mode: The current version, loaded in ``session``, under another
        name than ``name``.
    :param name: The chemistry's name.
    :param names_in_use: The ids of the current modes, by name.
    :return: Whether the mode was renamed.
    :rtype: bool
    """
    old = mode.ionization_mode_name
    taken_by = names_in_use.get(name)
    if taken_by is not None:
        runtime.logger.warning(
            f"Ionization mode {mode.ionization_mode_id} keeps the name {old!r} "
            "an earlier release gave it: the name its chemistry has now, "
            f"{name!r}, is used by mode {taken_by}. Rename that mode to let "
            "Mascope rename this one."
        )
        return False
    batched = await session.scalar(
        select(
            exists().where(
                SampleBatch.sample_batch_type == "ACQUISITION",
                or_(named_for_mode(old), named_for_mode(name)),
            )
        )
    )
    if batched:
        runtime.logger.warning(
            f"Ionization mode {mode.ionization_mode_id} keeps the name {old!r} "
            "an earlier release gave it, because acquisition batches are named "
            f"for it or for the name its chemistry has now, {name!r}."
        )
        return False
    mode.ionization_mode_name = name
    return True


async def ensure_system_ionization_collections() -> dict[str, int]:
    """Create the collections of the seeded chemistries, keep the seed's own
    up to date, and point each seeded mode that points at none at its own.

    One transaction per collection, so a start that fails partway keeps what
    it finished, and a collection it did not finish is still missing, or
    still holds what it held, for the next start to try again.

    :return: Counts of the collections created, brought up to date, held as
        they are, left as the deployment edited them, skipped for want of
        their mode, and failed, of the mode pointers set, and of the modes
        that took a new version for them.
    :rtype: dict[str, int]
    """
    counts = {
        "created": 0,
        "updated": 0,
        "held": 0,
        "edited": 0,
        "no_mode": 0,
        "failed": 0,
        "pointed": 0,
        "versioned": 0,
    }
    seeded = seeded_collections()

    async with async_session() as session:
        # The current versions. A superseded one keeps its chemistry's key.
        modes = {
            mode.system_key: mode
            for mode in (
                await session.execute(
                    select(IonizationMode).where(
                        IonizationMode.system_key.is_not(None),
                        IonizationMode.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        }
        stored = {
            collection.target_collection_id: collection
            for collection in (
                await session.execute(
                    select(TargetCollection)
                    .where(
                        TargetCollection.target_collection_id.in_(
                            [collection.collection_id for collection in seeded]
                        )
                    )
                    .options(
                        selectinload(TargetCollection.target_compound).selectinload(
                            TargetCompoundInTargetCollection.target_compound
                        )
                    )
                )
            )
            .scalars()
            .all()
        }

    edited: list[str] = []
    # Each chemistry's collections, by the field of its mode that reads them.
    pointers: dict[str, dict[str, str]] = {}
    for collection in seeded:
        mode = modes.get(collection.system_key)
        if mode is None:
            # Its chemistry was not seeded here (a mechanism missing, or its
            # name taken), so there is no mode to read it.
            counts["no_mode"] += 1
            continue

        row = stored.get(collection.collection_id)
        try:
            if row is None:
                await _create_collection(collection)
                counts["created"] += 1
            else:
                held = _stored_digest(row)
                if held == collection.digest:
                    counts["held"] += 1
                elif held in SEEDED_BEFORE:
                    await _bring_up_to_date(collection)
                    counts["updated"] += 1
                else:
                    edited.append(collection.collection_id)
                    counts["edited"] += 1
        except Exception as e:
            runtime.logger.error(
                f"Could not seed the collection {collection.collection_id} "
                f"('{collection.name}') Mascope ships: {e}"
            )
            counts["failed"] += 1
            continue

        pointers.setdefault(collection.system_key, {})[collection.mode_field] = (
            collection.collection_id
        )

    async with async_session() as session:
        for system_key, wanted in pointers.items():
            pointed, versioned = await _point_mode(session, system_key, wanted)
            counts["pointed"] += pointed
            counts["versioned"] += versioned
        await session.commit()

    # Every start, so the log says the pass ran on a server that needed nothing.
    exceptions = "".join(
        f", {counts[key]} {what}"
        for key, what in (
            ("updated", "brought up to date"),
            ("no_mode", "without their mode"),
            ("failed", "failed"),
        )
        if counts[key]
    )
    if edited:
        exceptions += (
            f", {len(edited)} left as this server edited them ({', '.join(edited)})"
        )
    versioned = (
        f", {counts['versioned']} mode{'' if counts['versioned'] == 1 else 's'} "
        "given a new version for them (samples are bound under the old one)"
        if counts["versioned"]
        else ""
    )
    runtime.logger.info(
        f"System target collections: {counts['created']} created, "
        f"{counts['held']} held{exceptions}; {counts['pointed']} mode "
        f"collection{'' if counts['pointed'] == 1 else 's'} pointed at them"
        f"{versioned}"
    )
    return counts


async def _point_mode(
    session: AsyncSession, system_key: str, wanted: dict[str, str]
) -> tuple[int, int]:
    """Point a chemistry's current version at its collections where it points
    at none.

    The version is read here, locked as an edit locks the one it edits, so a
    choice the deployment made while the pass ran stands, and a version an
    edit made meanwhile is the one pointed. Pointed in place while no sample
    is bound under it; once one is, the collections go on its next version
    (the module's docstring says why).

    :param session: The pass's transaction; the caller commits.
    :param system_key: The chemistry.
    :param wanted: Its collections, by the field of the mode that reads each.
    :return: How many of the mode's collection fields were pointed, and 1 when
        that took a new version, else 0.
    :rtype: tuple[int, int]
    """
    mode = (
        await session.execute(
            select(IonizationMode)
            .where(
                IonizationMode.system_key == system_key,
                IonizationMode.is_active.is_(True),
            )
            .with_for_update(key_share=True)
        )
    ).scalar_one_or_none()
    if mode is None:
        # Released since the pass read it.
        return 0, 0
    changes = {
        field: collection_id
        for field, collection_id in wanted.items()
        if getattr(mode, field) is None
    }
    if not changes:
        return 0, 0

    held = await session.scalar(
        select(exists().where(SampleItem.ionization_mode_id == mode.ionization_mode_id))
    )
    if not held:
        for field, collection_id in changes.items():
            setattr(mode, field, collection_id)
        return len(changes), 0

    # As an edit mints one: the version it replaces goes inactive first, since
    # the system-key index holds among the active rows.
    successor = make_version(mode, changes)
    mode.is_active = False
    await session.flush()
    session.add(successor)
    await session.flush()
    await repoint_routing(
        session, mode.ionization_mode_id, successor.ionization_mode_id
    )
    return len(changes), 1


def _stored_digest(collection: TargetCollection) -> str:
    """What a stored collection holds, as :func:`collection_digest` reads it.

    :param collection: The row, its compounds loaded.
    :return: Its digest.
    :rtype: str
    """
    return collection_digest(
        name=collection.target_collection_name,
        description=collection.target_collection_description,
        collection_type=collection.target_collection_type,
        workspace_id=collection.workspace_id,
        compounds=(
            (
                link.target_compound.target_compound_name,
                link.target_compound.target_compound_formula,
                link.optional_anchor,
            )
            for link in collection.target_compound
        ),
    )


def _compounds_to_create(collection: SeededCollection) -> list[TargetCompoundBase]:
    return [
        TargetCompoundBase(
            target_compound_name=compound.name,
            target_compound_formula=compound.formula,
        )
        for compound in collection.compounds
    ]


async def _create_collection(collection: SeededCollection) -> None:
    """Create a seeded collection and its compounds, in one transaction.

    Written here rather than through ``create_target_collection``, which
    generates the id: the seed's collection is known by the one the catalogue
    gives it.
    """
    async with async_session() as session:
        compounds = await create_target_compound(
            target_compounds=_compounds_to_create(collection),
            independent_transaction=False,
            session=session,
        )
        session.add(
            TargetCollection(
                target_collection_id=collection.collection_id,
                target_collection_name=collection.name,
                target_collection_description=collection.description,
                target_collection_type=collection.collection_type,
                workspace_id=None,
            )
        )
        for compound_id, optional_anchor in _links(collection, compounds).items():
            session.add(
                TargetCompoundInTargetCollection(
                    target_compound_id=compound_id,
                    target_collection_id=collection.collection_id,
                    optional_anchor=optional_anchor,
                )
            )
        await session.commit()


def _links(collection: SeededCollection, compounds: dict) -> dict[str, bool]:
    """Each library compound the seed's collection holds, and whether it is an
    optional anchor there.

    :param collection: The seed's collection.
    :param compounds: What ``create_target_compound`` answered for its
        compounds (:func:`_compounds_to_create`), one id per compound, in
        their order; a compound the library held already is its id.
    :return: The ids, once each, in the seed's order. A compound the seed
        names twice is optional only where every naming is.
    """
    ids = compounds["target_compound_ids"]
    if len(ids) != len(collection.compounds):
        raise RuntimeError(
            f"The library answered {len(ids)} compounds for the "
            f"{len(collection.compounds)} of {collection.collection_id}."
        )
    links: dict[str, bool] = {}
    for compound_id, compound in zip(ids, collection.compounds):
        links[compound_id] = links.get(compound_id, True) and compound.optional_anchor
    return links


async def _bring_up_to_date(collection: SeededCollection) -> None:
    """Make a collection an earlier release seeded what this one seeds.

    Through the path a person's edit of the collection takes, so the batches it
    serves are flagged as they would be after that edit: "recalibrate" for
    those holding files of a mode that calibrates on it, "rematch" for the
    rest. The
    compounds it no longer holds stay in the library, as they do when a person
    takes one out of a collection.
    """
    compounds = await create_target_compound(
        target_compounds=_compounds_to_create(collection),
        independent_transaction=True,
    )
    links = _links(collection, compounds)
    await update_target_collection(
        target_collection_id=collection.collection_id,
        target_collection_update=TargetCollectionUpdate(
            target_collection_name=collection.name,
            target_collection_description=collection.description,
            target_collection_type=collection.collection_type,
            target_compound_ids=list(links),
            optional_anchor_compound_ids=[
                compound_id for compound_id, optional in links.items() if optional
            ],
        ),
        batch_scope=ALL_WORKSPACES,
        independent_transaction=True,
    )


def run_ensure_system_ionization() -> dict[str, dict[str, int]]:
    """Synchronous entry point for CLI and scripts."""
    return asyncio.run(ensure_system_ionization())
