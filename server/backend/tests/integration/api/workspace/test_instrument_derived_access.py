"""
Tests: what is computed from an instrument's files is read like the files.

What a person typed, such as an ionization mode, is shared reference data. A
value computed from an instrument's files takes a role in that instrument's
workspace, whatever the account's global role:

- ``GET /api/calibration/mz_calibration?instrument=``: guest
- ``POST /api/instrument_configs/fit``: admin, as reprocessing the file takes
- the instrument configs, each fitted on a file: guest to read one, editor to
  add one, admin to delete one
- the announcement of a new instrument: sent to the accounts that may read the
  instrument, not to everyone signed in, and again to an account added to them

The calibration trend and the lender have tests of their own
(``test_calibration_trend.py``, ``test_instrument_lender_access.py``), and so
has the converter, which reads and adds the configs
(``test_converter_instrument_access.py``).

Fixtures used:
- ``acquisitions_workspace``, the ``test-orbion`` instrument workspace, with
  ``acq_guest_user``, ``acq_editor_user`` and ``acq_admin_user`` in the role
  each is named for; the standard test users are not members
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, text, update

from mascope_backend.api.controllers.dataset.acquisition import service
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.instrument_configs import routes as config_routes
from mascope_backend.api.new.instrument_configs.service import get_instrument_configs
from mascope_backend.api.new.workspaces import service as workspaces_service
from mascope_backend.app.fast import fast
from mascope_backend.db import (
    Dataset,
    Instrument,
    InstrumentFunction,
    Sample,
    SampleFile,
    User,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


_MZ_CALIBRATION = "/api/calibration/mz_calibration"
_CONFIGS = "/api/instrument_configs"
_FIT = f"{_CONFIGS}/fit"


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
# The instrument configs
# ---------------------------------------------------------------------------


def _config(instrument: str, **fields) -> dict:
    return {
        "instrument": instrument,
        "datetime_utc": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "method_file": "a method",
        "peakshape": {"x": [-1.0, 0.0, 1.0], "y": [0.1, 1.0, 0.1]},
        "resolution_function": [1.0],
        **fields,
    }


@pytest_asyncio.fixture
async def configs(async_session_factory, acquisitions_workspace, sample_file):
    """An instrument config of ``test-orbion``, one of it in another spelling,
    and one of an instrument nobody here is a member of.

    :return: Their ids as ``own``, ``cased`` and ``other``; ``own`` is that of
        ``sample_file``, whose name is ``filename``.
    """
    ids = SimpleNamespace(own=gen_id(32), cased=gen_id(32), other=gen_id(32))
    ids.other_instrument = f"other-orbi-{gen_id(6)}"
    async with async_session_factory() as session:
        for config_id, instrument in (
            (ids.own, "test-orbion"),
            (ids.cased, " Test-Orbion "),
            (ids.other, ids.other_instrument),
        ):
            session.add(
                InstrumentFunction(
                    instrument_function_id=config_id, **_config(instrument)
                )
            )
        await session.flush()
        ids.filename = await session.scalar(
            update(SampleFile)
            .where(SampleFile.sample_file_id == sample_file)
            .values(instrument_function_id=ids.own)
            .returning(SampleFile.filename)
        )
        await session.commit()

    yield ids

    async with async_session_factory() as session:
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument_function_id.in_(
                    [ids.own, ids.cased, ids.other]
                )
            )
        )
        await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("client", ["guest", "editor"])
@pytest.mark.parametrize("named", ["instrument", "filename"])
async def test_an_instruments_configs_are_refused_outside_it(
    clients, configs, client, named
):
    """A filename asks for the instrument it starts with."""
    params = {"instrument": "test-orbion", "filename": configs.filename}

    resp = await clients[client].get(_CONFIGS, params={named: params[named]})

    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize("client", ["acq_guest", "admin"])
@pytest.mark.parametrize("named", ["instrument", "filename"])
async def test_an_instruments_configs_are_listed_inside_it(
    clients, configs, client, named
):
    params = {"instrument": "test-orbion", "filename": configs.filename}

    resp = await clients[client].get(_CONFIGS, params={named: params[named]})

    assert resp.status_code == 200, resp.text
    assert configs.own in {row["instrument_function_id"] for row in resp.json()["data"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client, seen",
    [
        ("guest", set()),
        ("editor", set()),
        ("acq_guest", {"own", "cased"}),
        ("admin", {"own", "cased", "other"}),
    ],
)
async def test_the_list_holds_the_instruments_the_caller_may_read(
    clients, configs, client, seen
):
    """Asked for no instrument, and counted as it is listed."""
    resp = await clients[client].get(_CONFIGS)

    assert resp.status_code == 200, resp.text
    listed = {row["instrument_function_id"] for row in resp.json()["data"]}
    assert {
        name for name in ("own", "cased", "other") if getattr(configs, name) in listed
    } == seen
    assert resp.json()["results"] == len(resp.json()["data"])


@pytest.mark.asyncio
async def test_the_list_takes_a_workspaces_spelling_of_its_instrument(configs):
    """The name a workspace was made with may differ from its files'."""
    listed = await get_instrument_configs(allowed_instruments={"TEST-Orbion "})

    assert {configs.own, configs.cased} <= {
        row["instrument_function_id"] for row in listed["data"]
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client, status", [("guest", 403), ("editor", 403), ("acq_guest", 200)]
)
async def test_a_config_is_read_by_id_inside_the_instrument(
    clients, configs, client, status
):
    resp = await clients[client].get(f"{_CONFIGS}/by_id/{configs.own}")

    assert resp.status_code == status, resp.text
    other = await clients[client].get(f"{_CONFIGS}/by_id/{configs.other}")
    assert other.status_code == 403, other.text


