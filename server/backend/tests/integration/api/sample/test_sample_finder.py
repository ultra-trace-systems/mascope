"""
Integration tests: the finder, ``POST /api/samples/search`` and
``POST /api/samples/facets``, against a real database.

The finder reads the acquisition record of the instrument workspaces a user
belongs to (``docs/dev/sample_filters_and_metadata.md``, section 4.2). The
module seeds two instrument workspaces and a workspace of a person's own:

- ``A``, an instrument workspace whose acquisition samples ``a1`` to ``a5``
  differ in every clause the filter has. ``a5`` reads a scan stream whose
  range is wider than its file's;
- ``B``, another instrument's, with ``b1``;
- samples each kept out of the record by one rule alone: ``moved`` (an
  acquisition sample in an analysis batch of ``A``), ``hand`` (a hand-cut
  sample in ``A``'s acquisition batch), ``own_acq`` (an acquisition batch in
  a workspace that is no instrument's) and ``copy`` (an analysis copy, as
  copying makes one, in that workspace).

Two users of the module's own, so that what they find is exactly what is
seeded: a global guest who is a guest of ``A`` and owns the other workspace,
and a global editor who is an editor of ``B``. The suite's admin and owner
(a superuser) clear every instrument workspace without membership.

The ``ms2`` clause has a record of its own (``ms2_record``): ``C``, a third
instrument's workspace, whose one Orbitrap file is cut into windows ``m1``
to ``m5`` with MS2 groups in only some, beside a TOF sample ``t1``, and a
guest of ``C`` alone. One group is also listed on ``a1``'s file.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import mascope_backend.db as db_module
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.samples.search import service
from mascope_backend.api.new.samples.search.filter_schema import NOT_YET, SampleFilter
from mascope_backend.api.new.samples.search.schema import MAX_PAGE, MAX_PAGE_SIZE
from mascope_backend.app.fast import fast
from mascope_backend.db import (
    AccessToken,
    AcquisitionStream,
    Dataset,
    IonizationMode,
    Ms2Group,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    User,
    Workspace,
    WorkspaceMember,
    hash_access_token,
)
from mascope_backend.db.id import gen_id
from mascope_backend.method_keys import chemistry_key, instrument_key, method_key
from mascope_signal import ms2_store


SEARCH = "/api/samples/search"
FACETS = "/api/samples/facets"

_SUFFIX = gen_id(6).lower()
#: The two instruments, as their workspaces name them.
INSTRUMENT_A = f"Finder-A-{_SUFFIX}"
INSTRUMENT_B = f"Finder-B-{_SUFFIX}"
INSTRUMENT_C = f"Finder-C-{_SUFFIX}"
#: The mechanisms of the two chemistries: x (modes x1 and x2), y (mode y).
MECH_X, MECH_Y = f"finder-x-{_SUFFIX}", f"finder-y-{_SUFFIX}"
CHEM_X, CHEM_Y = chemistry_key([MECH_X]), chemistry_key([MECH_Y])


def _utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


#: The acquisition samples of A and B: name -> what their file and item say.
#: ``mz`` is the file's range; ``stream`` the scan ranges of the stream the
#: sample reads, where it reads one.
_RECORD = {
    "a1": dict(
        workspace="A",
        instrument=INSTRUMENT_A,
        instrument_type="orbi",
        start=_utc(2026, 1, 10, 12),
        mz=[50.0, 750.0],
        method=r"C:\methods\Group\Alpha.meth",
        polarity="+",
        mode="x1",
    ),
    "a2": dict(
        workspace="A",
        instrument=INSTRUMENT_A.upper(),
        instrument_type="orbi",
        start=_utc(2026, 2, 10, 12),
        # Ends that round apart from their floor: 100 and 510 in the facet.
        mz=[96.0, 506.0],
        method="alpha.meth",
        polarity="-",
        mode="y",
    ),
    "a3": dict(
        workspace="A",
        instrument=INSTRUMENT_A,
        instrument_type="orbi",
        start=_utc(2026, 3, 10, 12),
        # A tie on an odd ten rounds up: 190 in the facet, where rounding
        # half to even would give 180.
        mz=[185.0, 1000.0],
        method=None,
        polarity="+",
        mode="x2",
    ),
    "a4": dict(
        workspace="A",
        instrument=INSTRUMENT_A,
        instrument_type="tof",
        start=_utc(2026, 3, 31, 23, 30),
        # A range of no two numbers: no m/z bounds.
        mz=[],
        method="CurrentAcquisition.ini",
        polarity="-",
        mode=None,
    ),
    "a5": dict(
        workspace="A",
        instrument=INSTRUMENT_A,
        instrument_type="orbi",
        start=_utc(2026, 4, 1, 0, 30),
        mz=[125.0, 660.0],
        stream=[[120.0, 400.0], [390.0, 760.0]],
        method="beta.meth",
        polarity="-",
        mode="y",
    ),
    "b1": dict(
        workspace="B",
        instrument=INSTRUMENT_B,
        instrument_type="orbi",
        start=_utc(2026, 1, 15, 12),
        mz=[50.0, 750.0],
        method="gamma.meth",
        polarity="+",
        mode="x1",
    ),
}

#: Samples of a1's file that are not in the acquisition record, and where
#: each sits: (workspace, batch type, item type).
_NOT_RECORD = {
    "moved": ("A", "ANALYSIS", "ACQUISITION"),
    "hand": ("A", "ACQUISITION", "SAMPLE"),
    "own_acq": ("own", "ACQUISITION", "ACQUISITION"),
    "copy": ("own", "ANALYSIS", "UNKNOWN"),
}

A_SAMPLES = {"a1", "a2", "a3", "a4", "a5"}


@pytest_asyncio.fixture(scope="module", autouse=True)
async def finder_sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


@pytest_asyncio.fixture(scope="module")
async def seeded(async_session_factory, roles):
    """The record, the samples beside it, and the module's two users."""
    workspaces = {name: gen_id() for name in ("A", "B", "own")}
    modes = {name: gen_id() for name in ("x1", "x2", "y")}
    samples = {name: gen_id() for name in (*_RECORD, *_NOT_RECORD)}
    files = {name: gen_id() for name in _RECORD}
    stream = gen_id()
    users = {
        "guest": User(
            email=f"finder-guest-{_SUFFIX}@test.com",
            username=f"finder_guest_{_SUFFIX}",
            hashed_password="123456",
            is_active=True,
            is_verified=False,
            role_id=roles["guest"].role_id,
        ),
        # A superuser whose role is no admin's: the flag alone clears the
        # workspace checks.
        "root": User(
            email=f"finder-root-{_SUFFIX}@test.com",
            username=f"finder_root_{_SUFFIX}",
            hashed_password="123456",
            is_active=True,
            is_verified=False,
            is_superuser=True,
            role_id=roles["guest"].role_id,
        ),
        "editor": User(
            email=f"finder-editor-{_SUFFIX}@test.com",
            username=f"finder_editor_{_SUFFIX}",
            hashed_password="123456",
            is_active=True,
            is_verified=False,
            role_id=roles["editor"].role_id,
        ),
    }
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
                    workspace_name=f"Finder own {_SUFFIX}",
                ),
            ]
        )
        session.add_all(
            [
                IonizationMode(
                    ionization_mode_id=modes["x1"],
                    ionization_mode_name=f"Finder X one {_SUFFIX}",
                    ionization_mode_polarity="+",
                    ionization_mechanism_ids=[MECH_X],
                ),
                IonizationMode(
                    ionization_mode_id=modes["x2"],
                    ionization_mode_name=f"Finder X two {_SUFFIX}",
                    ionization_mode_polarity="+",
                    ionization_mechanism_ids=[MECH_X],
                ),
                IonizationMode(
                    ionization_mode_id=modes["y"],
                    ionization_mode_name=f"Finder Y {_SUFFIX}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[MECH_Y],
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=workspaces["A"],
                    user_id=users["guest"].id,
                    workspace_role="guest",
                ),
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=workspaces["own"],
                    user_id=users["guest"].id,
                    workspace_role="owner",
                ),
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=workspaces["B"],
                    user_id=users["editor"].id,
                    workspace_role="editor",
                ),
            ]
        )
        datasets, batches = {}, {}
        for workspace in workspaces:
            dataset_type = "ANALYSIS" if workspace == "own" else "ACQUISITION"
            datasets[workspace] = gen_id()
            session.add(
                Dataset(
                    dataset_id=datasets[workspace],
                    workspace_id=workspaces[workspace],
                    dataset_name=f"Finder {workspace} {_SUFFIX}",
                    dataset_type=dataset_type,
                )
            )
        await session.flush()
        for workspace in workspaces:
            for batch_type in ("ACQUISITION", "ANALYSIS"):
                batches[workspace, batch_type] = gen_id()
                session.add(
                    SampleBatch(
                        sample_batch_id=batches[workspace, batch_type],
                        dataset_id=datasets[workspace],
                        sample_batch_name=f"Finder {workspace} {batch_type}",
                        sample_batch_type=batch_type,
                    )
                )
        for name, record in _RECORD.items():
            session.add(
                SampleFile(
                    sample_file_id=files[name],
                    filename=f"finder-{name}_{files[name]}.raw",
                    instrument=record["instrument"],
                    instrument_type=record["instrument_type"],
                    method_file=record["method"],
                    datetime=record["start"].replace(tzinfo=None),
                    datetime_utc=record["start"],
                    length=60.0,
                    range=record["mz"],
                    polarity=record["polarity"],
                )
            )
        await session.flush()
        session.add(
            AcquisitionStream(
                sample_file_id=files["a5"],
                stream_id=stream,
                stream_key="finder stream",
                signature_key="finder stream",
                signature={
                    "ms_order": 1,
                    "polarity": "-",
                    "scan_ranges": _RECORD["a5"]["stream"],
                },
                scan_count=4,
                blocks=1,
                t_first=0.0,
                t_last=3.0,
            )
        )
        await session.flush()

        def item(name, file_name, batch, item_type, record, **extra):
            return SampleItem(
                sample_item_id=samples[name],
                sample_batch_id=batch,
                sample_file_id=files[file_name],
                sample_item_name=f"Finder {name}",
                sample_item_type=item_type,
                sample_item_attributes={},
                polarity=record["polarity"],
                ionization_mode_id=record["mode"] and modes[record["mode"]],
                tic=1000.0,
                t0=0.0,
                t1=60.0,
                **extra,
            )

        for name, record in _RECORD.items():
            session.add(
                item(
                    name,
                    name,
                    batches[record["workspace"], "ACQUISITION"],
                    "ACQUISITION",
                    record,
                    stream_id=stream if "stream" in record else None,
                )
            )
        for name, (workspace, batch_type, item_type) in _NOT_RECORD.items():
            session.add(
                item(
                    name, "a1", batches[workspace, batch_type], item_type, _RECORD["a1"]
                )
            )
        await session.commit()
        for user in users.values():
            await session.refresh(user)
    yield {
        "samples": samples,
        "users": users,
        "modes": modes,
        "files": files,
        "workspaces": workspaces,
        "datasets": datasets,
    }
    async with async_session_factory() as session:
        # A workspace takes its datasets, batches, items and members with it,
        # and a file its stream.
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id.in_(workspaces.values()))
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(files.values()))
        )
        await session.execute(
            delete(IonizationMode).where(
                IonizationMode.ionization_mode_id.in_(modes.values())
            )
        )
        await session.execute(
            delete(AccessToken).where(
                AccessToken.user_id.in_([user.id for user in users.values()])
            )
        )
        await session.execute(
            delete(User).where(User.id.in_([user.id for user in users.values()]))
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
async def finder_guest(seeded):
    async with _client(seeded["users"]["guest"]) as client:
        yield client


@pytest_asyncio.fixture
async def finder_editor(seeded):
    async with _client(seeded["users"]["editor"]) as client:
        yield client


@pytest_asyncio.fixture
async def finder_root(seeded):
    async with _client(seeded["users"]["root"]) as client:
        yield client


async def _search(client, seeded, sample_filter=None, **body) -> tuple[list, dict]:
    """The names of the seeded samples on the page, in its order, and the answer."""
    response = await client.post(
        SEARCH, json={"filter": sample_filter or {"v": 1}, "limit": 1000, **body}
    )
    assert response.status_code == 200, response.text
    names = {sample_id: name for name, sample_id in seeded["samples"].items()}
    answer = response.json()
    return [
        names[row["sample_item_id"]]
        for row in answer["data"]
        if row["sample_item_id"] in names
    ], answer


async def _found(client, seeded, **clauses) -> set[str]:
    found, _ = await _search(client, seeded, {"v": 1, **clauses})
    return set(found)


# --- The scope ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_guest_finds_their_instrument_workspaces_record_alone(
    finder_guest, seeded
):
    """Not B's, where they are no member, and none of the samples beside the
    record, though they own the workspace two of them sit in."""
    found, answer = await _search(finder_guest, seeded)

    assert set(found) == A_SAMPLES
    assert answer["total"] == len(A_SAMPLES) == len(answer["data"])


