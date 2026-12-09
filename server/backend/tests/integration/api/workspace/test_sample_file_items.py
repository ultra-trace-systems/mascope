"""
Tests: the samples of a raw file, counted on its Raw files row
(``sample_item_count``) and listed with their chain
(``GET /api/sample/files/{sample_file_id}/items``).

Both are scoped to the workspaces ``GET /api/workspaces`` lists to the
caller: the ones they are a member of, every workspace for a superuser. A
global admin sees every file in Raw files, but is counted and shown only the
items of their own workspaces (docs/dev/raw_file_sample_links.md, 2.3, 4.1
and 4.2).

The layout, one file with seven items (``Acquisitions links-orbi`` is the
instrument's system workspace):

    Links analysis A (archived)  Links dataset 1  Links batch 1  t0 600, t0 0
                                                  Links batch 2  t0 0
                                 Links dataset 2  Links batch 0  t0 0
    Links analysis B             Links dataset 0  Links batch 0  t0 0
    Acquisitions links-orbi      2026             ... neg acquisition  -
                                                  ... pos acquisition  +

Each pair of neighbours in the expected order is told apart by one term of
the order, and the terms after it would put the pair the other way round, so
the list changes if any term is dropped. A second file of the instrument has
no items.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from mascope_backend.api.controllers.sample.files.sample_files_controller import (
    _count_items_by_file,
    get_sample_files,
)
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.db import (
    Dataset,
    SampleBatch,
    SampleFile,
    SampleItem,
    User,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


INSTRUMENT = "links-orbi"
LIST_ROUTES = ["/api/sample/files", "/api/sample/files/recent"]
# Inside the recent route's default look-back of one day.
_ACQUIRED = datetime.now(timezone.utc) - timedelta(hours=1)


def _workspace(session, name: str, *, system: bool = False, status: str = "active"):
    workspace_id = gen_id()
    session.add(
        Workspace(
            workspace_id=workspace_id,
            workspace_name=name,
            workspace_status=status,
            is_system=system,
        )
    )
    return workspace_id


def _dataset(session, workspace_id: str, name: str, kind: str = "ANALYSIS"):
    dataset_id = gen_id()
    session.add(
        Dataset(
            dataset_id=dataset_id,
            workspace_id=workspace_id,
            dataset_name=name,
            dataset_type=kind,
        )
    )
    return dataset_id


def _batch(session, dataset_id: str, name: str, kind: str = "ANALYSIS"):
    batch_id = gen_id()
    session.add(
        SampleBatch(
            sample_batch_id=batch_id,
            dataset_id=dataset_id,
            sample_batch_name=name,
            sample_batch_type=kind,
        )
    )
    return batch_id


def _file(session, suffix: str):
    file_id = gen_id()
    filename = f"{INSTRUMENT}_{suffix}_{file_id}.raw"
    session.add(
        SampleFile(
            sample_file_id=file_id,
            filename=filename,
            instrument=INSTRUMENT,
            datetime=_ACQUIRED.replace(tzinfo=None),
            datetime_utc=_ACQUIRED,
            length=1800.0,
            range={"min": 50, "max": 500},
            polarity="+-",
        )
    )
    return file_id, filename


def _user(session, name: str, role_id: int):
    user = User(
        email=f"{name}-{gen_id(6).lower()}@test.com",
        username=f"{name}_{gen_id(6)}",
        hashed_password="123456",
        is_active=True,
        is_verified=False,
        role_id=role_id,
    )
    session.add(user)
    return user


@pytest_asyncio.fixture(scope="module")
async def layout(async_session_factory, roles):
    """The workspaces, the two files, the items and the users of this module."""
    async with async_session_factory() as session:
        ws_a = _workspace(session, "Links analysis A", status="archived")
        ws_b = _workspace(session, "Links analysis B")
        ws_acq = _workspace(session, f"Acquisitions {INSTRUMENT}", system=True)
        await session.flush()

        ds_1 = _dataset(session, ws_a, "Links dataset 1")
        ds_2 = _dataset(session, ws_a, "Links dataset 2")
        ds_0 = _dataset(session, ws_b, "Links dataset 0")
        ds_year = _dataset(session, ws_acq, "2026", kind="ACQUISITION")
        await session.flush()

        b_1 = _batch(session, ds_1, "Links batch 1")
        b_2 = _batch(session, ds_1, "Links batch 2")
        b_a0 = _batch(session, ds_2, "Links batch 0")
        b_b0 = _batch(session, ds_0, "Links batch 0")
        # Named and added so that neither the id nor the order they were
        # written in puts negative after positive: only the name does.
        b_pos = _batch(session, ds_year, "2026-01-01 pos acquisition", "ACQUISITION")
        b_neg = _batch(session, ds_year, "2026-01-01 neg acquisition", "ACQUISITION")
        file_id, filename = _file(session, "both")
        empty_id, empty_name = _file(session, "empty")
        await session.flush()

        items = {}

        def item(key, batch_id, t0, polarity="+", kind="ANALYSIS"):
            items[key] = gen_id()
            session.add(
                SampleItem(
                    sample_item_id=items[key],
                    sample_batch_id=batch_id,
                    sample_file_id=file_id,
                    sample_item_name=f"Links item {key}",
                    sample_item_type=kind,
                    sample_item_attributes={},
                    polarity=polarity,
                    t0=t0,
                    t1=t0 + 60.0,
                )
            )

        # The later window first, so the order they were written in is not
        # the order of t0.
        item("a1-late", b_1, 600.0)
        item("a1-early", b_1, 0.0)
        item("a2", b_2, 0.0)
        item("a0", b_a0, 0.0)
        item("b0", b_b0, 0.0)
        item("pos", b_pos, 0.0, "+", "ACQUISITION")
        item("neg", b_neg, 0.0, "-", "ACQUISITION")

        acq_member = _user(session, "links_acq", roles["guest"].role_id)
        analyst = _user(session, "links_analyst", roles["guest"].role_id)
        global_admin = _user(session, "links_admin", roles["admin"].role_id)
        await session.flush()
        for user, workspace_id in ((acq_member, ws_acq), (analyst, ws_b)):
            session.add(
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=workspace_id,
                    user_id=user.id,
                    workspace_role="guest",
                )
            )
        await session.commit()
        for user in (acq_member, analyst, global_admin):
            await session.refresh(user)

    yield SimpleNamespace(
        file_id=file_id,
        filename=filename,
        empty_id=empty_id,
        empty_name=empty_name,
        items=items,
        ws_b=ws_b,
        ds_0=ds_0,
        b_b0=b_b0,
        b_pos=b_pos,
        b_neg=b_neg,
        acq_member=acq_member,
        analyst=analyst,
        global_admin=global_admin,
    )

    async with async_session_factory() as session:
        # Datasets, batches, items and memberships go with their workspaces
        # and files and users (ON DELETE CASCADE).
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_([file_id, empty_id]))
        )
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id.in_([ws_a, ws_b, ws_acq]))
        )
        await session.execute(
            delete(User).where(
                User.id.in_([acq_member.id, analyst.id, global_admin.id])
            )
        )
        await session.commit()


@pytest.fixture
def client_for(create_jwt_auth_token):
    """An AsyncClient signed in as a given user."""

    def make(user: User) -> AsyncClient:
        from mascope_backend.app.fast import fast

        return AsyncClient(
            transport=ASGITransport(app=fast),
            base_url="http://test",
            cookies={auth_settings.COOKIE_NAME: create_jwt_auth_token(user)},
        )

    return make


async def _row(client: AsyncClient, route: str, filename: str) -> dict:
    """The one row a list route answers for ``filename``."""
    resp = await client.get(route, params={"filename": filename})
    assert resp.status_code == 200, resp.text
    (row,) = resp.json()["data"]
    return row


async def _items(client: AsyncClient, sample_file_id: str) -> list[dict]:
    """The items route's rows for a file, checking its ``results``."""
    resp = await client.get(f"/api/sample/files/{sample_file_id}/items")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["results"] == len(body["data"])
    return body["data"]


