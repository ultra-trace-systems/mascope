from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select

from mascope_backend.api.new.workspaces.dependencies import (
    ALL_WORKSPACES,
    where_collection_batch_reachable,
)
from mascope_backend.db import (
    Dataset,
    SampleBatch,
    TargetCollection,
    TargetCollectionInSampleBatch,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


"""
Tests: Workspace scoping of collection <-> batch associations.

The invariant: a workspace-scoped collection may only be associated with
batches of its own workspace; global collections (workspace_id=NULL) may span
workspaces. The invariant is enforced from both directions (collection
create/update and batch update), and changing a collection's batch
associations additionally requires editor access to the workspaces of the
batches being added or removed - preserved associations are exempt, so a
global collection with associations in other workspaces stays manageable.

A global collection is readable by everyone, its batches are not: a caller is
shown, and replaces, only the associations of the batches they can reach.
"""


def _batch(dataset_id: str, name: str) -> SampleBatch:
    return SampleBatch(
        sample_batch_id=gen_id(),
        dataset_id=dataset_id,
        sample_batch_name=name,
        sample_batch_utc_created=datetime.now(timezone.utc),
    )


@pytest_asyncio.fixture
async def scratch_alpha_batch(async_session_factory, alpha_dataset):
    """Per-test batch in the Alpha dataset (safe to mutate)."""
    batch = _batch(alpha_dataset, "Scope Test Alpha Batch")
    async with async_session_factory() as session:
        session.add(batch)
        await session.commit()
    return batch.sample_batch_id


@pytest_asyncio.fixture
async def scratch_beta_batch(async_session_factory, beta_dataset):
    """Per-test batch in the Beta dataset (safe to mutate)."""
    batch = _batch(beta_dataset, "Scope Test Beta Batch")
    async with async_session_factory() as session:
        session.add(batch)
        await session.commit()
    return batch.sample_batch_id


@pytest_asyncio.fixture
async def alpha_collection(async_session_factory, ws_alpha):
    """Per-test TARGETS collection scoped to workspace Alpha."""
    tc_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            TargetCollection(
                target_collection_id=tc_id,
                target_collection_name="Scope Test Alpha",
                target_collection_type="TARGETS",
                workspace_id=ws_alpha["workspace_id"],
            )
        )
        await session.commit()
    return tc_id


@pytest_asyncio.fixture
async def global_collection(async_session_factory):
    """Per-test global TARGETS collection."""
    tc_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            TargetCollection(
                target_collection_id=tc_id,
                target_collection_name="Scope Test Global",
                target_collection_type="TARGETS",
                workspace_id=None,
            )
        )
        await session.commit()
    return tc_id


@pytest_asyncio.fixture
async def global_collection_with_beta_batch(async_session_factory, scratch_beta_batch):
    """Per-test global collection already associated with a Beta batch."""
    tc_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            TargetCollection(
                target_collection_id=tc_id,
                target_collection_name="Scope Test Global+Beta",
                target_collection_type="TARGETS",
                workspace_id=None,
            )
        )
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=tc_id,
                sample_batch_id=scratch_beta_batch,
            )
        )
        await session.commit()
    return tc_id


# ============= Collection side: scope validation =============


@pytest.mark.asyncio
async def test_create_with_out_of_scope_batch_conflict(
    owner_client, ws_alpha, scratch_beta_batch
):
    """A workspace-scoped collection cannot be created with batches from
    another workspace, even by a superuser."""
    resp = await owner_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": "Cross-WS Create",
            "workspace_id": ws_alpha["workspace_id"],
            "sample_batch_ids": [scratch_beta_batch],
        },
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_create_with_in_scope_batch(owner_client, ws_alpha, scratch_alpha_batch):
    """A workspace-scoped collection can be created with its own workspace's
    batches."""
    resp = await owner_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": "In-Scope Create",
            "workspace_id": ws_alpha["workspace_id"],
            "sample_batch_ids": [scratch_alpha_batch],
        },
    )
    assert resp.status_code == 201


@pytest.mark.asyncio
async def test_create_global_with_cross_workspace_batches(
    owner_client, scratch_alpha_batch, scratch_beta_batch
):
    """A global collection may be associated with batches in any workspace."""
    resp = await owner_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": "Global Cross-WS Create",
            "workspace_id": None,
            "sample_batch_ids": [scratch_alpha_batch, scratch_beta_batch],
        },
    )
    assert resp.status_code == 201


