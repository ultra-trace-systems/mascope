"""
Tests: the routes that make a sample from a file id check that file.

``POST /api/sample/items``, ``POST /api/sample/items/process`` and
``POST /api/sample/batches/{id}/import`` take a ``sample_file_id`` per sample
in their body. Besides the batch, each file gets the rule PATCH
``/api/sample/items/{id}`` applies to a changed file: the caller is a guest
of the file's instrument workspace, or holds a sample of the file in a
workspace they read (``check_sample_file_instrument_or_item_access_bulk``).
Without it an editor of any batch could name another instrument's file and
read it through their own sample.

The controllers are replaced by recorders: what a create writes is not the
subject, and the session-scoped fixtures stay as they are.

Fixtures used:
- ``ws_alpha`` and its batch (every standard test user is a member); the
  editor is no member of the ``test-orbion`` instrument workspace
- ``acquisitions_workspace`` (the ``test-orbion`` instrument workspace) and
  ``acq_editor_user``, who holds a role there and in a workspace of its own
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete

from mascope_backend.db import (
    Dataset,
    SampleBatch,
    SampleFile,
    SampleItem,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


_ITEMS = "mascope_backend.api.routes.sample.items.sample_items_routes"
_BATCHES = "mascope_backend.api.routes.sample.batches.sample_batches_routes"
_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

#: The instrument of ``acquisitions_workspace``.
_INSTRUMENT = "test-orbion"


@pytest_asyncio.fixture
async def make_file(async_session_factory):
    """Make a file of an instrument, optionally with a sample in a batch."""
    file_ids: list[str] = []
    item_ids: list[str] = []

    async def make(instrument: str = _INSTRUMENT, held_in: str | None = None) -> str:
        file_id = gen_id()
        async with async_session_factory() as session:
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"{instrument}_{file_id}.raw",
                    instrument=instrument,
                    instrument_type="orbitrap",
                    datetime=_NOW.replace(tzinfo=None),
                    datetime_utc=_NOW,
                    length=60.0,
                    range={"min": 0, "max": 500},
                    polarity="+",
                )
            )
            file_ids.append(file_id)
            if held_in is not None:
                await session.flush()
                item_id = gen_id()
                session.add(
                    SampleItem(
                        sample_item_id=item_id,
                        sample_batch_id=held_in,
                        sample_file_id=file_id,
                        sample_item_name="Held",
                        sample_item_type="ANALYSIS",
                        sample_item_attributes={},
                        polarity="+",
                        tic=1000.0,
                        t0=0.0,
                        t1=60.0,
                        sample_item_utc_created=_NOW,
                    )
                )
                item_ids.append(item_id)
            await session.commit()
        return file_id

    yield make
    async with async_session_factory() as session:
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_item_id.in_(item_ids))
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(file_ids))
        )
        await session.commit()


@pytest_asyncio.fixture
async def acq_batch(async_session_factory, acq_editor_user):
    """A batch in a workspace of its own, where ``acq_editor_user`` is editor."""
    ids = {"workspace": gen_id(), "dataset": gen_id(), "batch": gen_id()}
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids["workspace"],
                workspace_name=f"Create file access {ids['workspace']}",
                workspace_description="Create file access tests",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=ids["workspace"],
                user_id=acq_editor_user.id,
                workspace_role="editor",
                granted_at=_NOW,
                granted_by=acq_editor_user.id,
            )
        )
        await session.flush()
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="Create file access",
                dataset_description="Create file access tests",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="Create file access",
                sample_batch_utc_created=_NOW,
            )
        )
        await session.commit()
    yield ids["batch"]
    async with async_session_factory() as session:
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_batch_id == ids["batch"])
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == ids["batch"])
        )
        await session.execute(
            delete(Dataset).where(Dataset.dataset_id == ids["dataset"])
        )
        await session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == ids["workspace"]
            )
        )
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids["workspace"])
        )
        await session.commit()


@pytest.fixture
def calls(monkeypatch):
    """Replace the three routes' controllers with recorders; return the calls."""
    recorded: dict[str, list[dict]] = {"create": [], "process": [], "import": []}

    def recorder(key):
        async def controller(**kwargs):
            recorded[key].append(kwargs)
            return {"data": {}}

        return controller

    monkeypatch.setattr(f"{_ITEMS}.create_sample_items", recorder("create"))
    monkeypatch.setattr(f"{_ITEMS}.process_sample_item", recorder("process"))
    monkeypatch.setattr(f"{_BATCHES}.import_sample_items", recorder("import"))
    return recorded


def _item(batch: str, file: str) -> dict:
    return {
        "sample_batch_id": batch,
        "sample_file_id": file,
        "sample_item_name": "Made from a file",
        "sample_item_type": "SAMPLE",
        "sample_item_attributes": {},
        "polarity": "+",
        "tic": 500.0,
        "t0": 0.0,
        "t1": 30.0,
    }


