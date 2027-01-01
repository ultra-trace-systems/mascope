"""
Tests: what is computed from an instrument's files is read like the files.

What a person typed, such as an ionization mode, is shared reference data. A
value computed from an instrument's files takes a role in that instrument's
workspace, whatever the account's global role:

- ``GET /api/calibration/mz_calibration?instrument=``: guest
- ``POST /api/instrument_configs/fit``: admin, as reprocessing the file takes
- the announcement of a new instrument: sent to the accounts that may read the
  instrument, not to everyone signed in, and again to an account added to them

The calibration trend and the lender have tests of their own
(``test_calibration_trend.py``, ``test_instrument_lender_access.py``).

Fixtures used:
- ``acquisitions_workspace``, the ``test-orbion`` instrument workspace, with
  ``acq_guest_user``, ``acq_editor_user`` and ``acq_admin_user`` in the role
  each is named for; the standard test users are not members
"""

from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from mascope_backend.api.controllers.dataset.acquisition import service
from mascope_backend.api.new.instrument_configs import routes as config_routes
from mascope_backend.api.new.workspaces import service as workspaces_service
from mascope_backend.db import (
    Dataset,
    Sample,
    SampleFile,
    User,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


_MZ_CALIBRATION = "/api/calibration/mz_calibration"
_FIT = "/api/instrument_configs/fit"


@pytest.fixture
def clients(
    guest_client,
    editor_client,
    admin_client,
    acq_guest_client,
    acq_editor_client,
    acq_admin_client,
):
    """The clients by what their account is."""
    return {
        "guest": guest_client,
        "editor": editor_client,
        "admin": admin_client,
        "acq_guest": acq_guest_client,
        "acq_editor": acq_editor_client,
        "acq_admin": acq_admin_client,
    }


@pytest_asyncio.fixture(scope="session")
async def sample_view(async_engine):
    """The ``sample_view`` VIEW a calibration is read through.

    ``Base.metadata.create_all`` does not create it; see
    ``integration/api/match/conftest.py``, which does the same.
    """
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


# ---------------------------------------------------------------------------
# An instrument's latest m/z calibration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("client", ["guest", "editor"])
async def test_an_instruments_calibration_is_refused_outside_it(
    clients, acquisitions_workspace, sample_view, client
):
    resp = await clients[client].get(
        _MZ_CALIBRATION, params={"instrument": "test-orbion"}
    )

    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize("client", ["acq_guest", "admin"])
async def test_an_instruments_calibration_is_read_inside_it(
    clients, acquisitions_workspace, sample_view, client
):
    resp = await clients[client].get(
        _MZ_CALIBRATION, params={"instrument": "test-orbion"}
    )

    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_a_samples_calibration_is_read_as_before(
    guest_client, acquisitions_workspace, sample_view, alpha_item
):
    """The web app asks by sample; no instrument is named, so none is asked for."""
    resp = await guest_client.get(
        _MZ_CALIBRATION, params={"sample_item_id": alpha_item}
    )

    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# Fitting instrument functions on a file
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def filename(async_session_factory, sample_file):
    async with async_session_factory() as session:
        return await session.scalar(
            select(SampleFile.filename).where(SampleFile.sample_file_id == sample_file)
        )


@pytest.fixture
def fit(monkeypatch):
    """The background fit, which would read the file's spectrum."""
    fit = AsyncMock()
    monkeypatch.setattr(config_routes, "fit_instrument_config", fit)
    return fit


@pytest.mark.asyncio
@pytest.mark.parametrize("client", ["editor", "acq_guest", "acq_editor"])
async def test_a_fit_is_refused_below_the_instruments_admin(
    clients, acquisitions_workspace, filename, fit, client
):
    """A global editor's role is no role in the instrument's workspace, and an
    editor there may upload a file but not reprocess one."""
    resp = await clients[client].post(_FIT, json={"filename": filename})

    assert resp.status_code == 403, resp.text
    fit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("client", ["acq_admin", "admin"])
async def test_a_fit_is_started_by_the_instruments_admin(
    clients, acquisitions_workspace, filename, fit, client
):
    resp = await clients[client].post(_FIT, json={"filename": filename})

    assert resp.status_code == 202, resp.text
    fit.assert_called_once()


# ---------------------------------------------------------------------------
# A new instrument's announcement
# ---------------------------------------------------------------------------


def _instrument_reload_rooms(emit: AsyncMock) -> str | list[str]:
    """Where the one instrument reload went, which must not name the instrument.

    A socket whose session was ended still sits in its account's own room, so
    what is sent there says only that there is something to ask for.
    """
    (call,) = [
        call
        for call in emit.await_args_list
        if call.kwargs["record_type"] == "instrument"
    ]
    assert set(call.kwargs) == {"record_type", "room"} and not call.args
    return call.kwargs["room"]


@pytest_asyncio.fixture
async def announced(async_session_factory, monkeypatch):
    """Make a new instrument's acquisition dataset, and say who hears of it.

    :return: A coroutine function: the uploader's id -> the rooms told to load
        their instruments again.
    """
    instrument = f"new-orbi-{gen_id(6)}".lower()
    created, reloaded = AsyncMock(), AsyncMock()
    monkeypatch.setattr(service, "emit_record_created", created)
    monkeypatch.setattr(service, "emit_record_reload", reloaded)

    async def make(user_id: int, year: int = 2031) -> list[str]:
        created.reset_mock()
        reloaded.reset_mock()
        await service.get_acquisition_dataset(
            instrument=instrument, year=year, user_id=user_id
        )
        assert "instrument" not in [
            call.kwargs["record_type"] for call in created.await_args_list
        ]
        return _instrument_reload_rooms(reloaded)

    make.workspace_name = f"Acquisitions {instrument}"
    yield make

    async with async_session_factory() as session:
        await session.execute(delete(Dataset).where(Dataset.instrument == instrument))
        await session.execute(
            delete(Workspace).where(Workspace.workspace_name == make.workspace_name)
        )
        await session.commit()


@pytest_asyncio.fixture
async def account(async_session_factory, roles):
    """Make accounts for one test."""
    ids = []

    async def make(role: str, **fields) -> int:
        name = f"derived_{gen_id(8)}"
        async with async_session_factory() as session:
            user = User(
                **{
                    "email": f"{name}@test.com",
                    "username": name,
                    "hashed_password": "123456",
                    "is_active": True,
                    "is_verified": False,
                    "role_id": roles[role].role_id,
                    **fields,
                }
            )
            session.add(user)
            await session.commit()
            ids.append(user.id)
            return user.id

    yield make

    async with async_session_factory() as session:
        await session.execute(
            delete(WorkspaceMember).where(WorkspaceMember.user_id.in_(ids))
        )
        await session.execute(delete(User).where(User.id.in_(ids)))
        await session.commit()


@pytest.mark.asyncio
async def test_a_new_instrument_is_announced_to_those_who_may_read_it(
    announced, account, test_users
):
    uploader = await account("editor")
    superuser = await account("guest", is_superuser=True)

    rooms = await announced(uploader)

    for user_id in (
        uploader,
        superuser,
        test_users["admin"].id,
        test_users["owner"].id,
    ):
        assert rooms.count(f"user-{user_id}") == 1
    assert f"user-{test_users['guest'].id}" not in rooms
    assert f"user-{test_users['editor'].id}" not in rooms


@pytest.mark.asyncio
async def test_an_invited_guest_hears_of_the_instruments_next_year(
    async_session_factory, announced, account
):
    uploader, invited = await account("editor"), await account("guest")
    assert f"user-{invited}" not in await announced(uploader)
    async with async_session_factory() as session:
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(16),
                workspace_id=await session.scalar(
                    select(Workspace.workspace_id).where(
                        Workspace.workspace_name == announced.workspace_name
                    )
                ),
                user_id=invited,
                workspace_role="guest",
            )
        )
        await session.commit()

    assert f"user-{invited}" in await announced(uploader, year=2032)