@pytest.mark.asyncio
async def test_an_editor_finds_the_instrument_they_edit_alone(finder_editor, seeded):
    found, answer = await _search(finder_editor, seeded)

    assert found == ["b1"]
    assert answer["total"] == 1


@pytest.mark.asyncio
async def test_a_global_admin_and_a_superuser_find_every_instruments_record(
    admin_client, owner_client, finder_root, seeded
):
    """Without membership of either workspace; the samples beside the record
    stay out for them too. The suite's owner is a superuser and a global
    owner; the module's root is a superuser with the guest role."""
    for client in (admin_client, owner_client, finder_root):
        found = await _found(client, seeded, instrument=[INSTRUMENT_A, INSTRUMENT_B])

        assert found == A_SAMPLES | {"b1"}


@pytest_asyncio.fixture
async def sdk_token(async_session_factory, seeded):
    """A real ``mascope_sdk`` API token of the module's guest."""
    token = f"finder-{gen_id()}".ljust(43, "x")
    async with async_session_factory() as session:
        session.add(
            AccessToken(
                token_hash=hash_access_token(token),
                user_id=seeded["users"]["guest"].id,
                service_name="mascope_sdk",
            )
        )
        await session.commit()
    return token


def _token_client(token: str, service: str = "mascope_sdk") -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}", "X-Service-Name": service},
    )


@pytest.mark.asyncio
async def test_an_sdk_token_finds_what_its_user_finds(sdk_token, seeded):
    async with _token_client(sdk_token) as client:
        found = await _found(client, seeded)
        facets = await client.post(FACETS, json={"filter": {"v": 1}})

    assert found == A_SAMPLES
    assert facets.status_code == 200, facets.text
    assert facets.json()["total"] == len(A_SAMPLES)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [SEARCH, FACETS])
async def test_a_token_sent_as_another_service_is_refused(sdk_token, url):
    async with _token_client(sdk_token, "file-agent") as client:
        response = await client.post(url, json={"filter": {"v": 1}})

    assert response.status_code == 401, response.text


