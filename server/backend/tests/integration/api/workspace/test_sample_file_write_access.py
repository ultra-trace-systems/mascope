"""
Tests: changing a raw file takes a role in its instrument's workspace.

The four routes that change one sample file - ``PATCH`` and ``DELETE
/api/sample/files/{id}``, ``POST /{id}/peaks/compute`` and ``POST
/{id}/process`` - take the strict instrument check. A role in another
workspace that holds a sample of the file, its owner's included, only reads
the file: every sample of it, in any workspace, sees a change.

The controllers are replaced by recorders, so a request that passes changes
nothing and a refused one is seen not to have reached them.

Fixtures used:
- ``outsider_user``, a global editor in no workspace but the one made here
- ``acquisitions_workspace`` (the ``test-orbion`` instrument workspace) and
  the ``acq_*`` clients, which hold a role there
- ``admin_client``, a global admin, a member of neither workspace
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


_ROUTES = "mascope_backend.api.routes.sample.files.sample_files_routes"
_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

#: The instrument of ``acquisitions_workspace``.
_INSTRUMENT = "test-orbion"

#: The routes an instrument admin may call, and the one an editor may.
ADMIN_WRITES = ("edit", "delete", "compute")
WRITES = (*ADMIN_WRITES, "process")


@pytest_asyncio.fixture
async def held_file(async_session_factory, acquisitions_workspace, outsider_user):
    """A ``test-orbion`` file with one sample, in a workspace ``outsider_user``
    owns. The user holds no role in the instrument's workspace."""
    ids = {k: gen_id() for k in ("workspace", "dataset", "batch", "file", "item")}
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids["workspace"],
                workspace_name=f"File write access {ids['workspace']}",
                workspace_description="File write access tests",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            SampleFile(
                sample_file_id=ids["file"],
                filename=f"{_INSTRUMENT}_{ids['file']}.raw",
                instrument=_INSTRUMENT,
                instrument_type="orbitrap",
                datetime=_NOW.replace(tzinfo=None),
                datetime_utc=_NOW,
                length=60.0,
                range={"min": 0, "max": 500},
                polarity="+",
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=ids["workspace"],
                user_id=outsider_user.id,
                workspace_role="owner",
                granted_at=_NOW,
                granted_by=outsider_user.id,
            )
        )
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="File write access",
                dataset_description="File write access tests",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="File write access",
                sample_batch_utc_created=_NOW,
            )
        )
        await session.flush()
        session.add(
            SampleItem(
                sample_item_id=ids["item"],
                sample_batch_id=ids["batch"],
                sample_file_id=ids["file"],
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
        await session.commit()
    yield ids["file"]
    async with async_session_factory() as session:
        for model, column, key in (
            (SampleItem, SampleItem.sample_item_id, "item"),
            (SampleBatch, SampleBatch.sample_batch_id, "batch"),
            (Dataset, Dataset.dataset_id, "dataset"),
            (WorkspaceMember, WorkspaceMember.workspace_id, "workspace"),
            (Workspace, Workspace.workspace_id, "workspace"),
            (SampleFile, SampleFile.sample_file_id, "file"),
        ):
            await session.execute(delete(model).where(column == ids[key]))
        await session.commit()


@pytest_asyncio.fixture
async def own_instrument(async_session_factory, outsider_user):
    """An instrument whose workspace ``outsider_user`` is admin of."""
    instrument, workspace_id = "test-own", gen_id()
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=workspace_id,
                workspace_name=f"Acquisitions {instrument}",
                workspace_description="File write access tests",
                workspace_status="active",
                is_system=True,
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=workspace_id,
                user_id=outsider_user.id,
                workspace_role="admin",
                granted_at=_NOW,
                granted_by=outsider_user.id,
            )
        )
        await session.commit()
    yield instrument
    async with async_session_factory() as session:
        await session.execute(
            delete(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
        )
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace_id)
        )
        await session.commit()


@pytest.fixture
def reached(monkeypatch) -> list[str]:
    """Replace what the four routes call with recorders; return the calls."""
    calls: list[str] = []

    def recorder(name, answer=None):
        async def controller(*_args, **_kwargs):
            calls.append(name)
            return answer

        return controller

    async def stub(*_args, **_kwargs):
        return None

    async def claimed(*_args, **_kwargs):
        return True

    monkeypatch.setattr(f"{_ROUTES}.update_sample_file", recorder("edit", {"data": {}}))
    monkeypatch.setattr(f"{_ROUTES}.delete_sample_file", recorder("delete"))
    monkeypatch.setattr(f"{_ROUTES}.compute_sample_file_peaks", recorder("compute"))
    monkeypatch.setattr(
        f"{_ROUTES}.spawn_auto_process_sample_file", recorder("process")
    )
    monkeypatch.setattr(f"{_ROUTES}.get_access_token", stub)
    monkeypatch.setattr(f"{_ROUTES}.modes_to_rebind", stub)
    monkeypatch.setattr(f"{_ROUTES}.claim_for_processing", claimed)
    return calls


