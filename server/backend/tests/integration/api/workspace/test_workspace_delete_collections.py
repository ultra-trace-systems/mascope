"""
Tests: a deleted workspace's target collections go with it.

That holds for both paths that delete one: the delete of a workspace, and the
cleanup of empty instrument workspaces, which keeps one that holds a
collection. A collection an ionization mode in use names keeps
its workspace from being deleted, as it keeps itself.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from mascope_backend.api.controllers.dataset.acquisition import (
    service as acquisition_service,
)
from mascope_backend.api.new.workspaces import service as workspaces_service
from mascope_backend.db import (
    Dataset,
    IonizationMode,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    Workspace,
)
from mascope_backend.db.id import gen_id


@pytest_asyncio.fixture
async def made(async_session_factory):
    """Adds rows one at a time, and removes those left afterwards."""
    rows = []

    async def add(model, **values):
        key = next(iter(model.__table__.primary_key.columns)).name
        values.setdefault(key, gen_id())
        async with async_session_factory() as session:
            session.add(model(**values))
            await session.commit()
        rows.append((getattr(model, key), values[key]))
        return values[key]

    yield add

    async with async_session_factory() as session:
        for column, value in reversed(rows):
            await session.execute(delete(column.class_).where(column == value))
        await session.commit()


@pytest_asyncio.fixture
async def private(made, editor_client, async_session_factory):
    """A workspace of the editor's with two collections, one with a compound."""
    response = await editor_client.post(
        "/api/workspaces", json={"workspace_name": f"Private {gen_id()}"}
    )
    assert response.status_code == 201, response.text
    workspace = response.json()["data"]["workspace_id"]
    ids = SimpleNamespace(workspace=workspace)
    ids.compound = await made(
        TargetCompound,
        target_compound_name="Kept compound",
        target_compound_formula="C6H12O6",
    )
    ids.collection = await made(
        TargetCollection, target_collection_name="Private B", workspace_id=workspace
    )
    ids.empty = await made(
        TargetCollection, target_collection_name="Private A", workspace_id=workspace
    )
    async with async_session_factory() as session:
        session.add(
            TargetCompoundInTargetCollection(
                target_collection_id=ids.collection, target_compound_id=ids.compound
            )
        )
        await session.commit()
    yield ids
    async with async_session_factory() as session:
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace)
        )
        await session.commit()


async def _mode(made, name: str, **values) -> str:
    return await made(
        IonizationMode,
        ionization_mode_name=name,
        ionization_mode_token=f"tok-{gen_id()}",
        ionization_mode_polarity="-",
        ionization_mechanism_ids=[],
        **values,
    )


async def _get(async_session_factory, model, key):
    async with async_session_factory() as session:
        return await session.get(model, key)


def _collection_url(collection_id: str) -> str:
    return f"/api/target/collections/{collection_id}"


@pytest.mark.asyncio
async def test_the_collections_are_gone_and_the_compounds_stay(
    private, made, editor_client, outsider_client, async_session_factory
):
    shared = await made(TargetCollection, target_collection_name="Global")
    refused = await outsider_client.get(_collection_url(private.collection))
    assert refused.status_code == 403

    deleted = await editor_client.delete(f"/api/workspaces/{private.workspace}")
    assert deleted.status_code == 200, deleted.text

    # A collection that does not exist is refused like one of another workspace.
    gone = await outsider_client.get(_collection_url(private.collection))
    assert gone.status_code == 403
    for collection_id in (private.collection, private.empty):
        assert (
            await _get(async_session_factory, TargetCollection, collection_id) is None
        )
    assert await _get(async_session_factory, TargetCompound, private.compound)
    assert (await outsider_client.get(_collection_url(shared))).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "column", ["calibration_collection_id", "diagnostic_collection_id"]
)
async def test_a_collection_a_mode_names_refuses_the_delete(
    private, made, editor_client, async_session_factory, column
):
    mode = await _mode(made, "Mode in use", **{column: private.collection})

    refused = await editor_client.delete(f"/api/workspaces/{private.workspace}")

    assert refused.status_code == 409, refused.text
    assert (
        "Cannot delete 'Private B' because it is associated with ionization modes: "
        "Mode in use." in refused.text
    )
    assert "Private A" not in refused.text
    assert await _get(async_session_factory, Workspace, private.workspace)
    for collection_id in (private.collection, private.empty):
        row = await _get(async_session_factory, TargetCollection, collection_id)
        assert row.workspace_id == private.workspace
    kept = await _get(async_session_factory, IonizationMode, mode)
    assert getattr(kept, column) == private.collection


@pytest.mark.asyncio
async def test_a_replaced_mode_no_sample_holds_refuses_nothing(
    private, made, editor_client, async_session_factory
):
    mode = await _mode(
        made,
        "Mode replaced",
        is_active=False,
        calibration_collection_id=private.collection,
    )

    deleted = await editor_client.delete(f"/api/workspaces/{private.workspace}")

    assert deleted.status_code == 200, deleted.text
    row = await _get(async_session_factory, IonizationMode, mode)
    assert row.calibration_collection_id is None


