"""Integration tests: acquisition metadata, ``/api/metadata/acquisition``.

Acquisition metadata is keyed to the raw file (decision 8 of
``docs/dev/sample_filters_and_metadata.md``) and every sample of the file, in
every batch, reads it through (decision 9). Editors of the file's instrument
workspace write it (decision 3); a reader of a batch holding a sample of the
file reads it.

The module seeds:

- ``A``, an instrument workspace, whose acquisition batch holds file ``f1``
  twice (one sample per polarity) and file ``f3`` once;
- ``B``, another instrument's workspace, with file ``fb``;
- ``own``, a workspace of a person's own, whose two analysis batches hold
  copies: ``b1`` a copy of ``f1`` and a sample of ``f2`` (an ``A`` file that
  is in no acquisition batch), ``b2`` another copy of ``f1``.

Users of the module's own: an editor and a guest of ``A``, the owner of
``own`` who is in no instrument workspace (the batch editor), and an
outsider in none. Registry fields of each type are inserted beside them.
"""

from datetime import datetime, timedelta, timezone

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, insert, select, text

from mascope_backend.api.controllers.sample.files.process.service import (
    _clear_sample_items_for_reprocessing,
)
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.metadata import acquisition_service
from mascope_backend.api.new.metadata.acquisition_schema import MAX_BULK_ITEMS
from mascope_backend.app.fast import fast
from mascope_backend.db import (
    AcquisitionMetadata,
    Dataset,
    MetadataField,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    User,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


PATH = "/api/metadata/acquisition"

_SUFFIX = gen_id(6).lower()
INSTRUMENT_A = f"Meta-A-{_SUFFIX}"
INSTRUMENT_B = f"Meta-B-{_SUFFIX}"
_NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)

#: The registry fields: name -> (type, allowed values, retired).
_FIELDS = {
    "site": ("text", None, False),
    "depth": ("number", None, False),
    "sampled": ("datetime", None, False),
    "kind": ("enum", ["sample", "blank"], False),
    "env": ("tags", ["forest", "coast"], False),
    # A tags field whose values are open.
    "labels": ("tags", None, False),
    "gone": ("text", None, True),
}

#: Each field's key, unique to the module: the database is shared.
KEY = {name: f"{name}_{_SUFFIX}" for name in _FIELDS}


@pytest_asyncio.fixture(scope="module", autouse=True)
async def metadata_sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


def _user(name: str, role) -> User:
    return User(
        email=f"meta-{name}-{_SUFFIX}@test.com",
        username=f"meta_{name}_{_SUFFIX}",
        hashed_password="123456",
        is_active=True,
        is_verified=False,
        role_id=role.role_id,
    )