@pytest.mark.asyncio
async def test_a_config_is_read_by_filename_as_the_file_is(
    clients, outsider_client, configs, alpha_item
):
    """By a guest of the instrument, or of a workspace with a sample of the
    file; an outsider is in neither."""
    url = f"{_CONFIGS}/by_filename/{configs.filename}"

    for client in ("acq_guest", "guest", "admin"):
        resp = await clients[client].get(url)
        assert resp.status_code == 200, (client, resp.text)
        assert resp.json()["data"]["instrument_function_id"] == configs.own
    resp = await outsider_client.get(url)
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_a_borrowed_config_names_its_lender_inside_the_instrument_only(
    async_session_factory, clients, configs, alpha_item
):
    """The lender is another file, which a sample of this one does not open."""
    lender = {
        "sample_file_id": gen_id(32),
        "filename": "test-orbion_lender",
        "instrument_function_id": gen_id(32),
        "gap_s": 60.0,
        "reason": "own_fit_failed",
        "width_ratio": None,
    }
    async with async_session_factory() as session:
        await session.execute(
            update(InstrumentFunction)
            .where(InstrumentFunction.instrument_function_id == configs.own)
            .values(borrowed_from=lender)
        )
        await session.commit()

    for client, told in (("acq_guest", lender), ("admin", lender), ("guest", None)):
        resp = await clients[client].get(f"{_CONFIGS}/by_filename/{configs.filename}")
        assert resp.status_code == 200, (client, resp.text)
        config = resp.json()["data"]
        assert config["borrowed_from"] == told, client
        assert config["peakshape"] and config["resolution_function"], client


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["by_id", "by_filename"])
async def test_what_does_not_exist_is_refused_as_a_foreign_one_is(
    clients, acquisitions_workspace, by
):
    """Only who may read every instrument is told that it does not exist."""
    url = f"{_CONFIGS}/{by}/{gen_id(32)}"

    assert (await clients["acq_guest"].get(url)).status_code == 403
    assert (await clients["admin"].get(url)).status_code == 404


@pytest_asyncio.fixture
async def added(async_session_factory):
    """The instruments a test adds configs of, cleared after it."""
    names = [f"added-orbi-{gen_id(6)}"]
    yield names
    async with async_session_factory() as session:
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument.in_(names),
                InstrumentFunction.method_file == "added here",
            )
        )
        await session.execute(
            delete(Instrument).where(
                Instrument.name.in_(names), Instrument.name != "test-orbion"
            )
        )
        await session.commit()


def _body(instrument: str) -> dict:
    return _config(
        instrument, method_file="added here", datetime_utc="2026-01-01T00:00:00Z"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client, status", [("editor", 403), ("acq_editor", 201), ("admin", 201)]
)
async def test_a_config_is_added_by_the_instruments_editor(
    clients, acquisitions_workspace, added, client, status
):
    added.append("test-orbion")

    resp = await clients[client].post(_CONFIGS, json=_body("test-orbion"))

    assert resp.status_code == status, resp.text


@pytest.mark.asyncio
async def test_a_global_editor_who_is_the_instruments_guest_adds_none(
    async_session_factory,
    acquisitions_workspace,
    account,
    create_jwt_auth_token,
    added,
):
    added.append("test-orbion")
    user_id = await account("editor")
    async with async_session_factory() as session:
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(16),
                workspace_id=acquisitions_workspace,
                user_id=user_id,
                workspace_role="guest",
            )
        )
        await session.commit()
        token = create_jwt_auth_token(await session.get(User, user_id))

    async with AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: token},
    ) as client:
        resp = await client.post(_CONFIGS, json=_body("test-orbion"))

    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_a_new_instruments_first_config_is_let_through(editor_client, added):
    resp = await editor_client.post(_CONFIGS, json=_body(added[0]))

    assert resp.status_code == 201, resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize("instrument", ["no_such name", None])
async def test_a_config_names_an_instrument_an_upload_could(
    async_session_factory, admin_client, editor_client, added, instrument
):
    if instrument is not None:
        added.append(instrument)
    for client in (editor_client, admin_client):
        resp = await client.post(_CONFIGS, json=_body(instrument))
        assert 400 <= resp.status_code < 500, resp.text
    async with async_session_factory() as session:
        assert (
            await session.scalar(
                select(Instrument.name).where(Instrument.name == instrument)
            )
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client, status",
    [("editor", 403), ("acq_editor", 403), ("acq_admin", 200), ("admin", 200)],
)
async def test_a_config_is_deleted_by_the_instruments_admin(
    async_session_factory, clients, configs, client, status
):
    resp = await clients[client].delete(f"{_CONFIGS}/{configs.own}")

    assert resp.status_code == status, resp.text
    async with async_session_factory() as session:
        left = await session.get(InstrumentFunction, configs.own)
    assert (left is None) == (status == 200)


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


@pytest.mark.asyncio
async def test_the_list_of_instruments_stays_open(
    guest_client, acquisitions_workspace, sample_file
):
    """Each instrument's name and class, which the ionization mode screen and
    the upload checks need; the ones the caller may not read are marked."""
    resp = await guest_client.get("/api/instruments")

    assert resp.status_code == 200, resp.text
    (row,) = [r for r in resp.json()["data"] if r["instrument"] == "test-orbion"]
    assert row["disabled"] is True