# ============= Each caller's scope =============


@pytest.mark.asyncio
@pytest.mark.parametrize("route", LIST_ROUTES)
async def test_an_instrument_member_gets_both_acquisition_items(
    layout, client_for, route
):
    """Acquired in both polarities: two items, in two batches, and no others."""
    async with client_for(layout.acq_member) as client:
        row = await _row(client, route, layout.filename)
        items = await _items(client, layout.file_id)

    assert row["sample_item_count"] == 2
    assert [i["sample_item_id"] for i in items] == [
        layout.items["neg"],
        layout.items["pos"],
    ]
    assert [i["sample_batch_id"] for i in items] == [layout.b_neg, layout.b_pos]
    assert [i["polarity"] for i in items] == ["-", "+"]
    assert {i["workspace_is_system"] for i in items} == {True}
    assert {i["sample_batch_type"] for i in items} == {"ACQUISITION"}


@pytest.mark.asyncio
@pytest.mark.parametrize("route", LIST_ROUTES)
async def test_a_member_of_one_analysis_workspace_gets_its_item_alone(
    layout, client_for, route
):
    """The file shows through the item; the acquisition items stay out."""
    async with client_for(layout.analyst) as client:
        row = await _row(client, route, layout.filename)
        items = await _items(client, layout.file_id)

    assert row["sample_item_count"] == 1
    assert items == [
        {
            "sample_file_id": layout.file_id,
            "sample_item_id": layout.items["b0"],
            "sample_item_name": "Links item b0",
            "sample_item_type": "ANALYSIS",
            "polarity": "+",
            "t0": 0.0,
            "t1": 60.0,
            "sample_batch_id": layout.b_b0,
            "sample_batch_name": "Links batch 0",
            "sample_batch_type": "ANALYSIS",
            "dataset_id": layout.ds_0,
            "dataset_name": "Links dataset 0",
            "workspace_id": layout.ws_b,
            "workspace_name": "Links analysis B",
            "workspace_is_system": False,
            "workspace_status": "active",
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("route", LIST_ROUTES)
async def test_a_global_admin_who_is_no_member_sees_the_file_with_none(
    layout, client_for, route
):
    """Every file is listed to a global admin, but no workspace opens to one."""
    async with client_for(layout.global_admin) as client:
        row = await _row(client, route, layout.filename)
        items = await _items(client, layout.file_id)

    assert row["sample_item_count"] == 0
    assert items == []


@pytest.mark.asyncio
@pytest.mark.parametrize("route", LIST_ROUTES)
async def test_a_superuser_gets_every_item_own_work_first(layout, owner_client, route):
    """Non-system first, then workspace, dataset and batch name, then t0;
    an archived workspace's items included."""
    row = await _row(owner_client, route, layout.filename)
    items = await _items(owner_client, layout.file_id)

    assert row["sample_item_count"] == 7
    assert [i["sample_item_id"] for i in items] == [
        layout.items[key]
        for key in ("a1-early", "a1-late", "a2", "a0", "b0", "neg", "pos")
    ]
    assert [i["workspace_status"] for i in items[:4]] == ["archived"] * 4


@pytest_asyncio.fixture
async def twins(async_session_factory):
    """A file of another instrument whose items sit in look-alikes, in its
    acquisition workspace: the year's ACQUISITION dataset and a user dataset
    named the same, the year's positive and negative acquisition batches
    named alike, and an analysis batch of that name in the user dataset.

    The ids share a prefix and end in A, B, C, so their order is fixed
    whatever the database's collation. The batches' ids alternate between
    the datasets, and two items tie on everything but their id and were
    written id-last first, so the list changes if any id term of the order
    is dropped.
    """

    def ids(n: int) -> list[str]:
        prefix = gen_id(15)
        return [prefix + letter for letter in "ABC"[:n]]

    ds_year, ds_user = ids(2)
    b_pos, b_user, b_neg = ids(3)
    tie_lo, tie_hi = ids(2)
    batch_name = "2026-01-01 twin acquisition"
    async with async_session_factory() as session:
        workspace_id = _workspace(session, "Acquisitions links-twin-orbi", system=True)
        await session.flush()
        # Only user datasets have unique names in a workspace
        # (uq_dataset_workspace_name_ci leaves ACQUISITION ones out).
        for dataset_id, kind in ((ds_year, "ACQUISITION"), (ds_user, "ANALYSIS")):
            session.add(
                Dataset(
                    dataset_id=dataset_id,
                    workspace_id=workspace_id,
                    dataset_name="2026",
                    dataset_type=kind,
                )
            )
        await session.flush()
        # Acquisition batches are unique by name and polarity together.
        for batch_id, dataset_id, kind, polarity in (
            (b_pos, ds_year, "ACQUISITION", "+"),
            (b_user, ds_user, "ANALYSIS", "+"),
            (b_neg, ds_year, "ACQUISITION", "-"),
        ):
            session.add(
                SampleBatch(
                    sample_batch_id=batch_id,
                    dataset_id=dataset_id,
                    sample_batch_name=batch_name,
                    sample_batch_type=kind,
                    polarity=polarity,
                )
            )
        file_id = gen_id()
        session.add(
            SampleFile(
                sample_file_id=file_id,
                filename=f"links-twin-orbi_{file_id}.raw",
                instrument="links-twin-orbi",
                datetime=_ACQUIRED.replace(tzinfo=None),
                datetime_utc=_ACQUIRED,
                length=1800.0,
                range={"min": 50, "max": 500},
                polarity="+-",
            )
        )
        await session.flush()

        items = {}
        for key, batch_id, t0, item_id, polarity, kind in (
            ("pos-late", b_pos, 600.0, gen_id(), "+", "ACQUISITION"),
            ("neg-late", b_neg, 600.0, gen_id(), "-", "ACQUISITION"),
            ("neg-early", b_neg, 0.0, gen_id(), "-", "ACQUISITION"),
            ("pos-early", b_pos, 0.0, gen_id(), "+", "ACQUISITION"),
            ("user-tie-hi", b_user, 0.0, tie_hi, "+", "ANALYSIS"),
            ("user-tie-lo", b_user, 0.0, tie_lo, "+", "ANALYSIS"),
        ):
            items[key] = item_id
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=batch_id,
                    sample_file_id=file_id,
                    sample_item_name=f"Twin item {key}",
                    sample_item_type=kind,
                    sample_item_attributes={},
                    polarity=polarity,
                    t0=t0,
                    t1=t0 + 60.0,
                )
            )
        await session.commit()

    yield SimpleNamespace(
        file_id=file_id, items=items, b_pos=b_pos, b_neg=b_neg, b_user=b_user
    )

    async with async_session_factory() as session:
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id == file_id)
        )
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace_id)
        )
        await session.commit()


