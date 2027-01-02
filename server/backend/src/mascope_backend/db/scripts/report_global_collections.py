"""
Maintenance script to report the global target collections somebody built, so
that a person can find the ones a deleted workspace left behind.

Deleting a workspace deletes its target collections. Before it did, they stayed
as global ones. A collection's row records no former workspace, so one left
behind looks the same as one created global, and no migration could tell them
apart. This lists them all for a person to judge, in two parts:

- each collection with no workspace that was not built from a reference list:
  its name, id and type, how many compounds it holds, how many batches have it
  attached, and the ionization modes that name it. Those Mascope ships for
  calibration and diagnostics are among them;
- the workspaces deleted, where a record was kept: the name, the id, the time
  and how many datasets went with it. The record is the deleted datasets'
  (``dataset_tombstone``), so a workspace that held no dataset, or was deleted
  before those records began, is not listed.

**It writes nothing.** It says so to the runner with ``WRITES_NOTHING``, so no
``pg_dump`` is taken before it. It prints collection, mode and workspace names,
which are the deployment's own: do not pass its output on.

Usage:
    mascope dev db script run report_global_collections
    mascope prod db script run report_global_collections

Date: 2027-01-02
"""

import asyncio

from sqlalchemy import func, or_, select

from mascope_backend.db import (
    DatasetTombstone,
    IonizationMode,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompoundInTargetCollection,
    async_session,
    configure_database_engine,
)
from mascope_backend.runtime import runtime


#: Read by ``mascope dev|prod db script run``, which then takes no pre-script
#: backup (``mascope_cli.pg.script_writes_nothing``). It is a promise about
#: this module: nothing here opens a write session.
WRITES_NOTHING = True


async def select_global_collections() -> list[dict]:
    """The collections with no workspace that no reference source built.

    :return: One dict per collection, by name: ``id``, ``name``, ``type``, the
        number of ``compounds`` and ``batches``, and the names of the current
        ``modes`` naming it.
    """
    compounds = (
        select(func.count())
        .select_from(TargetCompoundInTargetCollection)
        .where(
            TargetCompoundInTargetCollection.target_collection_id
            == TargetCollection.target_collection_id
        )
        .scalar_subquery()
    )
    batches = (
        select(func.count())
        .select_from(TargetCollectionInSampleBatch)
        .where(
            TargetCollectionInSampleBatch.target_collection_id
            == TargetCollection.target_collection_id
        )
        .scalar_subquery()
    )
    modes = (
        select(func.array_agg(IonizationMode.ionization_mode_name))
        .where(
            or_(
                IonizationMode.calibration_collection_id
                == TargetCollection.target_collection_id,
                IonizationMode.diagnostic_collection_id
                == TargetCollection.target_collection_id,
            ),
            IonizationMode.is_active.is_(True),
        )
        .scalar_subquery()
    )
    async with async_session() as session:
        result = await session.execute(
            select(
                TargetCollection.target_collection_id.label("id"),
                TargetCollection.target_collection_name.label("name"),
                TargetCollection.target_collection_type.label("type"),
                compounds.label("compounds"),
                batches.label("batches"),
                modes.label("modes"),
            )
            .where(
                TargetCollection.workspace_id.is_(None),
                TargetCollection.reference_source_name.is_(None),
            )
            .order_by(
                TargetCollection.target_collection_name,
                TargetCollection.target_collection_id,
            )
        )
        return [
            {**row._mapping, "modes": sorted(row.modes or ())} for row in result.all()
        ]


async def select_deleted_workspaces() -> list[dict]:
    """The workspaces whose deletion the deleted datasets record, oldest first.

    :return: One dict per workspace: ``id``, ``name``, ``deleted_utc`` and the
        number of ``datasets`` deleted with it.
    """
    deleted_utc = func.max(DatasetTombstone.deleted_utc)
    async with async_session() as session:
        result = await session.execute(
            select(
                DatasetTombstone.workspace_id.label("id"),
                DatasetTombstone.workspace_name.label("name"),
                deleted_utc.label("deleted_utc"),
                func.count().label("datasets"),
            )
            .where(DatasetTombstone.deleted_via == "workspace")
            .group_by(DatasetTombstone.workspace_id, DatasetTombstone.workspace_name)
            .order_by(deleted_utc, DatasetTombstone.workspace_id)
        )
        return [dict(row._mapping) for row in result.all()]


def log_report(collections: list[dict], workspaces: list[dict]) -> None:
    """Say what was found."""
    log = runtime.logger.info
    log(
        f"Global target collections not built from a reference list: "
        f"{len(collections)}. Nothing is written."
    )
    for row in collections:
        modes = ", ".join(row["modes"]) or "none"
        log(
            f"    '{row['name']}' ({row['id']}), {row['type']}: "
            f"{row['compounds']} compound(s), {row['batches']} batch(es), "
            f"ionization modes: {modes}"
        )
    log(f"Workspace deletions on record: {len(workspaces)}")
    for row in workspaces:
        log(
            f"    '{row['name']}' ({row['id']}), deleted "
            f"{row['deleted_utc']:%Y-%m-%d %H:%M} UTC with {row['datasets']} dataset(s)"
        )


async def run() -> None:
    """Initialise the database, read both lists and log the report."""
    await configure_database_engine()
    log_report(await select_global_collections(), await select_deleted_workspaces())


def main() -> None:
    """Entry point for ``mascope dev|prod db script run``."""
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        runtime.logger.info("Cancelled by user (Ctrl+C)")
    except Exception as e:
        runtime.logger.exception(f"Script failed: {e}")
        raise


if __name__ == "__main__":
    main()
