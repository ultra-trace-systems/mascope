"""
Integration: a target collection's reference pin on the read and write routes.

A list-backed collection names the reference source and version it was built
from (``reference_source_name``, ``reference_source_version``), and the read
routes say whether that source has another version active now
(``reference_update_available``). Only the materialization of a source writes
the pin, so the create and update routes refuse a body that sends it.

Seeds three sources: one whose active version is newer than a collection's
pin, one whose active version is the pin, and one with no active version left
(its only row deactivated, as ``reference sync --prune`` leaves a source it has
not yet deleted). Collections pinned to each, and one someone built, are read
through both routes.
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from mascope_backend.db import ReferenceSource, TargetCollection
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

_PIN_FIELDS = (
    "reference_source_name",
    "reference_source_version",
    "reference_update_available",
)


@pytest_asyncio.fixture
async def pinned(async_session_factory, ws_alpha):
    """Sources, and a collection pinned to each plus one built by hand.

    :return: The collection ids by what they are, and the source names.
    """
    tag = gen_id().lower()
    newer, same, gone = f"pin-newer-{tag}", f"pin-same-{tag}", f"pin-gone-{tag}"
    ids = {key: gen_id() for key in ("newer", "same", "gone", "built")}
    async with async_session_factory() as session:
        for name, version, active in (
            (newer, "1", False),
            (newer, "2", True),
            (same, "1", True),
            (gone, "1", False),
        ):
            session.add(
                ReferenceSource(
                    name=name,
                    version=version,
                    license="CC-BY-4.0",
                    record_count=0,
                    is_active=active,
                    ingested_at=_NOW,
                )
            )
        for key, name in (
            ("newer", newer),
            ("same", same),
            ("gone", gone),
            ("built", None),
        ):
            session.add(
                TargetCollection(
                    target_collection_id=ids[key],
                    target_collection_name=f"Pinned {key}",
                    target_collection_type="TARGETS",
                    workspace_id=ws_alpha["workspace_id"],
                    reference_source_name=name,
                    reference_source_version=None if name is None else "1",
                )
            )
        await session.commit()
    yield {"ids": ids, "names": {"newer": newer, "same": same, "gone": gone}}
    async with async_session_factory() as session:
        await session.execute(
            delete(TargetCollection).where(
                TargetCollection.target_collection_id.in_(ids.values())
            )
        )
        await session.execute(
            delete(ReferenceSource).where(ReferenceSource.name.in_((newer, same, gone)))
        )
        await session.commit()


def _expected(pinned: dict) -> dict[str, tuple]:
    names = pinned["names"]
    return {
        pinned["ids"]["newer"]: (names["newer"], "1", True),
        pinned["ids"]["same"]: (names["same"], "1", False),
        pinned["ids"]["gone"]: (names["gone"], "1", False),
        pinned["ids"]["built"]: (None, None, False),
    }


@pytest.mark.asyncio
async def test_the_list_route_serves_the_pin_and_its_update(
    editor_client, ws_alpha, pinned
):
    resp = await editor_client.get(
        "/api/target/collections",
        params={"workspace_id": ws_alpha["workspace_id"]},
    )
    assert resp.status_code == 200, resp.text
    served = {
        row["target_collection_id"]: tuple(row[field] for field in _PIN_FIELDS)
        for row in resp.json()["data"]
        if row["target_collection_id"] in pinned["ids"].values()
    }
    assert served == _expected(pinned)


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["newer", "same", "gone", "built"])
async def test_the_detail_route_serves_the_pin_and_its_update(
    editor_client, pinned, key
):
    collection_id = pinned["ids"][key]
    resp = await editor_client.get(f"/api/target/collections/{collection_id}")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert (
        tuple(data[field] for field in _PIN_FIELDS) == _expected(pinned)[collection_id]
    )
    # The detail route's own fields are still there beside them.
    assert {"target_compounds", "sample_batches", "target_compounds_count"} <= set(data)


@pytest.mark.asyncio
async def test_a_collection_created_today_is_not_list_backed(
    editor_client, async_session_factory, ws_alpha
):
    name = f"Built today {gen_id()}"
    resp = await editor_client.post(
        "/api/target/collections",
        json={"target_collection_name": name, "workspace_id": ws_alpha["workspace_id"]},
    )
    assert resp.status_code == 201, resp.text
    async with async_session_factory() as session:
        row = (
            await session.execute(
                select(TargetCollection)
                .where(TargetCollection.workspace_id == ws_alpha["workspace_id"])
                .where(TargetCollection.target_collection_name == name)
            )
        ).scalar_one()
        collection_id = row.target_collection_id
        assert (row.reference_source_name, row.reference_source_version) == (
            None,
            None,
        )
    try:
        read = await editor_client.get(f"/api/target/collections/{collection_id}")
        assert tuple(read.json()["data"][field] for field in _PIN_FIELDS) == (
            None,
            None,
            False,
        )
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(TargetCollection).where(
                    TargetCollection.target_collection_id == collection_id
                )
            )
            await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("field", _PIN_FIELDS)
async def test_a_create_body_that_sends_the_pin_is_refused(
    editor_client, async_session_factory, ws_alpha, field
):
    name = f"Refused create {gen_id()}"
    resp = await editor_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": name,
            "workspace_id": ws_alpha["workspace_id"],
            field: True if field == "reference_update_available" else "a-list",
        },
    )
    assert resp.status_code == 422, resp.text
    assert field in resp.text
    async with async_session_factory() as session:
        assert (
            await session.execute(
                select(TargetCollection).where(
                    TargetCollection.target_collection_name == name
                )
            )
        ).first() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("field", _PIN_FIELDS)
async def test_an_update_body_that_sends_the_pin_is_refused(
    editor_client, async_session_factory, pinned, field
):
    collection_id = pinned["ids"]["newer"]
    resp = await editor_client.patch(
        f"/api/target/collections/{collection_id}",
        json={
            "target_collection_name": "Renamed",
            field: False if field == "reference_update_available" else "2",
        },
    )
    assert resp.status_code == 422, resp.text
    assert field in resp.text
    async with async_session_factory() as session:
        row = await session.get(TargetCollection, collection_id)
        assert (
            row.target_collection_name,
            row.reference_source_name,
            row.reference_source_version,
        ) == ("Pinned newer", pinned["names"]["newer"], "1")