@pytest_asyncio.fixture(scope="module")
async def seeded(async_session_factory, roles):
    """The workspaces, files, samples, users and registry fields."""
    workspaces = {name: gen_id() for name in ("A", "B", "own")}
    files = {name: gen_id() for name in ("f1", "f2", "f3", "fb")}
    batches = {name: gen_id() for name in ("acq", "b1", "b2", "acq_b")}
    datasets = {name: gen_id() for name in workspaces}
    users = {
        "inst_editor": _user("inst-editor", roles["guest"]),
        "inst_editor_2": _user("inst-editor-2", roles["guest"]),
        "inst_guest": _user("inst-guest", roles["guest"]),
        # A global editor: the global role gives no instrument right.
        "batch_editor": _user("batch-editor", roles["editor"]),
        "outsider": _user("outsider", roles["guest"]),
    }
    fields = {name: gen_id(16) for name in _FIELDS}
    samples = {}
    async with async_session_factory() as session:
        session.add_all(users.values())
        session.add_all(
            [
                Workspace(
                    workspace_id=workspaces["A"],
                    workspace_name=f"Acquisitions {INSTRUMENT_A}",
                    is_system=True,
                ),
                Workspace(
                    workspace_id=workspaces["B"],
                    workspace_name=f"Acquisitions {INSTRUMENT_B}",
                    is_system=True,
                ),
                Workspace(
                    workspace_id=workspaces["own"],
                    workspace_name=f"Meta own {_SUFFIX}",
                ),
            ]
        )
        for name, (kind, allowed, retired) in _FIELDS.items():
            session.add(
                MetadataField(
                    metadata_field_id=fields[name],
                    key=KEY[name],
                    label=name.title(),
                    type=kind,
                    allowed_values=allowed,
                    created_utc=_NOW,
                    modified_utc=_NOW,
                    retired_utc=_NOW if retired else None,
                )
            )
        await session.flush()
        for workspace, user, role in (
            ("A", "inst_editor", "editor"),
            ("A", "inst_editor_2", "editor"),
            ("A", "inst_guest", "guest"),
            ("own", "batch_editor", "owner"),
        ):
            session.add(
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=workspaces[workspace],
                    user_id=users[user].id,
                    workspace_role=role,
                )
            )
        for name, dataset_id in datasets.items():
            session.add(
                Dataset(
                    dataset_id=dataset_id,
                    workspace_id=workspaces[name],
                    dataset_name=f"Meta {name} {_SUFFIX}",
                    dataset_type="ANALYSIS" if name == "own" else "ACQUISITION",
                )
            )
        await session.flush()
        for name, dataset, batch_type in (
            ("acq", "A", "ACQUISITION"),
            ("acq_b", "B", "ACQUISITION"),
            ("b1", "own", "ANALYSIS"),
            ("b2", "own", "ANALYSIS"),
        ):
            session.add(
                SampleBatch(
                    sample_batch_id=batches[name],
                    dataset_id=datasets[dataset],
                    sample_batch_name=f"Meta {name}",
                    sample_batch_type=batch_type,
                )
            )
        for name, file_id in files.items():
            start = _NOW - timedelta(days=1)
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"meta-{name}_{file_id}.raw",
                    instrument=INSTRUMENT_B if name == "fb" else INSTRUMENT_A,
                    instrument_type="orbi",
                    datetime=start.replace(tzinfo=None),
                    datetime_utc=start,
                    length=60.0,
                    range=[50.0, 750.0],
                    polarity="+",
                )
            )
        await session.flush()
        for name, file_name, batch, item_type, polarity in (
            ("acq_f1_pos", "f1", "acq", "ACQUISITION", "+"),
            ("acq_f1_neg", "f1", "acq", "ACQUISITION", "-"),
            ("acq_f3", "f3", "acq", "ACQUISITION", "+"),
            ("acq_fb", "fb", "acq_b", "ACQUISITION", "+"),
            ("b1_f1", "f1", "b1", "UNKNOWN", "+"),
            ("b1_f2", "f2", "b1", "SAMPLE", "+"),
            ("b2_f1", "f1", "b2", "UNKNOWN", "-"),
        ):
            samples[name] = gen_id()
            session.add(
                _item(
                    samples[name], batches[batch], files[file_name], item_type, polarity
                )
            )
        await session.commit()
        for user in users.values():
            await session.refresh(user)
    yield {
        "workspaces": workspaces,
        "files": files,
        "batches": batches,
        "users": users,
        "fields": fields,
        "samples": samples,
    }
    async with async_session_factory() as session:
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id.in_(workspaces.values()))
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(files.values()))
        )
        await session.execute(
            delete(MetadataField).where(
                MetadataField.metadata_field_id.in_(fields.values())
            )
        )
        await session.execute(
            delete(User).where(User.id.in_([user.id for user in users.values()]))
        )
        await session.commit()


def _item(sample_item_id, batch_id, file_id, item_type, polarity) -> SampleItem:
    return SampleItem(
        sample_item_id=sample_item_id,
        sample_batch_id=batch_id,
        sample_file_id=file_id,
        sample_item_name=f"Meta {sample_item_id}",
        sample_item_type=item_type,
        sample_item_attributes={},
        polarity=polarity,
        tic=1000.0,
        t0=0.0,
        t1=60.0,
    )