@pytest.mark.asyncio
async def test_update_with_out_of_scope_batch_conflict(
    owner_client, alpha_collection, scratch_beta_batch
):
    """A workspace-scoped collection cannot be assigned batches from another
    workspace on update, even by a superuser."""
    resp = await owner_client.patch(
        f"/api/target/collections/{alpha_collection}",
        json={"sample_batch_ids": [scratch_beta_batch]},
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_update_with_in_scope_batch_as_editor(
    editor_client, alpha_collection, scratch_alpha_batch
):
    """A workspace editor can manage their collection's batches within the
    workspace (batches-only payload, as sent by the Manage batches dialog)."""
    resp = await editor_client.patch(
        f"/api/target/collections/{alpha_collection}",
        json={"sample_batch_ids": [scratch_alpha_batch]},
    )
    assert resp.status_code == 200


# ============= Collection side: batch-change ACL =============


@pytest.mark.asyncio
async def test_create_with_foreign_batch_forbidden(
    editor_client, ws_alpha, scratch_beta_batch
):
    """An alpha editor cannot create a collection referencing a beta batch
    (no membership in beta)."""
    resp = await editor_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": "Foreign Batch Create",
            "workspace_id": ws_alpha["workspace_id"],
            "sample_batch_ids": [scratch_beta_batch],
        },
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_update_preserving_foreign_batches_allowed(
    admin_client,
    global_collection_with_beta_batch,
    scratch_alpha_batch,
    scratch_beta_batch,
):
    """A global admin without beta membership can change a global collection's
    alpha associations while preserving its beta associations."""
    resp = await admin_client.patch(
        f"/api/target/collections/{global_collection_with_beta_batch}",
        json={"sample_batch_ids": [scratch_beta_batch, scratch_alpha_batch]},
    )
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_update_removing_foreign_batch_forbidden(
    admin_client, global_collection_with_beta_batch
):
    """A global admin without beta membership cannot remove a global
    collection's beta associations."""
    resp = await admin_client.patch(
        f"/api/target/collections/{global_collection_with_beta_batch}",
        json={"sample_batch_ids": []},
    )
    assert resp.status_code == 403


# ============= Collection side: batches-only updates by editors =============


