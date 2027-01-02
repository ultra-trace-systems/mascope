"""
Tests: the report of global collections and workspace deletions.

It exists to find collections a deleted workspace left behind, so it has to
list a collection with no workspace, and leave out one that has a workspace or
was built from a reference source (``report_global_collections``).
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete
from test_utils import captured_logs

from mascope_backend.db import (
    Dataset,
    DatasetTombstone,
    IonizationMode,
    SampleBatch,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    Workspace,
)
from mascope_backend.db.id import gen_id
from mascope_backend.db.scripts import report_global_collections as script


NAMES = (
    "workspace",
    "dataset",
    "batch",
    "compound",
    "orphan",
    "scoped",
    "reference",
    "former",
)


@pytest_asyncio.fixture
async def seeded(async_session_factory):
    """An orphan, two collections that are none, and two kinds of tombstone."""
    ids = {name: gen_id() for name in NAMES}
    modes = [gen_id() for _ in range(3)]
    tombstones = [gen_id() for _ in range(3)]
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids["workspace"], workspace_name=f"Ws {ids['workspace']}"
            )
        )
        session.add(
            TargetCompound(
                target_compound_id=ids["compound"],
                target_compound_name="Report compound",
                target_compound_formula="C6H12O6",
            )
        )
        await session.flush()
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="Report",
            )
        )
        for name, extra in (
            ("orphan", {}),
            ("scoped", {"workspace_id": ids["workspace"]}),
            ("reference", {"reference_source_name": "a-list"}),
        ):
            session.add(
                TargetCollection(
                    target_collection_id=ids[name],
                    target_collection_name=f"Report {name}",
                    target_collection_type="CALIBRANTS",
                    **extra,
                )
            )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="Report",
            )
        )
        await session.flush()
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=ids["orphan"], sample_batch_id=ids["batch"]
            )
        )
        session.add(
            TargetCompoundInTargetCollection(
                target_collection_id=ids["orphan"], target_compound_id=ids["compound"]
            )
        )
        for mode_id, name, active, column in (
            (modes[0], "Report mode B", True, "calibration_collection_id"),
            (modes[1], "Report mode A", True, "diagnostic_collection_id"),
            (modes[2], "Report mode replaced", False, "calibration_collection_id"),
        ):
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=name,
                    ionization_mode_token=f"tok-{mode_id}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[],
                    is_active=active,
                    **{column: ids["orphan"]},
                )
            )
        for dataset_id, via in zip(
            tombstones, ("workspace", "workspace", "dataset"), strict=True
        ):
            session.add(
                DatasetTombstone(
                    dataset_id=dataset_id,
                    workspace_id=ids["former"] if via == "workspace" else "ws-other",
                    workspace_name="Former workspace",
                    deleted_utc=datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
                    deleted_via=via,
                )
            )
        await session.commit()
    yield ids
    async with async_session_factory() as session:
        for column, values in (
            (IonizationMode.ionization_mode_id, modes),
            (
                TargetCollection.target_collection_id,
                [ids["orphan"], ids["scoped"], ids["reference"]],
            ),
            (TargetCompound.target_compound_id, [ids["compound"]]),
            (Workspace.workspace_id, [ids["workspace"]]),
            (DatasetTombstone.dataset_id, tombstones),
        ):
            await session.execute(delete(column.class_).where(column.in_(values)))
        await session.commit()


@pytest.mark.asyncio
async def test_an_orphan_is_listed_with_what_uses_it(seeded):
    rows = {row["id"]: row for row in await script.select_global_collections()}

    assert rows[seeded["orphan"]] == {
        "id": seeded["orphan"],
        "name": "Report orphan",
        "type": "CALIBRANTS",
        "compounds": 1,
        "batches": 1,
        "modes": ["Report mode A", "Report mode B"],
    }
    assert seeded["scoped"] not in rows
    assert seeded["reference"] not in rows


@pytest.mark.asyncio
async def test_a_workspace_deletion_is_listed_once(seeded):
    rows = {row["id"]: row for row in await script.select_deleted_workspaces()}

    assert rows[seeded["former"]] == {
        "id": seeded["former"],
        "name": "Former workspace",
        "deleted_utc": datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
        "datasets": 2,
    }
    # A dataset deleted by itself says nothing of its workspace
    assert "ws-other" not in rows


@pytest.mark.asyncio
async def test_the_report_prints_both_lists(seeded, monkeypatch):
    monkeypatch.setattr(script, "configure_database_engine", AsyncMock())
    with captured_logs() as logs:
        await script.run()
    printed = "\n".join(entry["message"] for entry in logs)

    assert (
        f"'Report orphan' ({seeded['orphan']}), CALIBRANTS: 1 compound(s), "
        "1 batch(es), ionization modes: Report mode A, Report mode B"
    ) in printed
    assert (
        f"'Former workspace' ({seeded['former']}), deleted 2026-12-01 10:30 UTC "
        "with 2 dataset(s)"
    ) in printed


def test_the_runner_takes_no_backup_for_it():
    assert script.WRITES_NOTHING is True