# --- The clauses -------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("span", "expected"),
    [
        # Half-open: a sample starting at `from` is in, one at `to` is out.
        (
            {"from": "2026-02-10T12:00:00Z", "to": "2026-03-10T12:00:00Z"},
            {"a2"},
        ),
        ({"from": "2026-03-10T12:00:00Z", "to": None}, {"a3", "a4", "a5"}),
        ({"from": "2026-03-10T12:00:00Z"}, {"a3", "a4", "a5"}),
        ({"to": "2026-02-10T12:00:00Z"}, {"a1"}),
        # An offset names the same instant; no offset is UTC.
        ({"from": "2026-04-01T02:00:00+02:00"}, {"a5"}),
        ({"from": "2026-04-01T00:00:00"}, {"a5"}),
        ({"from": None, "to": None}, A_SAMPLES),
        # The ends of the calendar, inside it once given in UTC.
        ({"from": "0001-01-01T00:00:00-03:00"}, A_SAMPLES),
        ({"to": "9999-12-31T23:00:00+03:00"}, A_SAMPLES),
    ],
)
async def test_the_time_clause_is_half_open_on_the_start(
    finder_guest, seeded, span, expected
):
    assert await _found(finder_guest, seeded, datetime_utc=span) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "spelling", [INSTRUMENT_A, INSTRUMENT_A.lower(), f"  {INSTRUMENT_A.upper()} "]
)
async def test_the_instrument_clause_finds_every_spelling_of_it(
    finder_guest, seeded, spelling
):
    """a2's file records the name in upper case."""
    assert await _found(finder_guest, seeded, instrument=[spelling]) == A_SAMPLES


@pytest.mark.asyncio
async def test_the_instrument_clause_finds_nothing_outside_the_scope(
    finder_guest, admin_client, seeded
):
    assert await _found(finder_guest, seeded, instrument=[INSTRUMENT_B]) == set()
    assert await _found(admin_client, seeded, instrument=[INSTRUMENT_B]) == {"b1"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chemistry", "expected"),
    [
        # Two modes of one chemistry, whatever they are named.
        ([CHEM_X], {"a1", "a3"}),
        ([CHEM_Y], {"a2", "a5"}),
        ([CHEM_Y, CHEM_X], {"a1", "a2", "a3", "a5"}),
        (["no-such-mechanism"], set()),
    ],
)
async def test_the_chemistry_clause_reads_every_mode_of_a_chemistry(
    finder_guest, seeded, chemistry, expected
):
    assert await _found(finder_guest, seeded, chemistry=chemistry) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("polarity", "expected"),
    [(["-"], {"a2", "a4", "a5"}), (["+"], {"a1", "a3"}), (["+", "-"], A_SAMPLES)],
)
async def test_the_polarity_clause(finder_guest, seeded, polarity, expected):
    assert await _found(finder_guest, seeded, polarity=polarity) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mz_range", "expected"),
    [
        # a5's file reads 125-660, its stream 120-760: the stream's is the
        # range it reads, so a5 covers 120-750 and its file would not.
        ({"covers": [120, 750]}, {"a1", "a5"}),
        ({"covers": [50, 750]}, {"a1"}),
        # Closed: a range covers its own ends.
        ({"covers": [100, 500]}, {"a1", "a2"}),
        ({"overlaps": [600, 700]}, {"a1", "a3", "a5"}),
        # Past a5's file range, inside its stream's.
        ({"overlaps": [700, 740]}, {"a1", "a3", "a5"}),
        # A range that only touches one: a1 starts at 50.
        ({"overlaps": [0, 50]}, {"a1"}),
        ({"overlaps": [1000, 1200]}, {"a3"}),
        ({"overlaps": [1001, 1200]}, set()),
    ],
)
async def test_the_mz_clause_compares_the_range_the_sample_reads(
    finder_guest, seeded, mz_range, expected
):
    """a4 has no range and matches neither form."""
    assert await _found(finder_guest, seeded, mz_range=mz_range) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("instrument_type", "expected"),
    [(["tof"], {"a4"}), (["orbi"], {"a1", "a2", "a3", "a5"})],
)
async def test_the_instrument_type_clause(
    finder_guest, seeded, instrument_type, expected
):
    assert (
        await _found(finder_guest, seeded, instrument_type=instrument_type) == expected
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "expected"),
    [
        # a1 records a path, a2 the bare name in another case.
        (["Alpha.meth"], {"a1", "a2"}),
        ([r"D:\elsewhere\ALPHA.METH"], {"a1", "a2"}),
        (["beta.meth"], {"a5"}),
        # No method name: a3 records none, a4 the name every TOF file has.
        ([""], {"a3", "a4"}),
        (["beta.meth", ""], {"a3", "a4", "a5"}),
        (["gamma.meth"], set()),
    ],
)
async def test_the_method_clause_reads_the_method_key(
    finder_guest, seeded, method, expected
):
    assert await _found(finder_guest, seeded, method=method) == expected


@pytest.mark.asyncio
async def test_every_clause_must_hold(finder_guest, seeded):
    found = await _found(
        finder_guest,
        seeded,
        polarity=["-"],
        instrument_type=["orbi"],
        datetime_utc={"from": "2026-03-01T00:00:00Z"},
    )

    assert found == {"a5"}


# --- The page ----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sort", "order", "expected"),
    [
        ("datetime_utc", "asc", ["a1", "a2", "a3", "a4", "a5"]),
        ("datetime_utc", "desc", ["a5", "a4", "a3", "a2", "a1"]),
        # a4 has no range: last either way.
        ("mz_min", "asc", ["a1", "a2", "a5", "a3", "a4"]),
        ("mz_max", "desc", ["a3", "a5", "a1", "a2", "a4"]),
    ],
)
async def test_a_page_is_in_the_order_asked(
    finder_guest, seeded, sort, order, expected
):
    found, _ = await _search(finder_guest, seeded, sort=sort, order=order)

    assert found == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_samples_that_share_the_value_keep_the_order_of_their_ids(
    finder_guest, seeded, order
):
    """Two positive samples and three negative ones: within each, the ids
    run in the direction asked, so a page boundary between them neither
    repeats a sample nor skips one."""
    _, answer = await _search(finder_guest, seeded, sort="polarity", order=order)

    runs = defaultdict(list)
    for row in answer["data"]:
        runs[row["polarity"]].append(row["sample_item_id"])
    assert {polarity: len(ids) for polarity, ids in runs.items()} == {"+": 2, "-": 3}
    for ids in runs.values():
        assert ids == sorted(ids, reverse=order == "desc")


@pytest.mark.asyncio
async def test_pages_split_the_samples_without_repeating_one(finder_guest, seeded):
    pages = [
        (await _search(finder_guest, seeded, page=page, limit=2))[0]
        for page in range(3)
    ]

    assert pages == [["a1", "a2"], ["a3", "a4"], ["a5"]]


@pytest.mark.asyncio
async def test_a_found_sample_says_where_it_is_and_what_it_reads(finder_guest, seeded):
    _, answer = await _search(finder_guest, seeded, {"v": 1, "method": ["beta.meth"]})

    (row,) = answer["data"]
    assert row["sample_item_id"] == seeded["samples"]["a5"]
    assert row["sample_item_name"] == "Finder a5"
    assert row["sample_file_id"] == seeded["files"]["a5"]
    assert row["filename"] == f"finder-a5_{seeded['files']['a5']}.raw"
    assert row["sample_batch_name"] == "Finder A ACQUISITION"
    assert row["dataset_id"] == seeded["datasets"]["A"]
    assert row["workspace_id"] == seeded["workspaces"]["A"]
    assert row["method_file"] == "beta.meth"
    assert (row["t0"], row["t1"], row["length"], row["tic"]) == (
        0.0,
        60.0,
        60.0,
        1000.0,
    )
    assert row["instrument"] == INSTRUMENT_A
    assert row["instrument_type"] == "orbi"
    assert row["polarity"] == "-"
    assert row["ionization_mode_id"] == seeded["modes"]["y"]
    assert row["ionization_mode_name"] == f"Finder Y {_SUFFIX}"
    assert row["chemistry"] == CHEM_Y
    assert row["method"] == "beta.meth"
    # Its stream's ends, not its file's.
    assert (row["mz_min"], row["mz_max"]) == (120.0, 760.0)
    assert row["datetime_utc"].startswith("2026-04-01T00:30:00")
    assert answer["filter"] == {"v": 1, "method": ["beta.meth"]}