@pytest.mark.asyncio
async def test_an_open_tab_hears_when_its_user_is_added_to_an_instrument(
    acquisitions_workspace, account, monkeypatch
):
    """The announcement came before they were a member, so their tab has no
    such instrument, or has it out of reach, and follows no room of it."""
    invited = await account("guest")
    emit = AsyncMock()
    monkeypatch.setattr(workspaces_service, "emit_record_reload", emit)

    await workspaces_service.add_workspace_member(
        workspace_id=acquisitions_workspace,
        user_id=invited,
        workspace_role="guest",
        caller_role="admin",
    )

    assert _instrument_reload_rooms(emit) == f"user-{invited}"


@pytest.mark.asyncio
async def test_a_member_added_to_another_workspace_reloads_no_instruments(
    ws_alpha, account, monkeypatch
):
    invited = await account("guest")
    emit = AsyncMock()
    monkeypatch.setattr(workspaces_service, "emit_record_reload", emit)

    await workspaces_service.add_workspace_member(
        workspace_id=ws_alpha["workspace_id"],
        user_id=invited,
        workspace_role="guest",
        caller_role="admin",
    )

    assert [call.kwargs["record_type"] for call in emit.await_args_list] == [
        "workspace"
    ]


@pytest.mark.asyncio
async def test_an_admin_made_later_hears_without_a_membership(announced, account):
    """Admins are members of a workspace made in their time, and read the
    instrument without being one."""
    uploader = await account("editor")
    await announced(uploader)
    later = await account("admin")

    assert f"user-{later}" in await announced(uploader, year=2032)


@pytest.mark.asyncio
async def test_an_account_that_may_read_nothing_hears_of_no_instrument(
    announced, account
):
    """Such an account keeps its own room, so it is left out by name."""
    uploader = await account("editor")
    held = await account("admin", must_change_password=True)
    disabled = await account("admin", is_active=False)

    rooms = await announced(uploader)

    assert f"user-{held}" not in rooms
    assert f"user-{disabled}" not in rooms


# ---------------------------------------------------------------------------
# What a person typed stays shared
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ionization_modes_stay_readable_outside_the_instrument(
    guest_client, acquisitions_workspace
):
    resp = await guest_client.get("/api/ionization/modes")

    assert resp.status_code == 200, resp.text
