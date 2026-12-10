"""
Integration tests: an update of an ingested sample.

Only the system sets the type ``ACQUISITION``, so an update that carries it is
refused, with a message written for a person. An update that gives the sample
a user type in the same request is accepted, from an account the sample's lock
lets through.
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from mascope_backend.db import (
    Dataset,
    IonizationMode,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture(scope="module", autouse=True)
async def sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


@pytest_asyncio.fixture
async def seeded(async_session_factory, test_users):
    """A locked ingested item, in a workspace of the editor and the owner."""
    ids = {
        name: gen_id(16)
        for name in (
            "workspace",
            "dataset",
            "batch",
            "file",
            "mode",
            "item",
        )
    }
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids["workspace"],
                workspace_name=f"Ingested update {ids['workspace']}",
                workspace_status="active",
            )
        )
        await session.flush()
        for role in ("editor", "owner"):
            session.add(
                WorkspaceMember(
                    workspace_member_id=gen_id(16),
                    workspace_id=ids["workspace"],
                    user_id=test_users[role].id,
                    workspace_role=role,
                )
            )
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="Ingested update",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="Ingested update",
                sample_batch_utc_created=_NOW,
            )
        )
        session.add(
            SampleFile(
                sample_file_id=ids["file"],
                filename=f"ingested-update-tof_{ids['file']}",
                instrument="ingested-update-tof",
                datetime=_NOW.replace(tzinfo=None),
                datetime_utc=_NOW,
                length=60.0,
                range=[100.0, 500.0],
                polarity="-",
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=ids["mode"],
                ionization_mode_name=f"Ingested update {ids['mode']}",
                ionization_mode_token=None,
                ionization_mode_polarity="-",
                ionization_mechanism_ids=[],
            )
        )
        await session.flush()
        session.add(
            SampleItem(
                sample_item_id=ids["item"],
                sample_batch_id=ids["batch"],
                sample_file_id=ids["file"],
                sample_item_name="Ingested",
                sample_item_type="ACQUISITION",
                sample_item_attributes={},
                polarity="-",
                ionization_mode_id=ids["mode"],
                tic=1000.0,
                t0=0.0,
                t1=60.0,
                sample_item_utc_created=_NOW,
                locked=1,
            )
        )
        await session.commit()
    yield ids
    async with async_session_factory() as session:
        # The workspace takes its dataset, batch and items with it; the file
        # and the mode are their own.
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids["workspace"])
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id == ids["file"])
        )
        await session.execute(
            delete(IonizationMode).where(
                IonizationMode.ionization_mode_id == ids["mode"]
            )
        )
        await session.commit()


_REFUSAL = (
    "An ingested sample keeps the type Mascope gave it and cannot be edited as "
    "it is. To change it through the API, set sample_item_type to a user type "
    "in the same request."
)


def _update(ids: dict, sample_item_type: str) -> dict:
    return {
        "sample_item": {
            "sample_batch_id": ids["batch"],
            "sample_file_id": ids["file"],
            "sample_item_name": "Renamed",
            "sample_item_type": sample_item_type,
            "sample_item_attributes": {},
            "polarity": "-",
            "ionization_mode_id": ids["mode"],
            "tic": 1000.0,
            "t0": 0.0,
            "t1": 60.0,
        }
    }


async def _stored(async_session_factory, sample_item_id: str) -> tuple[str, str]:
    async with async_session_factory() as session:
        row = await session.execute(
            select(SampleItem.sample_item_name, SampleItem.sample_item_type).where(
                SampleItem.sample_item_id == sample_item_id
            )
        )
        return tuple(row.one())


@pytest.mark.asyncio
async def test_an_update_that_carries_the_system_type_is_refused_in_words(
    owner_client, editor_client, seeded, async_session_factory
):
    """The sentence alone, the same for an account the lock would refuse."""
    for client in (owner_client, editor_client):
        response = await client.patch(
            f"/api/sample/items/{seeded['item']}", json=_update(seeded, "ACQUISITION")
        )

        assert response.status_code == 422, response.text
        assert response.json()["error"] == _REFUSAL
        assert list(response.json()["detail"]) == ["error_id"]

    assert await _stored(async_session_factory, seeded["item"]) == (
        "Ingested",
        "ACQUISITION",
    )


@pytest.mark.asyncio
async def test_giving_another_sample_the_system_type_is_refused_in_its_own_words(
    owner_client, editor_client, seeded, async_session_factory
):
    """The sample is not an ingested one, so the message does not say it is."""
    async with async_session_factory() as session:
        item = await session.get(SampleItem, seeded["item"])
        item.sample_item_type = "SAMPLE"
        item.locked = 0
        await session.commit()

    for client in (owner_client, editor_client):
        response = await client.patch(
            f"/api/sample/items/{seeded['item']}", json=_update(seeded, "ACQUISITION")
        )

        assert response.status_code == 422, response.text
        assert response.json()["error"] == (
            "Only Mascope sets the type ACQUISITION. "
            "Choose another type for this sample."
        )

    assert await _stored(async_session_factory, seeded["item"]) == (
        "Ingested",
        "SAMPLE",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("new_type", ["SAMPLE", ""], ids=["user-type", "no-type"])
async def test_an_owner_retypes_an_ingested_sample(
    owner_client, seeded, async_session_factory, new_type
):
    """An empty type is not the system's either."""
    response = await owner_client.patch(
        f"/api/sample/items/{seeded['item']}", json=_update(seeded, new_type)
    )

    assert response.status_code == 200, response.text
    assert await _stored(async_session_factory, seeded["item"]) == ("Renamed", new_type)


@pytest.mark.asyncio
async def test_the_lock_keeps_an_editor_from_retyping_an_ingested_sample(
    editor_client, seeded, async_session_factory
):
    response = await editor_client.patch(
        f"/api/sample/items/{seeded['item']}", json=_update(seeded, "SAMPLE")
    )

    assert response.status_code == 403, response.text
    assert await _stored(async_session_factory, seeded["item"]) == (
        "Ingested",
        "ACQUISITION",
    )


@pytest.mark.asyncio
async def test_an_unknown_type_is_still_refused_by_name(owner_client, seeded):
    response = await owner_client.patch(
        f"/api/sample/items/{seeded['item']}", json=_update(seeded, "NONSENSE")
    )

    assert response.status_code == 422, response.text
    assert "Invalid sample item type 'NONSENSE'" in response.json()["error"]