@pytest.mark.asyncio
async def test_a_sample_with_no_mode_has_no_chemistry(finder_guest, seeded):
    _, answer = await _search(
        finder_guest, seeded, {"v": 1, "instrument_type": ["tof"]}
    )

    (row,) = answer["data"]
    assert row["chemistry"] is None
    assert row["ionization_mode_name"] is None
    assert row["method"] == ""


@pytest.mark.asyncio
async def test_a_found_sample_counts_its_files_samples_the_caller_can_open(
    finder_guest, finder_root, admin_client, seeded
):
    """The Samples column of Raw files: every sample of the row's file, its
    analysis copies included, in the workspaces the caller is a member of.
    a1's file has four more beside a1, two of them in the guest's own
    workspace; the admin finds a1 without being a member of any of them."""
    counts = {}
    for who, client in (
        ("guest", finder_guest),
        ("root", finder_root),
        ("admin", admin_client),
    ):
        _, answer = await _search(
            client, seeded, {"v": 1, "instrument": [INSTRUMENT_A]}
        )
        names = {sample_id: name for name, sample_id in seeded["samples"].items()}
        counts[who] = {
            names[row["sample_item_id"]]: row["sample_item_count"]
            for row in answer["data"]
        }

    others = dict.fromkeys(A_SAMPLES - {"a1"}, 1)
    assert counts["guest"] == {"a1": 5, **others}
    assert counts["root"] == {"a1": 5, **others}
    assert counts["admin"] == dict.fromkeys(A_SAMPLES, 0)


@pytest.mark.asyncio
async def test_an_editor_is_not_counted_samples_of_other_workspaces(
    finder_editor, async_session_factory, seeded
):
    """b1 is in the editor's instrument workspace and copied into one they
    are no member of: one sample, not two."""
    copy = gen_id()
    async with async_session_factory() as session:
        batch = await session.scalar(
            select(SampleBatch.sample_batch_id).where(
                SampleBatch.dataset_id == seeded["datasets"]["own"],
                SampleBatch.sample_batch_type == "ANALYSIS",
            )
        )
        session.add(
            SampleItem(
                sample_item_id=copy,
                sample_batch_id=batch,
                sample_file_id=seeded["files"]["b1"],
                sample_item_name="Finder b1 copy",
                sample_item_type="UNKNOWN",
                sample_item_attributes={},
                polarity="+",
                tic=1000.0,
                t0=0.0,
                t1=60.0,
            )
        )
        await session.commit()
    try:
        _, answer = await _search(finder_editor, seeded)
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(SampleItem).where(SampleItem.sample_item_id == copy)
            )
            await session.commit()

    (row,) = answer["data"]
    assert row["sample_item_id"] == seeded["samples"]["b1"]
    assert row["sample_item_count"] == 1


# --- Refused filters ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [SEARCH, FACETS])
@pytest.mark.parametrize(
    "body",
    [
        {"filter": {"v": 2}},
        {"filter": {}},
        {"filter": {"v": 1, "ms2": {"present": True}}},
        {"filter": {"v": 1, "ms2": {}}},
        {"filter": {"v": 1, "ms2": {"precursor": {"mz": 137.1}}}},
        {"filter": {"v": 1, "polarity": []}},
        {"filter": {"v": 1, "mz_range": {"covers": [750, 50]}}},
        # An offset that moves the time past an end of the calendar in UTC.
        {"filter": {"v": 1, "datetime_utc": {"from": "0001-01-01T00:00:00+03:00"}}},
        {"filter": {"v": 1, "datetime_utc": {"to": "9999-12-31T23:00:00-03:00"}}},
        {},
        {"filter": {"v": 1}, "unknown": True},
    ],
)
async def test_a_filter_it_cannot_read_is_a_422(finder_guest, url, body):
    response = await finder_guest.post(url, json=body)

    assert response.status_code == 422, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [SEARCH, FACETS])