@pytest.mark.asyncio
async def test_batches_only_update_of_global_collection_as_editor(
    editor_client, global_collection, scratch_alpha_batch
):
    """A workspace editor can bulk-assign a global collection to their own
    workspace's batches via the collection-side Edit batches route."""
    resp = await editor_client.patch(
        f"/api/target/collections/{global_collection}",
        json={"sample_batch_ids": [scratch_alpha_batch]},
    )
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_batches_only_update_of_global_collection_foreign_batch_forbidden(
    editor_client, global_collection, scratch_beta_batch
):
    """An alpha editor cannot assign a global collection to beta batches."""
    resp = await editor_client.patch(
        f"/api/target/collections/{global_collection}",
        json={"sample_batch_ids": [scratch_beta_batch]},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_global_collection_field_update_still_requires_admin(
    editor_client, global_collection, scratch_alpha_batch
):
    """Mixing basic-field changes into the payload keeps the admin gate on
    global collections."""
    resp = await editor_client.patch(
        f"/api/target/collections/{global_collection}",
        json={
            "target_collection_name": "Renamed Global",
            "sample_batch_ids": [scratch_alpha_batch],
        },
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_batches_only_update_as_guest_forbidden(
    guest_client, global_collection, scratch_alpha_batch
):
    """A guest (read-only member) cannot change a global collection's batch
    associations in their workspace."""
    resp = await guest_client.patch(
        f"/api/target/collections/{global_collection}",
        json={"sample_batch_ids": [scratch_alpha_batch]},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_batches_only_update_as_outsider_forbidden(
    outsider_client, alpha_collection, scratch_alpha_batch
):
    """A non-member cannot change a workspace collection's associations at
    all (no read access to the collection)."""
    resp = await outsider_client.patch(
        f"/api/target/collections/{alpha_collection}",
        json={"sample_batch_ids": [scratch_alpha_batch]},
    )
    assert resp.status_code == 403


# ============= A global collection's batches, as each caller reaches them =============


ASSOCIATIONS = "/api/target/associations/target_collections_in_sample_batch"


@pytest_asyncio.fixture
async def shared_collection(
    async_session_factory,
    global_collection_with_beta_batch,
    scratch_alpha_batch,
):
    """Per-test global collection used by a batch of Alpha and one of Beta."""
    async with async_session_factory() as session:
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=global_collection_with_beta_batch,
                sample_batch_id=scratch_alpha_batch,
            )
        )
        await session.commit()
    return global_collection_with_beta_batch


async def _linked(async_session_factory, collection_id: str) -> set[str]:
    """The batches the collection is associated with, as stored."""
    async with async_session_factory() as session:
        return set(
            (
                await session.execute(
                    select(TargetCollectionInSampleBatch.sample_batch_id).where(
                        TargetCollectionInSampleBatch.target_collection_id
                        == collection_id
                    )
                )
            ).scalars()
        )


async def _shown(client, collection_id: str) -> set[str]:
    """The batches both reads show ``client``, each with an honest count."""
    detail = await client.get(f"/api/target/collections/{collection_id}")
    assert detail.status_code == 200, detail.text
    record = detail.json()["data"]
    ids = [batch["sample_batch_id"] for batch in record["sample_batches"]]
    assert record["sample_batches_count"] == len(ids)

    listing = await client.get(
        ASSOCIATIONS, params={"target_collection_id": collection_id}
    )
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["results"] == len(body["data"])
    assert sorted(row["sample_batch_id"] for row in body["data"]) == sorted(ids)
    return set(ids)


@pytest.mark.asyncio
async def test_outsider_is_shown_no_batches_of_a_global_collection(
    outsider_client, shared_collection
):
    """An account in no workspace reads the collection, not who uses it."""
    assert await _shown(outsider_client, shared_collection) == set()


@pytest.mark.asyncio
async def test_member_is_shown_their_own_batches_of_a_global_collection(
    guest_client, shared_collection, scratch_alpha_batch, alpha_dataset
):
    """A guest of Alpha is shown Alpha's batch, with its name and dataset."""
    assert await _shown(guest_client, shared_collection) == {scratch_alpha_batch}
    resp = await guest_client.get(f"/api/target/collections/{shared_collection}")
    assert resp.json()["data"]["sample_batches"] == [
        {
            "dataset_id": alpha_dataset,
            "sample_batch_id": scratch_alpha_batch,
            "sample_batch_name": "Scope Test Alpha Batch",
        }
    ]


@pytest.mark.asyncio
async def test_global_admin_and_superuser_are_shown_every_batch(
    admin_client,
    owner_client,
    shared_collection,
    scratch_alpha_batch,
    scratch_beta_batch,
):
    """A global admin is no member of Beta and is shown its batch all the
    same: they manage the global collections."""
    every = {scratch_alpha_batch, scratch_beta_batch}
    assert await _shown(admin_client, shared_collection) == every
    assert await _shown(owner_client, shared_collection) == every


@pytest.mark.asyncio
async def test_editor_saves_their_batches_and_the_hidden_link_survives(
    editor_client,
    async_session_factory,
    shared_collection,
    alpha_batch,
    scratch_alpha_batch,
    scratch_beta_batch,
):
    """An Alpha editor replaces the list they were shown: their batch is
    swapped for another, Beta's stays, and the answer does not name it."""
    resp = await editor_client.patch(
        f"/api/target/collections/{shared_collection}",
        json={"sample_batch_ids": [alpha_batch]},
    )
    assert resp.status_code == 200, resp.text
    assert scratch_beta_batch not in resp.text
    answered = resp.json()["data"]["sample_batch"]
    assert [link["sample_batch_id"] for link in answered] == [alpha_batch]
    assert await _linked(async_session_factory, shared_collection) == {
        alpha_batch,
        scratch_beta_batch,
    }


@pytest.mark.asyncio
async def test_editor_clears_their_batches_and_the_hidden_link_survives(
    editor_client, async_session_factory, shared_collection, scratch_beta_batch
):
    """An empty list detaches every batch the editor was shown, no other."""
    resp = await editor_client.patch(
        f"/api/target/collections/{shared_collection}",
        json={"sample_batch_ids": []},
    )
    assert resp.status_code == 200, resp.text
    assert await _linked(async_session_factory, shared_collection) == {
        scratch_beta_batch
    }


@pytest.mark.asyncio
async def test_naming_a_hidden_batch_is_refused_even_when_it_is_linked(
    editor_client,
    async_session_factory,
    shared_collection,
    scratch_alpha_batch,
    scratch_beta_batch,
):
    """Naming Beta's batch is refused linked or not, so the answer does not
    tell an Alpha editor which."""
    resp = await editor_client.patch(
        f"/api/target/collections/{shared_collection}",
        json={"sample_batch_ids": [scratch_alpha_batch, scratch_beta_batch]},
    )
    assert resp.status_code == 403
    assert await _linked(async_session_factory, shared_collection) == {
        scratch_alpha_batch,
        scratch_beta_batch,
    }


@pytest_asyncio.fixture
async def editor_as_beta_guest(async_session_factory, ws_beta, test_users):
    """The Alpha editor, also a guest of Beta for the test."""
    member = WorkspaceMember(
        workspace_member_id=gen_id(),
        workspace_id=ws_beta["workspace_id"],
        user_id=test_users["editor"].id,
        workspace_role="guest",
        granted_at=datetime.now(timezone.utc),
        granted_by=test_users["owner"].id,
    )
    async with async_session_factory() as session:
        session.add(member)
        await session.commit()
    yield
    async with async_session_factory() as session:
        await session.delete(
            await session.get(WorkspaceMember, member.workspace_member_id)
        )
        await session.commit()


@pytest.mark.asyncio
async def test_detaching_a_batch_one_only_reads_is_refused(
    editor_client,
    editor_as_beta_guest,
    async_session_factory,
    shared_collection,
    scratch_alpha_batch,
    scratch_beta_batch,
):
    """A guest of Beta is shown its batch: keeping it is fine, and leaving it
    out is a removal, which needs the editor role there."""
    every = {scratch_alpha_batch, scratch_beta_batch}
    assert await _shown(editor_client, shared_collection) == every
    url = f"/api/target/collections/{shared_collection}"

    kept = await editor_client.patch(url, json={"sample_batch_ids": list(every)})
    assert kept.status_code == 200, kept.text
    dropped = await editor_client.patch(
        url, json={"sample_batch_ids": [scratch_alpha_batch]}
    )
    assert dropped.status_code == 403
    assert await _linked(async_session_factory, shared_collection) == every


def test_a_missing_batch_scope_fails_closed():
    stmt = select(TargetCollectionInSampleBatch)
    with pytest.raises(TypeError, match="workspace scope"):
        where_collection_batch_reachable(stmt, None)
    assert where_collection_batch_reachable(stmt, ALL_WORKSPACES) is stmt


# ============= Batch side: scope validation =============


@pytest.mark.asyncio
async def test_batch_update_with_out_of_scope_collection_conflict(
    owner_client, scratch_alpha_batch, beta_target_collection
):
    """A batch cannot be assigned a collection scoped to another workspace."""
    resp = await owner_client.patch(
        f"/api/sample/batches/{scratch_alpha_batch}",
        json={"target_collection_ids": [beta_target_collection]},
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_batch_update_with_global_collection(
    editor_client, scratch_alpha_batch, global_collection
):
    """A workspace editor can assign a global collection to their batch
    without collection-mutation rights."""
    resp = await editor_client.patch(
        f"/api/sample/batches/{scratch_alpha_batch}",
        json={"target_collection_ids": [global_collection]},
    )
    assert resp.status_code == 200


# ============= Instrument (system) workspaces =============
#
# An editor of an instrument's workspace may scope a collection to it, as to
# any workspace they edit, and attach it to that workspace's acquisition
# batches. The collection is then that workspace's: its members read it, and
# nobody else lists or reads it. The scope list of the collection dialog
# offers a system workspace on this rule (MAS-1430), so these pin what the
# routes do with such a collection.


@pytest_asyncio.fixture
async def acquisition_batch(async_session_factory, acquisitions_workspace):
    """Per-test acquisition batch in a dataset of the instrument workspace."""
    dataset_id = gen_id()
    batch = _batch(dataset_id, "Scope Test Acquisition Batch")
    batch.sample_batch_type = "ACQUISITION"
    async with async_session_factory() as session:
        session.add(
            Dataset(
                dataset_id=dataset_id,
                workspace_id=acquisitions_workspace,
                dataset_name=f"Scope Test Acquisitions {dataset_id}",
                dataset_type="ACQUISITION",
                instrument="test-orbion",
                dataset_utc_created=datetime.now(timezone.utc),
            )
        )
        await session.flush()
        session.add(batch)
        await session.commit()
    return batch.sample_batch_id


@pytest_asyncio.fixture
async def system_collection(acq_editor_client, acquisitions_workspace):
    """Per-test collection an instrument-workspace editor scoped to it."""
    resp = await acq_editor_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": f"Scope Test System {gen_id()}",
            "target_collection_type": "TARGETS",
            "workspace_id": acquisitions_workspace,
        },
    )
    assert resp.status_code == 201, resp.text
    return _created_id(resp)