@pytest.mark.asyncio
async def test_a_batch_elsewhere_is_set_to_rematch(
    private, made, editor_client, async_session_factory, ws_alpha, sample_file
):
    """A dataset moved out of the workspace keeps its batches' collections."""
    dataset = await made(
        Dataset, workspace_id=ws_alpha["workspace_id"], dataset_name=f"Moved {gen_id()}"
    )
    batches = {}
    for name, collection in (
        ("matched", private.collection),
        ("without-compounds", private.empty),
    ):
        batches[name] = await made(
            SampleBatch, dataset_id=dataset, sample_batch_name=name, status="ready"
        )
        await made(
            SampleItem,
            sample_batch_id=batches[name],
            sample_file_id=sample_file,
            sample_item_name=name,
            sample_item_type="SAMPLE",
            polarity="+",
        )
        async with async_session_factory() as session:
            session.add(
                TargetCollectionInSampleBatch(
                    target_collection_id=collection, sample_batch_id=batches[name]
                )
            )
            await session.commit()

    deleted = await editor_client.delete(f"/api/workspaces/{private.workspace}")
    assert deleted.status_code == 200, deleted.text

    statuses = {
        name: (await _get(async_session_factory, SampleBatch, batch_id)).status
        for name, batch_id in batches.items()
    }
    assert statuses == {"matched": "rematch", "without-compounds": "ready"}


@pytest.mark.asyncio
async def test_a_pending_recalibration_elsewhere_is_kept(
    private, made, editor_client, async_session_factory, ws_alpha, sample_file
):
    dataset = await made(
        Dataset, workspace_id=ws_alpha["workspace_id"], dataset_name=f"Moved {gen_id()}"
    )
    batch = await made(
        SampleBatch,
        dataset_id=dataset,
        sample_batch_name="waiting",
        status="recalibrate",
    )
    await made(
        SampleItem,
        sample_batch_id=batch,
        sample_file_id=sample_file,
        sample_item_name="waiting",
        sample_item_type="SAMPLE",
        polarity="+",
    )
    async with async_session_factory() as session:
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=private.collection, sample_batch_id=batch
            )
        )
        await session.commit()

    deleted = await editor_client.delete(f"/api/workspaces/{private.workspace}")
    assert deleted.status_code == 200, deleted.text

    row = await _get(async_session_factory, SampleBatch, batch)
    assert row.status == "recalibrate"


@pytest.mark.asyncio
async def test_open_tabs_reload_what_the_delete_took(
    private, made, editor_client, async_session_factory, ws_alpha, monkeypatch
):
    dataset = await made(
        Dataset, workspace_id=ws_alpha["workspace_id"], dataset_name=f"Moved {gen_id()}"
    )
    batch = await made(SampleBatch, dataset_id=dataset, sample_batch_name="elsewhere")
    async with async_session_factory() as session:
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=private.collection, sample_batch_id=batch
            )
        )
        await session.commit()
    reload = AsyncMock()
    monkeypatch.setattr(workspaces_service, "emit_record_reload", reload)

    await editor_client.delete(f"/api/workspaces/{private.workspace}")

    assert [call.kwargs for call in reload.await_args_list] == [
        {"record_type": "match_collection", "room": [batch]},
        {"record_type": "workspace"},
        {"record_type": "target_collection"},
    ]


@pytest.mark.asyncio
async def test_the_cleanup_keeps_an_instrument_workspace_with_a_collection(
    made, async_session_factory, monkeypatch
):
    workspaces = {}
    for name in ("empty", "holding"):
        instrument = f"{name}-{gen_id()}"
        workspaces[name] = await made(
            Workspace, workspace_name=f"Acquisitions {instrument}", is_system=True
        )
        await made(
            Dataset,
            workspace_id=workspaces[name],
            dataset_name="2026",
            dataset_type="ACQUISITION",
            instrument=instrument,
        )
    collection = await made(
        TargetCollection,
        target_collection_name="Instrument's own",
        workspace_id=workspaces["holding"],
    )
    # Every instrument but these two still has files.
    async with async_session_factory() as session:
        others = await session.scalars(
            select(Dataset.instrument)
            .where(
                Dataset.instrument.is_not(None),
                Dataset.workspace_id.not_in(workspaces.values()),
            )
            .union(select(SampleFile.instrument))
        )
        present = {"data": [{"instrument": instrument} for instrument in others]}
    monkeypatch.setattr(
        acquisition_service, "get_instruments", AsyncMock(return_value=present)
    )

    await acquisition_service.delete_acquisition_datasets()

    assert await _get(async_session_factory, Workspace, workspaces["empty"]) is None
    assert await _get(async_session_factory, Workspace, workspaces["holding"])
    row = await _get(async_session_factory, TargetCollection, collection)
    assert row.workspace_id == workspaces["holding"]