async def test_the_metadata_clause_is_a_422_that_says_why(finder_guest, url):
    response = await finder_guest.post(
        url,
        json={
            "filter": {
                "v": 1,
                "metadata": [{"field": "site", "op": "eq", "value": "x"}],
            }
        },
    )

    assert response.status_code == 422, response.text
    assert NOT_YET["metadata"] in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"sort": "sample_item_id"},
        {"sort": "1' OR '1'='1"},
        {"order": "sideways"},
        {"limit": 1001},
        {"limit": 0},
        {"page": -1},
        {"page": MAX_PAGE + 1},
        # Its offset would overflow the database's 64-bit integer.
        {"page": 10**17, "limit": MAX_PAGE_SIZE},
    ],
)
async def test_a_page_it_cannot_make_is_a_422(finder_guest, body):
    response = await finder_guest.post(SEARCH, json={"filter": {"v": 1}, **body})

    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_the_last_page_it_can_make_is_an_empty_page(finder_guest):
    response = await finder_guest.post(
        SEARCH,
        json={"filter": {"v": 1}, "page": MAX_PAGE, "limit": MAX_PAGE_SIZE},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"] == []


# --- Facets ------------------------------------------------------------------


async def _facets(client, sample_filter) -> dict:
    response = await client.post(FACETS, json={"filter": sample_filter})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_the_facets_of_the_whole_record(finder_guest, seeded):
    answer = await _facets(finder_guest, {"v": 1})

    assert answer["total"] == 5
    facets = answer["facets"]
    assert facets["datetime_utc"] == [
        {"value": "2026-01", "count": 1},
        {"value": "2026-02", "count": 1},
        # a4 starts on the last evening of March, a5 just after midnight
        # into April, in UTC.
        {"value": "2026-03", "count": 2},
        {"value": "2026-04", "count": 1},
    ]
    assert facets["instrument"] == [
        {"value": instrument_key(INSTRUMENT_A), "count": 5, "label": INSTRUMENT_A}
    ]
    assert facets["chemistry"] == [
        {
            "value": CHEM_X,
            "count": 2,
            "label": f"Finder X one {_SUFFIX} / Finder X two {_SUFFIX}",
        },
        {"value": CHEM_Y, "count": 2, "label": f"Finder Y {_SUFFIX}"},
        {"value": None, "count": 1, "label": None},
    ]
    assert facets["polarity"] == [
        {"value": "-", "count": 3},
        {"value": "+", "count": 2},
    ]
    assert facets["mz_range"] == [
        {"value": [50.0, 750.0], "count": 1},
        # 96 to 506, each end to the nearest 10.
        {"value": [100.0, 510.0], "count": 1},
        # a5's stream: 120 to 760.
        {"value": [120.0, 760.0], "count": 1},
        # 185 to 1000: the tie rounds up.
        {"value": [190.0, 1000.0], "count": 1},
        {"value": None, "count": 1},
    ]
    assert facets["instrument_type"] == [
        {"value": "orbi", "count": 4},
        {"value": "tof", "count": 1},
    ]
    assert facets["method"] == [
        {"value": "", "count": 2},
        {"value": "alpha.meth", "count": 2},
        {"value": "beta.meth", "count": 1},
    ]


@pytest.mark.asyncio
async def test_a_clauses_facet_is_counted_under_the_other_clauses_alone(
    finder_guest, seeded
):
    """Choosing negative leaves the positive samples in the polarity facet,
    and every other facet counts the negative samples alone."""
    answer = await _facets(finder_guest, {"v": 1, "polarity": ["-"]})

    facets = answer["facets"]
    assert answer["total"] == 3
    assert facets["polarity"] == [
        {"value": "-", "count": 3},
        {"value": "+", "count": 2},
    ]
    assert facets["instrument_type"] == [
        {"value": "orbi", "count": 2},
        {"value": "tof", "count": 1},
    ]
    assert facets["datetime_utc"] == [
        {"value": "2026-02", "count": 1},
        {"value": "2026-03", "count": 1},
        {"value": "2026-04", "count": 1},
    ]


@pytest.mark.asyncio
async def test_a_value_no_sample_holds_under_the_other_clauses_is_left_out(
    finder_guest, seeded
):
    """Every positive sample is an Orbitrap one of chemistry x: the TOF
    sample, chemistry y and the sample with no chemistry are not offered."""
    facets = (await _facets(finder_guest, {"v": 1, "polarity": ["+"]}))["facets"]

    assert facets["instrument_type"] == [{"value": "orbi", "count": 2}]
    assert [bucket["value"] for bucket in facets["chemistry"]] == [CHEM_X]
    assert facets["polarity"] == [
        {"value": "-", "count": 3},
        {"value": "+", "count": 2},
    ]


@pytest_asyncio.fixture
async def sessions_in_utc_minus_3(async_engine, monkeypatch):
    """The application's database sessions, in a Postgres session zone of UTC-3."""
    engine = create_async_engine(
        async_engine.url, connect_args={"server_settings": {"timezone": "Etc/GMT+3"}}
    )
    monkeypatch.setattr(
        db_module,
        "ASYNC_SESSION_MAKER",
        async_sessionmaker(engine, expire_on_commit=False, autoflush=False),
    )
    yield
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_month_is_the_utc_month_whatever_the_sessions_zone(
    finder_guest, seeded, sessions_in_utc_minus_3
):
    """a5 starts at 00:30 UTC on 1 April, the evening of 31 March in UTC-3."""
    facets = (await _facets(finder_guest, {"v": 1}))["facets"]

    assert facets["datetime_utc"][-2:] == [
        {"value": "2026-03", "count": 2},
        {"value": "2026-04", "count": 1},
    ]


@pytest.mark.asyncio
async def test_the_instrument_facet_folds_its_spellings(admin_client, seeded):
    """a2 is recorded in upper case: one instrument, labelled by the spelling
    most of its samples carry."""
    answer = await _facets(admin_client, {"v": 1, "chemistry": [CHEM_X, CHEM_Y]})

    by_key = {bucket["value"]: bucket for bucket in answer["facets"]["instrument"]}
    assert by_key[instrument_key(INSTRUMENT_A)] == {
        "value": instrument_key(INSTRUMENT_A),
        "count": 4,
        "label": INSTRUMENT_A,
    }
    assert by_key[instrument_key(INSTRUMENT_B)]["count"] == 1


#: The facets as a grouped query over the scope reads them: (the SQL value
#: grouped on, the facet value of a grouped value).
_GROUPED = {
    "datetime_utc": (
        "to_char(sv.datetime_utc AT TIME ZONE 'UTC', 'YYYY-MM')",
        lambda value, modes: value,
    ),
    "instrument": ("sv.instrument", lambda value, modes: instrument_key(value)),
    "chemistry": (
        "sv.ionization_mode_id",
        lambda value, modes: None if value is None else chemistry_key(modes[value]),
    ),
    "polarity": ("sv.polarity", lambda value, modes: value),
    "mz_range": (
        "CASE WHEN sv.mz_min IS NULL OR sv.mz_max IS NULL THEN NULL ELSE "
        "json_build_array(round(sv.mz_min::numeric / 10) * 10, "
        "round(sv.mz_max::numeric / 10) * 10)::text END",
        lambda value, modes: value,
    ),
    "instrument_type": ("sv.instrument_type", lambda value, modes: value),
    "method": ("sv.method_file", lambda value, modes: method_key(value)),
}

#: The filter the grouped query checks the facets under, and each clause's
#: condition in SQL.
_CHECKED_FILTER = {
    "v": 1,
    "polarity": ["-", "+"],
    "mz_range": {"overlaps": [0, 1000]},
    "datetime_utc": {"from": "2026-01-01T00:00:00Z"},
}
_CHECKED_SQL = {
    "polarity": "sv.polarity IN ('-', '+')",
    "mz_range": "sv.mz_min <= 1000 AND sv.mz_max >= 0",
    "datetime_utc": "sv.datetime_utc >= '2026-01-01T00:00:00Z'",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["guest", "editor"])
async def test_facet_counts_equal_a_grouped_query_over_the_same_scope(
    async_session_factory, seeded, who
):
    """The scope written out in SQL, as section 4.2 of the note states it,
    and each clause's facet grouped under the other clauses."""
    user = seeded["users"][who]
    async with _client(user) as client:
        facets = (await _facets(client, _CHECKED_FILTER))["facets"]

    async with async_session_factory() as session:
        modes = dict(
            (
                await session.execute(
                    select(
                        IonizationMode.ionization_mode_id,
                        IonizationMode.ionization_mechanism_ids,
                    )
                )
            ).all()
        )
        for name, (grouped, facet_value) in _GROUPED.items():
            others = " AND ".join(
                sql for clause, sql in _CHECKED_SQL.items() if clause != name
            )
            rows = await session.execute(
                text(
                    f"SELECT {grouped}, count(*) FROM sample_view sv "
                    "JOIN sample_batch b ON b.sample_batch_id = sv.sample_batch_id "
                    "JOIN dataset d ON d.dataset_id = b.dataset_id "
                    "JOIN workspace w ON w.workspace_id = d.workspace_id "
                    "WHERE b.sample_batch_type = 'ACQUISITION' "
                    "AND sv.sample_item_type = 'ACQUISITION' AND w.is_system "
                    "AND d.workspace_id IN (SELECT workspace_id FROM "
                    "workspace_member WHERE user_id = :user) "
                    f"AND {others} GROUP BY 1"
                ),
                {"user": user.id},
            )
            expected: Counter = Counter()
            for value, count in rows:
                expected[facet_value(value, modes)] += count

            answered = {
                (
                    str(bucket["value"]).replace(" ", "")
                    if name == "mz_range" and bucket["value"] is not None
                    else bucket["value"]
                ): bucket["count"]
                for bucket in facets[name]
            }
            grouped_values = defaultdict(int)
            for value, count in expected.items():
                if name == "mz_range" and value is not None:
                    low, high = (float(end) for end in value.strip("[]").split(","))
                    value = str([low, high]).replace(" ", "")
                grouped_values[value] += count
            assert answered == dict(grouped_values), name


# --- The ms2 clause ----------------------------------------------------------

#: C's samples: name -> (file, polarity, window [s]). m1 to m5 are windows of
#: one Orbitrap file; t1 is a TOF file's.
_MS2_SAMPLES = {
    "m1": ("orbi", "+", (0.0, 10.0)),
    "m2": ("orbi", "+", (10.0, 20.0)),
    "m3": ("orbi", "+", (20.0, 30.0)),
    "m4": ("orbi", "-", (0.0, 30.0)),
    "m5": ("orbi", "+", (30.0, 40.0)),
    "t1": ("tof", "+", (0.0, 60.0)),
}

#: The Orbitrap file's groups: (polarity, parent peak m/z, activation kind,
#: NCE, span [s]). Each positive one lies inside one window alone; the
#: negative one spans m1 to m3's windows in the other polarity; the last
#: lies past every window.
_MS2_GROUPS = [
    ("+", 137.0, "hcd", 25.0, (1.0, 3.0)),
    ("+", 200.0, "hcd", 35.0, (12.0, 14.0)),
    ("+", 137.5, "cid@hcd", None, (22.0, 24.0)),
    ("-", 300.0, "hcd", 30.0, (5.0, 25.0)),
    ("+", 400.0, "hcd", 25.0, (45.0, 50.0)),
]

C_SAMPLES = set(_MS2_SAMPLES)
C_WITH_MS2 = {"m1", "m2", "m3", "m4"}


def _group(sample_file_id, polarity, mz, kind, nce, span) -> Ms2Group:
    activation = "" if kind is None else kind if nce is None else f"{kind}{nce:.2f}"
    return Ms2Group(
        sample_file_id=sample_file_id,
        polarity=polarity,
        precursor_key=ms2_store.group_key(mz, activation),
        parent_peak_mz=mz,
        activation=activation,
        activation_kind=kind,
        nce=nce,
        hcd_energy=[],
        isolation_widths=[{"isolation_width": 1.0, "scan_count": 3}],
        scan_count=3,
        t_min=span[0],
        t_max=span[1],
        low_mass=40.0,
        high_mass=500.0,
    )


@pytest_asyncio.fixture(scope="module")
async def ms2_record(async_session_factory, roles, seeded):
    """C's record, its guest, and one group on a1's file.

    a1's group is positive, inside a1's window, so a1 holds it, and so would
    the samples beside the record that share a1's file, were they found.
    """
    workspace, dataset, batch = gen_id(), gen_id(), gen_id()
    files = {kind: gen_id() for kind in ("orbi", "tof")}
    samples = {name: gen_id() for name in _MS2_SAMPLES}
    guest = User(
        email=f"finder-ms2-{_SUFFIX}@test.com",
        username=f"finder_ms2_{_SUFFIX}",
        hashed_password="123456",
        is_active=True,
        is_verified=False,
        role_id=roles["guest"].role_id,
    )
    start = _utc(2026, 5, 10, 12)
    async with async_session_factory() as session:
        session.add(guest)
        session.add(
            Workspace(
                workspace_id=workspace,
                workspace_name=f"Acquisitions {INSTRUMENT_C}",
                is_system=True,
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=workspace,
                user_id=guest.id,
                workspace_role="guest",
            )
        )
        session.add(
            Dataset(
                dataset_id=dataset,
                workspace_id=workspace,
                dataset_name=f"Finder C {_SUFFIX}",
                dataset_type="ACQUISITION",
            )
        )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=batch,
                dataset_id=dataset,
                sample_batch_name="Finder C ACQUISITION",
                sample_batch_type="ACQUISITION",
            )
        )
        for kind, sample_file_id in files.items():
            session.add(
                SampleFile(
                    sample_file_id=sample_file_id,
                    filename=f"finder-c-{kind}_{sample_file_id}.raw",
                    instrument=INSTRUMENT_C,
                    instrument_type=kind,
                    method_file="delta.meth",
                    datetime=start.replace(tzinfo=None),
                    datetime_utc=start,
                    length=60.0,
                    range=[50.0, 750.0],
                    polarity="+-",
                )
            )
        await session.flush()
        for name, (kind, polarity, (t0, t1)) in _MS2_SAMPLES.items():
            session.add(
                SampleItem(
                    sample_item_id=samples[name],
                    sample_batch_id=batch,
                    sample_file_id=files[kind],
                    sample_item_name=f"Finder {name}",
                    sample_item_type="ACQUISITION",
                    sample_item_attributes={},
                    polarity=polarity,
                    tic=1000.0,
                    t0=t0,
                    t1=t1,
                )
            )
        session.add_all(_group(files["orbi"], *group) for group in _MS2_GROUPS)
        session.add(
            _group(seeded["files"]["a1"], "+", 150.0, "hcd", 25.0, (10.0, 12.0))
        )
        await session.commit()
        await session.refresh(guest)
    seeded["samples"].update(samples)
    yield {"user": guest, "batch": batch, "samples": samples}
    for name in samples:
        del seeded["samples"][name]
    async with async_session_factory() as session:
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace)
        )
        # A file takes its groups with it; a1's group goes on its own.
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(files.values()))
        )
        await session.execute(
            delete(Ms2Group).where(Ms2Group.sample_file_id == seeded["files"]["a1"])
        )
        await session.execute(delete(User).where(User.id == guest.id))
        await session.commit()