@pytest_asyncio.fixture(autouse=True)
async def clean_rows(seeded, async_session_factory):
    """Each test starts with no acquisition metadata on the module's files."""
    yield
    async with async_session_factory() as session:
        await session.execute(
            delete(AcquisitionMetadata).where(
                AcquisitionMetadata.sample_file_id.in_(seeded["files"].values())
            )
        )
        await session.commit()


def _client(user: User) -> AsyncClient:
    token = jwt.encode(
        {
            "sub": str(user.id),
            "aud": auth_settings.JWT_AUDIENCE,
            "exp": datetime.now(timezone.utc) + timedelta(days=1),
            "iat": datetime.now(timezone.utc),
        },
        auth_settings.JWT_SECRET_KEY,
        algorithm=auth_settings.JWT_ALGORITHM,
    )
    return AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: token},
    )


@pytest_asyncio.fixture
async def clients(seeded):
    made = {name: _client(user) for name, user in seeded["users"].items()}
    for client in made.values():
        await client.__aenter__()
    yield made
    for client in made.values():
        await client.__aexit__(None, None, None)


async def _write(client, file_id, expect=200, **change) -> dict:
    change = {
        "values": {KEY[n]: v for n, v in change.pop("values", {}).items()},
        "unset": [KEY[n] for n in change.pop("unset", [])],
        **change,
    }
    response = await client.patch(f"{PATH}/{file_id}", json=change)
    assert response.status_code == expect, response.text
    return response.json().get("data")


async def _read(client, file_id, part_key="", expect=200) -> dict:
    response = await client.get(f"{PATH}/{file_id}", params={"part_key": part_key})
    assert response.status_code == expect, response.text
    return response.json().get("data")


async def _batch_metadata(client, batch_id) -> dict[str, dict]:
    """Each sample's acquisition metadata as the batch's sample list carries it."""
    response = await client.get("/api/samples", params={"sample_batch_id": batch_id})
    assert response.status_code == 200, response.text
    return {
        s["sample_item_id"]: s["acquisition_metadata"] for s in response.json()["data"]
    }


def _named(values: dict) -> dict:
    """A stored object with the module's keys read back as the field names."""
    names = {key: name for name, key in KEY.items()}
    return {names.get(key, key): value for key, value in values.items()}


# ---------------------------------------------------------------------------
# Read-through: one value on the file, every copy in every batch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_value_on_the_file_reaches_every_copy_in_every_batch(seeded, clients):
    files, batches, samples = seeded["files"], seeded["batches"], seeded["samples"]
    await _write(clients["inst_editor"], files["f1"], values={"site": "Station 1"})

    acquisition = await _batch_metadata(clients["inst_editor"], batches["acq"])
    b1 = await _batch_metadata(clients["batch_editor"], batches["b1"])
    b2 = await _batch_metadata(clients["batch_editor"], batches["b2"])

    # Both polarities of the file, and both copies of it, read the value.
    for sample in (
        acquisition[samples["acq_f1_pos"]],
        acquisition[samples["acq_f1_neg"]],
        b1[samples["b1_f1"]],
        b2[samples["b2_f1"]],
    ):
        assert _named(sample) == {"site": "Station 1"}
    # The other files read nothing.
    assert acquisition[samples["acq_f3"]] == {}
    assert b1[samples["b1_f2"]] == {}


@pytest.mark.asyncio
async def test_a_correction_reaches_every_batch_at_once(seeded, clients):
    files, batches, samples = seeded["files"], seeded["batches"], seeded["samples"]
    await _write(clients["inst_editor"], files["f1"], values={"site": "Statoin 1"})
    await _write(clients["inst_editor"], files["f1"], values={"site": "Station 1"})

    b2 = await _batch_metadata(clients["batch_editor"], batches["b2"])
    assert _named(b2[samples["b2_f1"]]) == {"site": "Station 1"}