async def _post_each(client, batch: str, files: list[str]) -> dict:
    """Post the files to each of the three routes; return the responses."""
    return {
        "create": await client.post("/api/sample/items", json=_item(batch, files[0])),
        "process": await client.post(
            "/api/sample/items/process", json=_item(batch, files[0])
        ),
        "import": await client.post(
            f"/api/sample/batches/{batch}/import",
            json={"sample_items": [_item(batch, file) for file in files]},
        ),
    }


_EXPECTED_OK = {"create": 201, "process": 202, "import": 202}


def _assert_refused(responses: dict, calls: dict) -> None:
    for key, resp in responses.items():
        assert resp.status_code == 403, f"{key}: {resp.status_code} {resp.text}"
    assert calls == {"create": [], "process": [], "import": []}


def _assert_made(responses: dict, calls: dict) -> None:
    for key, resp in responses.items():
        assert resp.status_code == _EXPECTED_OK[key], f"{key}: {resp.text}"
    assert all(len(made) == 1 for made in calls.values()), calls


# ============= Refused =============


@pytest.mark.asyncio
async def test_an_editor_makes_no_sample_of_another_instruments_file(
    editor_client, alpha_batch, acquisitions_workspace, make_file, calls
):
    """An editor of the batch, no member of the file's instrument workspace,
    and no sample of the file anywhere they read: 403 from each route."""
    file = await make_file()

    _assert_refused(await _post_each(editor_client, alpha_batch, [file]), calls)


@pytest.mark.asyncio
async def test_a_file_of_an_instrument_without_a_workspace_is_refused_alike(
    editor_client, alpha_batch, make_file, calls
):
    """No instrument workspace to be a guest of: only a held sample would do."""
    file = await make_file(instrument=f"no-workspace-{gen_id(6)}")

    _assert_refused(await _post_each(editor_client, alpha_batch, [file]), calls)


@pytest.mark.asyncio
async def test_a_file_that_is_not_there_is_refused_as_a_foreign_one(
    editor_client, alpha_batch, calls
):
    """The same 403, so the answer does not tell which raw files exist."""
    _assert_refused(await _post_each(editor_client, alpha_batch, [gen_id()]), calls)


@pytest.mark.asyncio
async def test_one_foreign_file_refuses_the_whole_import(
    editor_client, alpha_batch, acquisitions_workspace, make_file, calls
):
    held = await make_file(held_in=alpha_batch)
    foreign = await make_file()

    resp = await editor_client.post(
        f"/api/sample/batches/{alpha_batch}/import",
        json={"sample_items": [_item(alpha_batch, held), _item(alpha_batch, foreign)]},
    )

    assert resp.status_code == 403, resp.text
    assert calls["import"] == []


# ============= Allowed =============


@pytest.mark.asyncio
async def test_a_member_makes_another_sample_of_a_file_their_workspace_holds(
    editor_client, alpha_batch, acquisitions_workspace, make_file, calls
):
    """No role in the instrument workspace, but a sample of the file in a
    workspace the editor reads: each route makes the sample."""
    file = await make_file(held_in=alpha_batch)

    _assert_made(await _post_each(editor_client, alpha_batch, [file]), calls)


@pytest.mark.asyncio
async def test_a_member_of_the_instrument_workspace_makes_a_sample_of_its_file(
    acq_editor_client, acq_batch, make_file, calls
):
    """A file no sample holds, of the instrument whose workspace they are in."""
    file = await make_file()

    _assert_made(await _post_each(acq_editor_client, acq_batch, [file]), calls)


@pytest.mark.asyncio
async def test_an_import_takes_each_file_by_either_path(
    acq_editor_client, acq_batch, make_file, calls
):
    """One file by the instrument workspace, one of another instrument by a
    sample the caller's workspace holds; a third, reached by neither, refuses."""
    by_instrument = await make_file()
    by_item = await make_file(instrument=f"other-{gen_id(6)}", held_in=acq_batch)
    by_neither = await make_file(instrument=f"other-{gen_id(6)}")
    url = f"/api/sample/batches/{acq_batch}/import"

    both = await acq_editor_client.post(
        url,
        json={
            "sample_items": [
                _item(acq_batch, by_instrument),
                _item(acq_batch, by_item),
            ]
        },
    )
    all_three = await acq_editor_client.post(
        url,
        json={
            "sample_items": [
                _item(acq_batch, by_instrument),
                _item(acq_batch, by_item),
                _item(acq_batch, by_neither),
            ]
        },
    )

    assert both.status_code == 202, both.text
    assert all_three.status_code == 403, all_three.text
    assert len(calls["import"]) == 1


@pytest.mark.asyncio
async def test_a_global_admin_makes_a_sample_of_any_file(
    admin_client, alpha_batch, acquisitions_workspace, make_file, calls
):
    """Global admins hold every instrument workspace (docs/authorization.md)."""
    file = await make_file()

    _assert_made(await _post_each(admin_client, alpha_batch, [file]), calls)