@pytest_asyncio.fixture
async def ms2_guest(ms2_record):
    async with _client(ms2_record["user"]) as client:
        yield client


@pytest.mark.asyncio
async def test_has_true_and_has_false_split_the_scope_as_the_listing_counts(
    ms2_guest, ms2_record, seeded
):
    """The split is the samples listing's ``ms2_group_count > 0``: m4 holds
    the negative group alone, m5 none, t1 is a TOF sample."""
    with_ms2 = await _found(ms2_guest, seeded, ms2={"has": True})
    without = await _found(ms2_guest, seeded, ms2={"has": False})
    response = await ms2_guest.get(
        f"/api/samples?sample_batch_id={ms2_record['batch']}"
    )
    assert response.status_code == 200, response.text
    counts = {
        sample["sample_item_name"].removeprefix("Finder "): sample["ms2_group_count"]
        for sample in response.json()["data"]
    }

    assert with_ms2 == C_WITH_MS2
    assert without == C_SAMPLES - C_WITH_MS2
    assert set(counts) == C_SAMPLES
    assert with_ms2 == {name for name, count in counts.items() if count > 0}
    assert without == {name for name, count in counts.items() if count == 0}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("precursor", "expected"),
    [
        # Within the tolerance, both ends included: 137.0 and 137.5.
        ({"mz": 137.25, "tolerance": 0.25}, {"m1", "m3"}),
        ({"mz": 137.0, "tolerance": 0.5}, {"m1", "m3"}),
        # Just short of either end.
        ({"mz": 137.25, "tolerance": 0.2499}, set()),
        ({"mz": 137.0, "tolerance": 0.4999}, {"m1"}),
        ({"mz": 137.5, "tolerance": 0}, {"m3"}),
        # m2's window alone holds it, not m1's or m3's of the same file.
        ({"mz": 200.0, "tolerance": 0.001}, {"m2"}),
        # Negative: m4's, not m1 to m3's, whose windows its span meets.
        ({"mz": 300.0, "tolerance": 0.001}, {"m4"}),
        # Past every window.
        ({"mz": 400.0, "tolerance": 1}, set()),
        # The activation kind, as stored.
        ({"mz": 137.25, "tolerance": 0.25, "activation_kind": "hcd"}, {"m1"}),
        ({"mz": 137.25, "tolerance": 0.25, "activation_kind": "cid@hcd"}, {"m3"}),
        ({"mz": 137.25, "tolerance": 0.25, "activation_kind": "HCD"}, set()),
        # The NCE range, both ends included; 137.5 has no NCE.
        ({"mz": 137.25, "tolerance": 0.25, "nce": [20, 30]}, {"m1"}),
        ({"mz": 137.25, "tolerance": 0.25, "nce": [25, 25]}, {"m1"}),
        ({"mz": 137.25, "tolerance": 0.25, "nce": [25.001, 40]}, set()),
        ({"mz": 137.25, "tolerance": 0.25, "nce": [10, 24.999]}, set()),
        ({"mz": 137.5, "tolerance": 0, "nce": [-1000, 1000]}, set()),
        # The kind and the range must both hold, in one group.
        (
            {
                "mz": 137.25,
                "tolerance": 0.25,
                "activation_kind": "hcd",
                "nce": [30, 40],
            },
            set(),
        ),
    ],
)
async def test_a_precursor_finds_the_samples_holding_a_group_of_it(
    ms2_guest, seeded, precursor, expected
):
    assert await _found(ms2_guest, seeded, ms2={"precursor": precursor}) == expected


@pytest.mark.asyncio
async def test_the_ms2_clause_holds_beside_the_other_clauses(ms2_guest, seeded):
    found = await _found(ms2_guest, seeded, polarity=["+"], ms2={"has": True})

    assert found == {"m1", "m2", "m3"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ms2", "expected"),
    [
        ({"has": True}, {"a1"}),
        ({"has": False}, A_SAMPLES - {"a1"}),
        ({"precursor": {"mz": 150.0, "tolerance": 0.01}}, {"a1"}),
        ({"precursor": {"mz": 200.0, "tolerance": 0.01}}, set()),
    ],
)
async def test_through_ms2_a_guest_finds_nothing_outside_their_workspaces(
    finder_guest, ms2_record, seeded, ms2, expected
):
    """Not C's samples, and not the samples beside the record on a1's file,
    which would hold its group too; a TOF sample (a4) has none."""
    assert await _found(finder_guest, seeded, ms2=ms2) == expected