@pytest.mark.asyncio
async def test_re_processing_the_file_keeps_the_row(
    seeded, clients, async_session_factory
):
    files, batches, samples = seeded["files"], seeded["batches"], seeded["samples"]
    await _write(clients["inst_editor"], files["f3"], values={"depth": 12.5})

    # Re-processing deletes every sample of the file and makes them anew.
    await _clear_sample_items_for_reprocessing(
        files["f3"], independent_transaction=False
    )
    remade = gen_id()
    async with async_session_factory() as session:
        session.add(_item(remade, batches["acq"], files["f3"], "ACQUISITION", "+"))
        await session.commit()

    acquisition = await _batch_metadata(clients["inst_editor"], batches["acq"])
    assert samples["acq_f3"] not in acquisition
    assert _named(acquisition[remade]) == {"depth": 12.5}
    assert _named((await _read(clients["inst_editor"], files["f3"]))["values"]) == {
        "depth": 12.5
    }


# ---------------------------------------------------------------------------
# The effective merge: the part over the file, a null clears
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_per_part_value_overrides_the_files(seeded, clients):
    f1 = seeded["files"]["f1"]
    editor = clients["inst_editor"]
    await _write(editor, f1, values={"site": "Station 1", "depth": 3})
    await _write(editor, f1, part_key="window-2", values={"site": "Station 2"})

    part = await _read(editor, f1, "window-2")
    assert _named(part["values"]) == {"site": "Station 2"}
    # The part's own value wins; what it does not set it inherits.
    assert _named(part["effective"]) == {"site": "Station 2", "depth": 3}
    whole = await _read(editor, f1)
    assert _named(whole["effective"]) == {"site": "Station 1", "depth": 3}


@pytest.mark.asyncio
async def test_a_null_clears_an_inherited_value_and_unset_inherits_again(
    seeded, clients
):
    f1 = seeded["files"]["f1"]
    editor = clients["inst_editor"]
    await _write(editor, f1, values={"kind": "sample", "env": ["forest"]})
    await _write(editor, f1, part_key="blank", values={"env": None})

    part = await _read(editor, f1, "blank")
    # The null is stored on the part, and the merge drops the field.
    assert _named(part["values"]) == {"env": None}
    assert _named(part["effective"]) == {"kind": "sample"}

    await _write(editor, f1, part_key="blank", unset=["env"])
    part = await _read(editor, f1, "blank")
    assert part["values"] == {}
    assert _named(part["effective"]) == {"kind": "sample", "env": ["forest"]}


@pytest.mark.asyncio
async def test_a_null_on_the_file_clears_nothing_but_itself(
    seeded, clients, async_session_factory
):
    f1 = seeded["files"]["f1"]
    await _write(clients["inst_editor"], f1, values={"site": None, "depth": 1})

    whole = await _read(clients["inst_editor"], f1)
    assert _named(whole["values"]) == {"site": None, "depth": 1}
    assert _named(whole["effective"]) == {"depth": 1}


@pytest.mark.asyncio
async def test_a_write_merges_into_the_row_and_an_empty_row_goes(
    seeded, clients, async_session_factory
):
    f1 = seeded["files"]["f1"]
    editor = clients["inst_editor"]
    await _write(editor, f1, values={"site": "Station 1"})
    written = await _write(editor, f1, values={"depth": 4})
    # The second write kept the first's field.
    assert _named(written["values"]) == {"site": "Station 1", "depth": 4}
    assert written["modified_by_user_id"] == seeded["users"]["inst_editor"].id
    assert written["writable"] is True

    emptied = await _write(editor, f1, unset=["site", "depth"])
    assert emptied["values"] == {}
    async with async_session_factory() as session:
        rows = await session.scalar(
            select(AcquisitionMetadata.acquisition_metadata_id).where(
                AcquisitionMetadata.sample_file_id == f1
            )
        )
    assert rows is None