def _created_id(resp) -> str:
    body = resp.json()
    return body.get("data", body)["target_collection_id"]


def _listed_ids(resp) -> list[str]:
    assert resp.status_code == 200, resp.text
    return [c["target_collection_id"] for c in resp.json()["data"]]


@pytest.mark.asyncio
async def test_system_workspace_editor_creates_collection_with_its_batch(
    acq_editor_client, acquisitions_workspace, acquisition_batch
):
    """An editor of an instrument workspace, with no global admin role,
    creates a collection scoped to it holding one of its acquisition
    batches."""
    resp = await acq_editor_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": f"System Create {gen_id()}",
            "target_collection_type": "TARGETS",
            "workspace_id": acquisitions_workspace,
            "sample_batch_ids": [acquisition_batch],
        },
    )
    assert resp.status_code == 201, resp.text
    read = await acq_editor_client.get(f"/api/target/collections/{_created_id(resp)}")
    assert read.status_code == 200
    created = read.json()["data"]
    assert created["workspace_id"] == acquisitions_workspace
    batch_ids = [b["sample_batch_id"] for b in created["sample_batches"]]
    assert batch_ids == [acquisition_batch]


@pytest.mark.asyncio
async def test_system_workspace_editor_attaches_collection_from_the_batch(
    acq_editor_client, system_collection, acquisition_batch
):
    """The same editor attaches the collection from the acquisition batch's
    side."""
    resp = await acq_editor_client.patch(
        f"/api/sample/batches/{acquisition_batch}",
        json={"target_collection_ids": [system_collection]},
    )
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_system_workspace_guest_cannot_create_collection(
    acq_guest_client, acquisitions_workspace
):
    """A guest of the instrument workspace may not scope a collection to
    it."""
    resp = await acq_guest_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": f"Guest Create {gen_id()}",
            "workspace_id": acquisitions_workspace,
        },
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_system_workspace_guest_reads_collection(
    acq_guest_client, system_collection
):
    """A guest of the instrument workspace lists and reads its collection."""
    assert system_collection in _listed_ids(
        await acq_guest_client.get("/api/target/collections")
    )
    resp = await acq_guest_client.get(f"/api/target/collections/{system_collection}")
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_system_workspace_guest_cannot_change_collection(
    acq_guest_client, system_collection, acquisition_batch
):
    """A guest of the instrument workspace changes neither the collection's
    fields nor its batches."""
    renamed = await acq_guest_client.patch(
        f"/api/target/collections/{system_collection}",
        json={"target_collection_name": "Renamed by a guest"},
    )
    assert renamed.status_code == 403
    attached = await acq_guest_client.patch(
        f"/api/target/collections/{system_collection}",
        json={"sample_batch_ids": [acquisition_batch]},
    )
    assert attached.status_code == 403


@pytest.mark.asyncio
async def test_other_workspace_member_does_not_see_system_collection(
    editor_client, system_collection
):
    """A member of another workspace only neither lists the instrument
    workspace's collection nor reads it by id."""
    assert system_collection not in _listed_ids(
        await editor_client.get("/api/target/collections")
    )
    resp = await editor_client.get(f"/api/target/collections/{system_collection}")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_other_workspace_member_cannot_attach_system_collection(
    editor_client, system_collection, scratch_alpha_batch
):
    """Nor attaches it to a batch of their own workspace: the batch route
    refuses a collection of another workspace with a conflict, before and
    whatever the access to it."""
    resp = await editor_client.patch(
        f"/api/sample/batches/{scratch_alpha_batch}",
        json={"target_collection_ids": [system_collection]},
    )
    assert resp.status_code == 409