@pytest.mark.asyncio
async def test_same_named_datasets_and_batches_keep_their_items_together(
    twins, owner_client
):
    """Each batch's items come out together, batch after batch, though the
    names do not tell the batches or their datasets apart; items that tie on
    everything else come out by id."""
    items = await _items(owner_client, twins.file_id)

    assert [i["sample_item_id"] for i in items] == [
        twins.items[key]
        for key in (
            "pos-early",
            "pos-late",
            "neg-early",
            "neg-late",
            "user-tie-lo",
            "user-tie-hi",
        )
    ]
    assert [i["sample_batch_id"] for i in items] == (
        [twins.b_pos] * 2 + [twins.b_neg] * 2 + [twins.b_user] * 2
    )


# ============= The count and the list agree =============


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["acq_member", "analyst", "global_admin", "owner"])
@pytest.mark.parametrize("route", LIST_ROUTES)
async def test_each_rows_count_is_the_length_of_its_items(
    layout, client_for, test_users, who, route
):
    """Every row of a page, for every kind of caller, with or without items."""
    user = test_users["owner"] if who == "owner" else getattr(layout, who)
    async with client_for(user) as client:
        resp = await client.get(route, params={"instrument": INSTRUMENT})
        assert resp.status_code == 200, resp.text
        rows = resp.json()["data"]
        lengths = {
            row["sample_file_id"]: len(await _items(client, row["sample_file_id"]))
            for row in rows
        }

    assert rows, "the caller sees no file of the layout"
    assert {row["sample_file_id"]: row["sample_item_count"] for row in rows} == (
        lengths
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("route", LIST_ROUTES)
async def test_a_page_with_no_items_reports_zeros(layout, client_for, route):
    """A file nothing was made from counts 0, not nothing."""
    async with client_for(layout.acq_member) as client:
        row = await _row(client, route, layout.empty_name)
        items = await _items(client, layout.empty_id)

    assert row["sample_item_count"] == 0
    assert items == []


@pytest.mark.asyncio
async def test_an_internal_caller_reads_the_records_alone(layout):
    """With no caller named there is nobody to count for, so no count."""
    answer = await get_sample_files(filename=layout.filename)

    (row,) = answer["data"]
    assert "sample_item_count" not in row


@pytest.mark.asyncio
async def test_the_count_binds_more_files_than_the_driver_takes_parameters(
    layout, async_session_factory, test_users
):
    """A list asked for with no page can hold any number of files; asyncpg
    takes at most 32767 parameters to a statement."""
    ids = [layout.file_id, *(gen_id() for _ in range(40_000))]

    async with async_session_factory() as session:
        counts = await _count_items_by_file(
            session, ids, test_users["owner"].id, caller_is_superuser=True
        )

    assert counts == {layout.file_id: 7}


# ============= Refusals =============


@pytest.mark.asyncio
async def test_the_items_of_a_file_the_caller_cannot_see_are_refused(
    layout, outsider_client
):
    """The route checks the file as its siblings do, before listing anything."""
    resp = await outsider_client.get(f"/api/sample/files/{layout.file_id}/items")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_the_items_of_a_missing_file_are_not_found(layout, owner_client):
    """A superuser passes the check on any id; one with no file is a 404."""
    resp = await owner_client.get(f"/api/sample/files/{gen_id()}/items")
    assert resp.status_code == 404