# ---------------------------------------------------------------------------
# Who writes and who reads
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_batch_editor_without_instrument_rights_reads_but_cannot_write(
    seeded, clients
):
    files, batches = seeded["files"], seeded["batches"]
    await _write(clients["inst_editor"], files["f1"], values={"site": "Station 1"})
    batch_editor = clients["batch_editor"]

    await _write(batch_editor, files["f1"], expect=403, values={"site": "Elsewhere"})
    bulk = await batch_editor.patch(
        PATH,
        json={"items": [{"sample_file_id": files["f1"], "values": {KEY["site"]: "X"}}]},
    )
    assert bulk.status_code == 403, bulk.text

    read = await _read(batch_editor, files["f1"])
    assert _named(read["effective"]) == {"site": "Station 1"}
    assert read["writable"] is False
    listed = await batch_editor.post(
        f"{PATH}/read", json={"sample_batch_id": batches["b1"]}
    )
    assert listed.status_code == 200, listed.text
    records = {r["sample_file_id"]: r for r in listed.json()["data"]}
    assert set(records) == {files["f1"], files["f2"]}
    assert not any(r["writable"] for r in records.values())
    assert _named(records[files["f1"]]["effective"]) == {"site": "Station 1"}


@pytest.mark.asyncio
async def test_an_instrument_guest_reads_and_cannot_write(seeded, clients):
    f2 = seeded["files"]["f2"]
    guest = clients["inst_guest"]
    await _write(guest, f2, expect=403, values={"site": "Station 1"})
    # f2 is in no batch of A: the instrument workspace alone lets it read.
    read = await _read(guest, f2)
    assert read["writable"] is False


@pytest.mark.asyncio
async def test_an_instrument_editor_sees_what_it_may_write(seeded, clients):
    files, batches = seeded["files"], seeded["batches"]
    listed = await clients["inst_editor"].post(
        f"{PATH}/read", json={"sample_batch_id": batches["acq"]}
    )
    assert listed.status_code == 200, listed.text
    records = {r["sample_file_id"]: r for r in listed.json()["data"]}
    assert set(records) == {files["f1"], files["f3"]}
    assert all(r["writable"] for r in records.values())


@pytest.mark.asyncio
async def test_an_outsider_neither_reads_nor_writes(seeded, clients):
    files, batches = seeded["files"], seeded["batches"]
    outsider = clients["outsider"]
    await _read(outsider, files["f1"], expect=403)
    await _write(outsider, files["f1"], expect=403, values={"site": "X"})
    listed = await outsider.post(
        f"{PATH}/read", json={"sample_batch_id": batches["b1"]}
    )
    assert listed.status_code == 403, listed.text
    bulk_read = await outsider.post(
        f"{PATH}/read", json={"items": [{"sample_file_id": files["f1"]}]}
    )
    assert bulk_read.status_code == 403, bulk_read.text


@pytest.mark.asyncio
async def test_a_bulk_write_is_all_or_nothing(seeded, clients):
    files = seeded["files"]
    editor = clients["inst_editor"]
    # fb is instrument B's, where the editor has no right: nothing is written.
    response = await editor.patch(
        PATH,
        json={
            "items": [
                {"sample_file_id": files["f1"], "values": {KEY["site"]: "X"}},
                {"sample_file_id": files["fb"], "values": {KEY["site"]: "X"}},
            ]
        },
    )
    assert response.status_code == 403, response.text
    assert (await _read(editor, files["f1"]))["values"] == {}

    # A value the registry refuses on one item writes nothing either.
    response = await editor.patch(
        PATH,
        json={
            "items": [
                {"sample_file_id": files["f1"], "values": {KEY["site"]: "X"}},
                {"sample_file_id": files["f3"], "values": {KEY["depth"]: "deep"}},
            ]
        },
    )
    assert response.status_code == 422, response.text
    assert (await _read(editor, files["f1"]))["values"] == {}