@pytest.mark.asyncio
async def test_through_ms2_an_sdk_token_finds_what_its_user_finds(
    sdk_token, ms2_record, seeded
):
    async with _token_client(sdk_token) as client:
        found = await _found(client, seeded, ms2={"has": True})
        facets = await client.post(
            FACETS, json={"filter": {"v": 1, "ms2": {"has": True}}}
        )

    assert found == {"a1"}
    assert facets.status_code == 200, facets.text
    assert facets.json()["total"] == 1
    assert facets.json()["facets"]["ms2"] == [
        {"value": True, "count": 1},
        {"value": False, "count": 4},
    ]


@pytest.mark.asyncio
async def test_a_superuser_finds_every_instruments_samples_through_ms2(
    finder_root, ms2_record, seeded
):
    found = await _found(
        finder_root,
        seeded,
        instrument=[INSTRUMENT_A, INSTRUMENT_B, INSTRUMENT_C],
        ms2={"has": True},
    )

    assert found == C_WITH_MS2 | {"a1"}


@pytest.mark.asyncio
async def test_the_ms2_facet_of_the_whole_scope(ms2_guest, ms2_record):
    answer = await _facets(ms2_guest, {"v": 1})

    assert answer["total"] == len(C_SAMPLES)
    assert answer["facets"]["ms2"] == [
        {"value": True, "count": len(C_WITH_MS2)},
        {"value": False, "count": len(C_SAMPLES - C_WITH_MS2)},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ms2",
    [
        {"has": True},
        {"has": False},
        {"precursor": {"mz": 200.0, "tolerance": 0.001}},
        {"precursor": {"mz": 999.0, "tolerance": 0.001}},
    ],
)
async def test_the_ms2_facet_leaves_out_its_own_clause(
    ms2_guest, ms2_record, seeded, ms2
):
    """In either form; every other facet counts under it."""
    whole = await _facets(ms2_guest, {"v": 1})
    answer = await _facets(ms2_guest, {"v": 1, "ms2": ms2})
    _, searched = await _search(ms2_guest, seeded, {"v": 1, "ms2": ms2})

    assert answer["facets"]["ms2"] == whole["facets"]["ms2"]
    assert answer["total"] == searched["total"]
    assert (
        sum(b["count"] for b in answer["facets"]["instrument_type"])
        == (searched["total"])
    )


@pytest.mark.asyncio
async def test_other_facets_count_under_the_ms2_clause(ms2_guest, ms2_record):
    """Under has: true the TOF sample is gone from the instrument type."""
    answer = await _facets(ms2_guest, {"v": 1, "ms2": {"has": True}})

    assert answer["total"] == len(C_WITH_MS2)
    assert answer["facets"]["instrument_type"] == [
        {"value": "orbi", "count": len(C_WITH_MS2)}
    ]
    assert answer["facets"]["polarity"] == [
        {"value": "+", "count": 3},
        {"value": "-", "count": 1},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "others",
    [
        {},
        {"polarity": ["+"]},
        {"polarity": ["-"]},
        {"instrument_type": ["tof"]},
        {"polarity": ["+"], "ms2": {"precursor": {"mz": 137.0, "tolerance": 0.5}}},
    ],
)
async def test_each_ms2_bucket_sent_as_has_finds_its_count(
    ms2_guest, ms2_record, seeded, others
):
    """The two buckets add up to the samples the other clauses find, and a
    bucket's value, sent as ``has`` in place of the clause, finds exactly its
    count. A bucket no sample holds is left out, as in every facet."""
    rest = {clause: value for clause, value in others.items() if clause != "ms2"}
    facets = (await _facets(ms2_guest, {"v": 1, **others}))["facets"]
    under_the_rest = await _found(ms2_guest, seeded, **rest)

    assert sum(bucket["count"] for bucket in facets["ms2"]) == len(under_the_rest)
    for bucket in facets["ms2"]:
        _, answer = await _search(
            ms2_guest, seeded, {"v": 1, **rest, "ms2": {"has": bucket["value"]}}
        )
        assert answer["total"] == bucket["count"] > 0
    assert [bucket["value"] for bucket in facets["ms2"]] == [
        value
        for value in (True, False)
        if await _found(ms2_guest, seeded, **rest, ms2={"has": value})
    ]


# --- Every bucket selects itself ---------------------------------------------

INSTRUMENT_D = f"Finder-D-{_SUFFIX}"

#: D's samples: name -> (m/z range of the file, polarity, mode, start,
#: instrument type, method). d1's ends lie off the step, d2's on a half that
#: rounds up; d3 has no range and no mode, d4 no polarity, and d6 and d7 one
#: end of a range alone (``_ONE_END``): d6 its low end, d7 its high end.
_BUCKET_SAMPLES = {
    "d1": ([50.3, 749.6], "+", "x1", _utc(2026, 6, 10, 12), "orbi", "alpha.meth"),
    "d2": ([55.0, 745.0], "-", "y", _utc(2026, 6, 30, 23, 59), "orbi", None),
    "d3": ([], "+", None, _utc(2026, 7, 1, 0, 0), "tof", "CurrentAcquisition.ini"),
    "d4": ([50.0, 750.0], None, "x2", _utc(2026, 7, 15, 12), "orbi", "alpha.meth"),
    "d5": ([96.0, 506.0], "-", "y", _utc(2026, 8, 1, 12), "orbi", "beta.meth"),
    "d6": ([], "+", "x1", _utc(2026, 8, 15, 12), "orbi", "gamma.meth"),
    "d7": ([], "-", "y", _utc(2026, 8, 20, 12), "orbi", "beta.meth"),
}

#: The one m/z end a sample's file records, where it records only one:
#: the column and its value.
_ONE_END = {"d6": ("mz_min", 80.0), "d7": ("mz_max", 700.0)}

D_SAMPLES = set(_BUCKET_SAMPLES)


@pytest_asyncio.fixture(scope="module")
async def bucket_record(async_session_factory, roles, seeded):
    """D's record, one file per sample, and a guest of D alone."""
    workspace, dataset, batch = gen_id(), gen_id(), gen_id()
    files = {name: gen_id() for name in _BUCKET_SAMPLES}
    samples = {name: gen_id() for name in _BUCKET_SAMPLES}
    guest = User(
        email=f"finder-buckets-{_SUFFIX}@test.com",
        username=f"finder_buckets_{_SUFFIX}",
        hashed_password="123456",
        is_active=True,
        is_verified=False,
        role_id=roles["guest"].role_id,
    )
    async with async_session_factory() as session:
        session.add(guest)
        session.add(
            Workspace(
                workspace_id=workspace,
                workspace_name=f"Acquisitions {INSTRUMENT_D}",
                is_system=True,
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=workspace,
                user_id=guest.id,
                workspace_role="guest",
            )
        )
        session.add(
            Dataset(
                dataset_id=dataset,
                workspace_id=workspace,
                dataset_name=f"Finder D {_SUFFIX}",
                dataset_type="ACQUISITION",
            )
        )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=batch,
                dataset_id=dataset,
                sample_batch_name="Finder D ACQUISITION",
                sample_batch_type="ACQUISITION",
            )
        )
        for name, (mz, _, _, start, kind, method) in _BUCKET_SAMPLES.items():
            sample_file = SampleFile(
                sample_file_id=files[name],
                filename=f"finder-{name}_{files[name]}.raw",
                instrument=INSTRUMENT_D,
                instrument_type=kind,
                method_file=method,
                datetime=start.replace(tzinfo=None),
                datetime_utc=start,
                length=60.0,
                range=mz,
                polarity="+-",
            )
            if name in _ONE_END:
                column, value = _ONE_END[name]
                setattr(sample_file, column, value)
            session.add(sample_file)
        await session.flush()
        for name, (_, polarity, mode, *_) in _BUCKET_SAMPLES.items():
            session.add(
                SampleItem(
                    sample_item_id=samples[name],
                    sample_batch_id=batch,
                    sample_file_id=files[name],
                    sample_item_name=f"Finder {name}",
                    sample_item_type="ACQUISITION",
                    sample_item_attributes={},
                    polarity=polarity,
                    ionization_mode_id=mode and seeded["modes"][mode],
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                )
            )
        await session.commit()
        await session.refresh(guest)
    seeded["samples"].update(samples)
    yield {"user": guest}
    for name in samples:
        del seeded["samples"][name]
    async with async_session_factory() as session:
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace)
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(files.values()))
        )
        await session.execute(delete(User).where(User.id == guest.id))
        await session.commit()