async def _write(client, route: str, file_id: str, instrument: str = _INSTRUMENT):
    """Send one of the four writes for the file; an edit names ``instrument``."""
    path = f"/api/sample/files/{file_id}"
    if route == "edit":
        return await client.patch(
            path,
            json={
                "filename": f"{instrument}_{file_id}.raw",
                "instrument": instrument,
                "datetime": "2026-01-01T00:00:00",
                "datetime_utc": "2026-01-01T00:00:00Z",
                "length": 60.0,
                "range": [0, 500],
                "polarity": "+",
            },
        )
    if route == "delete":
        return await client.delete(path)
    suffix = {"compute": "peaks/compute", "process": "process"}[route]
    return await client.post(f"{path}/{suffix}")


@pytest.mark.asyncio
@pytest.mark.parametrize("route", WRITES)
async def test_a_role_where_a_sample_is_held_does_not_change_the_file(
    outsider_client, held_file, reached, route
):
    resp = await _write(outsider_client, route, held_file)

    assert resp.status_code == 403
    assert reached == []


@pytest.mark.asyncio
async def test_the_file_is_not_moved_to_an_instrument_the_caller_administers(
    outsider_client, held_file, own_instrument, reached
):
    # An edit also checks the instrument it names, which passes here: only the
    # check on the file as it is stored stands in the way.
    resp = await _write(outsider_client, "edit", held_file, own_instrument)

    assert resp.status_code == 403
    assert reached == []


@pytest.mark.asyncio
async def test_an_editor_of_the_instrument_does_not_move_the_file_to_their_own(
    async_session_factory,
    outsider_client,
    outsider_user,
    acquisitions_workspace,
    held_file,
    own_instrument,
    reached,
):
    # Admin where the file would go and editor where it is: the check on the
    # stored file has to ask for admin, not for the editor role they hold.
    async with async_session_factory() as session:
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=acquisitions_workspace,
                user_id=outsider_user.id,
                workspace_role="editor",
                granted_at=_NOW,
                granted_by=outsider_user.id,
            )
        )
        await session.commit()

    resp = await _write(outsider_client, "edit", held_file, own_instrument)

    assert resp.status_code == 403
    assert reached == []


@pytest.mark.asyncio
async def test_a_role_where_a_sample_is_held_still_reads_the_file(
    outsider_client, held_file
):
    path = f"/api/sample/files/{held_file}"

    assert (await outsider_client.get(path)).status_code == 200
    assert (await outsider_client.get(f"{path}/items")).status_code == 200
    download = await outsider_client.post(
        "/api/file/download", json={"sample_file_ids": [held_file]}
    )
    assert download.status_code == 202


@pytest.mark.asyncio
@pytest.mark.parametrize("route", WRITES)
async def test_an_admin_of_the_instrument_changes_the_file(
    acq_admin_client, held_file, reached, route
):
    resp = await _write(acq_admin_client, route, held_file)

    assert resp.is_success, resp.text
    assert reached == [route]


@pytest.mark.asyncio
@pytest.mark.parametrize("route", WRITES)
async def test_a_global_admin_changes_the_file(admin_client, held_file, reached, route):
    resp = await _write(admin_client, route, held_file)

    assert resp.is_success, resp.text
    assert reached == [route]


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ADMIN_WRITES)
async def test_an_editor_of_the_instrument_is_below_the_admin_writes(
    acq_editor_client, held_file, reached, route
):
    resp = await _write(acq_editor_client, route, held_file)

    assert resp.status_code == 403
    assert reached == []


@pytest.mark.asyncio
async def test_an_editor_of_the_instrument_processes_the_file(
    acq_editor_client, held_file, reached
):
    resp = await _write(acq_editor_client, "process", held_file)

    assert resp.status_code == 202
    assert reached == ["process"]


@pytest.mark.asyncio
async def test_a_guest_of_the_instrument_does_not_process_the_file(
    acq_guest_client, held_file, reached
):
    resp = await _write(acq_guest_client, "process", held_file)

    assert resp.status_code == 403
    assert reached == []