@pytest.mark.asyncio
async def test_a_bulk_write_and_read_keep_the_order_given(seeded, clients):
    files = seeded["files"]
    editor = clients["inst_editor"]
    response = await editor.patch(
        PATH,
        json={
            "items": [
                {"sample_file_id": files["f3"], "values": {KEY["site"]: "Three"}},
                {"sample_file_id": files["f1"], "values": {KEY["site"]: "One"}},
                {
                    "sample_file_id": files["f1"],
                    "part_key": "w",
                    "values": {KEY["depth"]: 2},
                },
                {"sample_file_id": files["f2"], "values": {KEY["site"]: "One"}},
            ]
        },
    )
    assert response.status_code == 200, response.text
    written = response.json()["data"]
    assert [(r["sample_file_id"], r["part_key"]) for r in written] == [
        (files["f3"], ""),
        (files["f1"], ""),
        (files["f1"], "w"),
        (files["f2"], ""),
    ]
    assert [_named(r["effective"]) for r in written] == [
        {"site": "Three"},
        {"site": "One"},
        {"site": "One", "depth": 2},
        {"site": "One"},
    ]

    read = await editor.post(
        f"{PATH}/read",
        json={
            "items": [
                {"sample_file_id": files["f2"]},
                {"sample_file_id": files["f1"], "part_key": "w"},
            ]
        },
    )
    assert read.status_code == 200, read.text
    assert [_named(r["effective"]) for r in read.json()["data"]] == [
        {"site": "One"},
        {"site": "One", "depth": 2},
    ]


#: More ids than one statement binds parameters (32767).
_PAST_THE_BIND_LIMIT = 40_000


@pytest.mark.asyncio
async def test_a_bulk_write_at_the_item_limit_is_written(
    seeded, clients, async_session_factory
):
    """One value on as many files as a bulk write takes: past the bind limit
    as one statement (7 parameters a row), so it is written in chunks."""
    # Ids fit the column (16 characters).
    ids = [f"mb{_SUFFIX}{i:05d}" for i in range(MAX_BULK_ITEMS)]
    start = _NOW - timedelta(days=1)
    async with async_session_factory() as session:
        await session.execute(
            insert(SampleFile),
            [
                {
                    "sample_file_id": file_id,
                    "filename": f"{file_id}.raw",
                    "instrument": INSTRUMENT_A,
                    "instrument_type": "orbi",
                    "datetime": start.replace(tzinfo=None),
                    "datetime_utc": start,
                    "length": 60.0,
                    "range": [50.0, 750.0],
                    "polarity": "+",
                }
                for file_id in ids
            ],
        )
        await session.commit()
    try:
        items = [{"sample_file_id": i, "values": {KEY["site"]: "Bulk"}} for i in ids]
        response = await clients["inst_editor"].patch(PATH, json={"items": items})
        assert response.status_code == 200, response.text
        assert response.json()["results"] == MAX_BULK_ITEMS
        async with async_session_factory() as session:
            stored = await session.scalar(
                select(func.count())
                .select_from(AcquisitionMetadata)
                .where(AcquisitionMetadata.sample_file_id.in_(ids[:1000]))
            )
            assert stored == 1000
            effective = await acquisition_service.effective_by_file(session, ids)
        assert len(effective) == MAX_BULK_ITEMS
        assert {_named(v)["site"] for v in effective.values()} == {"Bulk"}
    finally:
        async with async_session_factory() as session:
            for first in range(0, len(ids), 1000):
                await session.execute(
                    delete(SampleFile).where(
                        SampleFile.sample_file_id.in_(ids[first : first + 1000])
                    )
                )
            await session.commit()