@pytest_asyncio.fixture
async def bucket_guest(bucket_record):
    async with _client(bucket_record["user"]) as client:
        yield client


def _next_month(month: str) -> str:
    year, number = (int(part) for part in month.split("-"))
    year, number = (year + 1, 1) if number == 12 else (year, number + 1)
    return f"{year:04d}-{number:02d}"


def _bucket_clause(facet: str, value):
    """The clause that selects a facet's bucket, as the routes' docstrings say."""
    if facet == "datetime_utc":
        return {
            "from": f"{value}-01T00:00:00Z",
            "to": f"{_next_month(value)}-01T00:00:00Z",
        }
    if facet == "mz_range":
        return {"none": True} if value is None else {"rounded": value}
    if facet == "ms2":
        return {"has": value}
    return [value]


@pytest.mark.asyncio
async def test_the_bucket_record_has_every_kind_of_null_bucket(bucket_guest):
    """What the next test relies on: the facets of D hold each null bucket."""
    facets = (await _facets(bucket_guest, {"v": 1}))["facets"]

    assert facets["chemistry"][-1] == {"value": None, "count": 1, "label": None}
    assert facets["polarity"][-1] == {"value": None, "count": 1}
    assert facets["mz_range"] == [
        # d1 at 50.3 to 749.6, and d4 on the ends themselves.
        {"value": [50.0, 750.0], "count": 2},
        # d2 at 55 to 745: each half rounds up.
        {"value": [60.0, 750.0], "count": 1},
        {"value": [100.0, 510.0], "count": 1},
        # d3 with no end, d6 with its low end alone, d7 with its high end.
        {"value": None, "count": 3},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "others",
    [
        {},
        {"polarity": ["+"]},
        {"polarity": [None, "-"]},
        {"chemistry": [None]},
        {"mz_range": {"rounded": [50, 750]}},
        {"mz_range": {"none": True}},
        {"instrument_type": ["orbi"], "method": [""]},
        {"datetime_utc": {"from": "2026-07-01T00:00:00Z"}},
    ],
)
async def test_every_bucket_sent_as_its_clause_finds_its_count(
    bucket_guest, bucket_record, seeded, others
):
    """For every facet and every bucket, the clause built from the bucket's
    value, in place of the facet's own clause, finds exactly its count."""
    facets = (await _facets(bucket_guest, {"v": 1, **others}))["facets"]

    checked = 0
    for facet, buckets in facets.items():
        rest = {clause: value for clause, value in others.items() if clause != facet}
        under_the_rest = await _found(bucket_guest, seeded, **rest)
        assert sum(bucket["count"] for bucket in buckets) == len(under_the_rest), facet
        for bucket in buckets:
            _, answer = await _search(
                bucket_guest,
                seeded,
                {"v": 1, **rest, facet: _bucket_clause(facet, bucket["value"])},
            )
            assert answer["total"] == bucket["count"] > 0, (facet, bucket)
            checked += 1
    assert checked >= len(facets)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mz_range", "expected"),
    [
        # d1 reads 50.3 to 749.6: in the bucket [50, 750], found by it.
        ({"rounded": [50, 750]}, {"d1", "d4"}),
        # covers keeps its answer: d1's range does not contain 50 to 750.
        ({"covers": [50, 750]}, {"d4"}),
        # d2 reads 55 to 745, each half rounded up.
        ({"rounded": [60, 750]}, {"d2"}),
        # Each end equals its bound, neither is a limit.
        ({"rounded": [50, 740]}, set()),
        ({"rounded": [50, 760]}, set()),
        ({"rounded": [40, 750]}, set()),
        ({"rounded": [100, 510]}, {"d5"}),
        # No range, or one end of one: the low end (d6) or the high end (d7).
        ({"none": True}, {"d3", "d6", "d7"}),
    ],
)
async def test_the_rounded_and_none_forms_select_the_facets_buckets(
    bucket_guest, seeded, mz_range, expected
):
    assert await _found(bucket_guest, seeded, mz_range=mz_range) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("clause", "value", "expected"),
    [
        ("chemistry", [None], {"d3"}),
        ("chemistry", [CHEM_X, None], {"d1", "d3", "d4", "d6"}),
        ("chemistry", [CHEM_X], {"d1", "d4", "d6"}),
        ("polarity", [None], {"d4"}),
        ("polarity", ["+", None], {"d1", "d3", "d4", "d6"}),
        ("polarity", ["+"], {"d1", "d3", "d6"}),
    ],
)
async def test_a_null_selects_the_samples_with_none_beside_the_values_named(
    bucket_guest, seeded, clause, value, expected
):
    assert await _found(bucket_guest, seeded, **{clause: value}) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "others",
    [
        {"chemistry": [CHEM_X, None]},
        {"polarity": ["+", None]},
        {"mz_range": {"none": True}},
        {"mz_range": {"rounded": [50, 750]}},
    ],
)
async def test_a_clause_with_a_null_or_a_new_form_leaves_its_own_facet_alone(
    bucket_guest, seeded, others
):
    """Its own facet counts as if it were not given; the others count under it."""
    (clause,) = others
    whole = await _facets(bucket_guest, {"v": 1})
    answer = await _facets(bucket_guest, {"v": 1, **others})
    _, searched = await _search(bucket_guest, seeded, {"v": 1, **others})

    assert answer["facets"][clause] == whole["facets"][clause]
    assert answer["total"] == searched["total"]
    assert (
        sum(b["count"] for b in answer["facets"]["instrument_type"])
        == (searched["total"])
    )


@pytest.mark.asyncio
async def test_a_mode_id_that_names_no_mode_is_selected_by_the_null_chemistry(
    async_session_factory, bucket_record, seeded
):
    """The facet's null bucket counts a mode id the modes read do not name,
    and so does the clause's null. The foreign key keeps such an id out of
    ``sample_item`` but for a mode deleted between the read and the query, so
    the modes read here leave x2 out instead: d4's mode."""
    user = bucket_record["user"]
    names = {sample_id: name for name, sample_id in seeded["samples"].items()}
    async with async_session_factory() as session:
        modes_without_x2 = await service._modes(session)
        del modes_without_x2[seeded["modes"]["x2"]]
        conditions = await service._conditions(
            session,
            SampleFilter.model_validate({"v": 1, "chemistry": [None]}),
            modes_without_x2,
        )
        found = await session.scalars(
            service.Selection(user, conditions, modes_without_x2).apply(
                select(Sample.sample_item_id).select_from(Sample)
            )
        )
        _, grouped = await service._grouped(
            session, service.Selection(user, {}, modes_without_x2)
        )
    facet = service._facets(grouped, modes_without_x2)["chemistry"]

    assert {names[sample_id] for sample_id in found} == {"d3", "d4"}
    assert facet[-1] == {"value": None, "count": 2, "label": None}