@pytest.mark.asyncio
async def test_reads_take_more_files_than_one_statement_binds(
    seeded, async_session_factory
):
    """A batch's files can pass the driver's 32767 parameters: each read
    binds them as arrays, not one parameter per file."""
    f1 = seeded["files"]["f1"]
    missing = [f"meta-none-{i}" for i in range(_PAST_THE_BIND_LIMIT)]
    user = seeded["users"]["batch_editor"]
    async with async_session_factory() as session:
        assert await acquisition_service.effective_by_file(session, missing) == {}
        assert await acquisition_service.effective_by_file(session, [*missing, f1]) == {
            f1: {}
        }
        assert await acquisition_service._instruments(session, [*missing, f1]) == {
            f1: INSTRUMENT_A
        }
        # The batch editor reads f1 through its copies, not its instrument.
        assert await acquisition_service._readable_files(
            session, user, [*missing, f1]
        ) == {f1}
        assert set(await acquisition_service._batches_of(session, [*missing, f1])) == {
            seeded["batches"][name] for name in ("acq", "b1", "b2")
        }
        records = await acquisition_service._read(
            session, [(file_id, "") for file_id in missing] + [(f1, "w")], {f1}
        )
    assert len(records) == _PAST_THE_BIND_LIMIT + 1
    assert records[0]["sample_file_id"] == missing[0]
    assert records[-1] == {
        "sample_file_id": f1,
        "part_key": "w",
        "values": {},
        "effective": {},
        "modified_utc": None,
        "modified_by_user_id": None,
        "writable": True,
    }


@pytest.mark.asyncio
async def test_a_write_reloads_every_batch_holding_the_file(
    seeded, clients, monkeypatch
):
    rooms = []

    async def record(record_type, record_id=None, room=None):
        rooms.append((record_type, room))

    monkeypatch.setattr(acquisition_service, "emit_record_reload", record)
    await _write(clients["inst_editor"], seeded["files"]["f1"], values={"site": "X"})

    batches = seeded["batches"]
    assert sorted(rooms) == sorted(
        ("sample", batches[name]) for name in ("acq", "b1", "b2")
    )


# ---------------------------------------------------------------------------
# Values against the registry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("site", 12),
        ("site", "   "),
        ("depth", "12"),
        ("depth", True),
        ("sampled", "yesterday"),
        ("sampled", 1700000000),
        # Out of range once moved to UTC.
        ("sampled", "0001-01-01T00:00:00+01:00"),
        ("sampled", "9999-12-31T23:00:00-05:00"),
        # A finite integer too large for a double.
        ("depth", 10**400),
        ("kind", "control"),
        ("env", "forest"),
        ("env", ["forest", "forest"]),
        ("env", ["desert"]),
        ("env", [" "]),
        ("labels", "forest"),
        ("labels", [1]),
        ("labels", [" "]),
        ("labels", ["a", "a"]),
    ],
)
async def test_a_value_its_field_does_not_take_is_refused(
    seeded, clients, field, value
):
    await _write(
        clients["inst_editor"], seeded["files"]["f1"], expect=422, values={field: value}
    )


@pytest.mark.asyncio
async def test_a_key_the_registry_lacks_is_refused(seeded, clients):
    response = await clients["inst_editor"].patch(
        f"{PATH}/{seeded['files']['f1']}", json={"values": {f"nothing_{_SUFFIX}": 1}}
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_values_are_stored_as_their_type(seeded, clients):
    written = await _write(
        clients["inst_editor"],
        seeded["files"]["f1"],
        values={
            "site": "  Station 1 ",
            "depth": 2,
            "sampled": "2026-06-01T12:00:00+03:00",
            "kind": "blank",
            "env": ["coast", "forest"],
            "labels": ["anything", "at all"],
        },
    )
    assert _named(written["values"]) == {
        "site": "Station 1",
        "depth": 2,
        # An instant in UTC.
        "sampled": "2026-06-01T09:00:00+00:00",
        "kind": "blank",
        "env": ["coast", "forest"],
        "labels": ["anything", "at all"],
    }
    # A time with no offset is read as UTC.
    written = await _write(
        clients["inst_editor"],
        seeded["files"]["f1"],
        values={"sampled": "2026-06-01T12:00"},
    )
    assert _named(written["values"])["sampled"] == "2026-06-01T12:00:00+00:00"


@pytest.mark.asyncio
async def test_a_retired_field_takes_only_null_or_unset(seeded, clients):
    f1 = seeded["files"]["f1"]
    editor = clients["inst_editor"]
    await _write(editor, f1, expect=422, values={"gone": "again"})
    cleared = await _write(editor, f1, values={"gone": None})
    assert _named(cleared["values"]) == {"gone": None}
    await _write(editor, f1, unset=["gone"])


@pytest.mark.asyncio
async def test_a_body_that_changes_nothing_or_a_field_twice_is_refused(seeded, clients):
    f1 = seeded["files"]["f1"]
    editor = clients["inst_editor"]
    nothing = await editor.patch(f"{PATH}/{f1}", json={"values": {}})
    assert nothing.status_code == 422, nothing.text
    twice = await editor.patch(
        f"{PATH}/{f1}", json={"values": {KEY["site"]: "X"}, "unset": [KEY["site"]]}
    )
    assert twice.status_code == 422, twice.text
    repeated = await editor.patch(
        PATH,
        json={
            "items": [
                {"sample_file_id": f1, "values": {KEY["site"]: "X"}},
                {"sample_file_id": f1, "values": {KEY["depth"]: 1}},
            ]
        },
    )
    assert repeated.status_code == 422, repeated.text


# ---------------------------------------------------------------------------
# The registry: a field written here is in use
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_field_acquisition_metadata_writes_is_in_use(
    seeded, clients, editor_client
):
    f1 = seeded["files"]["f1"]
    field_path = f"/api/metadata/fields/{seeded['fields']['depth']}"
    assert (await editor_client.get(field_path)).json()["data"]["in_use"] is False

    # A null written under the field is a use of it too.
    await _write(clients["inst_editor"], f1, part_key="p", values={"depth": None})
    assert (await editor_client.get(field_path)).json()["data"]["in_use"] is True
    refused = await editor_client.delete(field_path)
    assert refused.status_code == 409, refused.text
    changed = await editor_client.patch(field_path, json={"type": "text"})
    assert changed.status_code == 409, changed.text

    await _write(clients["inst_editor"], f1, part_key="p", unset=["depth"])
    assert (await editor_client.get(field_path)).json()["data"]["in_use"] is False


@pytest.mark.asyncio
async def test_a_row_records_who_wrote_it_last_and_when(seeded, clients):
    f1 = seeded["files"]["f1"]
    first = await _write(clients["inst_editor"], f1, values={"site": "Station 1"})
    second = await _write(clients["inst_editor_2"], f1, values={"depth": 1})
    assert first["modified_by_user_id"] == seeded["users"]["inst_editor"].id
    assert second["modified_by_user_id"] == seeded["users"]["inst_editor_2"].id
    assert second["modified_utc"] > first["modified_utc"]


@pytest.mark.asyncio
async def test_a_read_names_items_or_a_batch_and_not_both(seeded, clients):
    editor = clients["inst_editor"]
    neither = await editor.post(f"{PATH}/read", json={})
    assert neither.status_code == 422, neither.text
    both = await editor.post(
        f"{PATH}/read",
        json={
            "items": [{"sample_file_id": seeded["files"]["f1"]}],
            "sample_batch_id": seeded["batches"]["acq"],
        },
    )
    assert both.status_code == 422, both.text


@pytest.mark.asyncio
async def test_a_part_key_with_blanks_around_it_is_refused(seeded, clients):
    f1 = seeded["files"]["f1"]
    await _write(
        clients["inst_editor"], f1, expect=422, part_key=" w1", values={"site": "X"}
    )
    await _read(clients["inst_editor"], f1, "w1 ", expect=422)
