"""
Integration tests: a batch built from a filter, its refresh preview, its
refresh, its exclusions and its recipe, through the routes and against a real
database (``docs/dev/sample_filters_and_metadata.md``, sections 4.3 and 5).

Each test gets a record of its own (``world``):

- ``inst``, an instrument workspace of which the person is a guest, holding
  the acquisition samples ``s1`` to ``s3`` of one instrument, each on a file
  of its own, the first two in mode ``x``, the third in mode ``y``;
- ``foreign``, another instrument's workspace the person is no member of,
  holding ``f1`` on the same instrument, which no filter of theirs reaches;
- ``own``, the person's own workspace, with an analysis dataset, the dataset
  a batch is built in, and an acquisition one, which is refused.

The filter every test builds from names the world's instrument, so what a
batch holds is exactly what is seeded. The routes run their background tasks
before the client's call returns.
"""

from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, text, update

from mascope_backend.api.controllers.sample.batches import sample_batches_controller
from mascope_backend.api.controllers.sample.batches.recipe import service
from mascope_backend.api.controllers.sample.batches.recipe.claim import recipe_claim
from mascope_backend.api.controllers.sample.batches.recipe.schema import (
    DEFAULT_CONFIRM_ABOVE,
)
from mascope_backend.api.controllers.sample.lib.origin_key import origin_key
from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.app.fast import fast
from mascope_backend.db import (
    Dataset,
    IonizationMode,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    User,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


FROM_FILTER = "/api/sample/batches/from-filter"
_START = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture(scope="module", autouse=True)
async def recipe_sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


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


class World:
    """The ids of one test's record, and helpers to grow and read it."""

    def __init__(self, factory, suffix: str):
        self.factory = factory
        self.suffix = suffix
        self.instrument = f"recipe-{suffix}"
        self.workspaces = {name: gen_id() for name in ("inst", "foreign", "own")}
        self.datasets = {
            name: gen_id() for name in ("inst", "foreign", "own", "own_acq")
        }
        self.batches = {name: gen_id() for name in ("inst", "foreign")}
        self.modes = {name: gen_id() for name in ("x", "x2", "y")}
        self.collection = gen_id()
        self.samples: dict[str, str] = {}
        self.files: dict[str, str] = {}
        self.users: dict[str, User] = {}

    @property
    def filter(self) -> dict:
        return {"v": 1, "instrument": [self.instrument]}

    async def acquire(
        self, name: str, *, minutes: int, mode: str = "x", where: str = "inst"
    ) -> str:
        """An acquisition sample on a file of its own; its id."""
        file_id, item_id = gen_id(), gen_id()
        start = _START + timedelta(minutes=minutes)
        async with self.factory() as session:
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"{self.instrument}-{name}_{file_id}.raw",
                    instrument=self.instrument,
                    instrument_type="orbi",
                    datetime=start.replace(tzinfo=None),
                    datetime_utc=start,
                    length=60.0,
                    range=[50.0, 500.0],
                    polarity="+",
                )
            )
            await session.flush()
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=self.batches[where],
                    sample_file_id=file_id,
                    sample_item_name=f"Recipe {name}",
                    sample_item_type="ACQUISITION",
                    sample_item_attributes={},
                    polarity="+",
                    ionization_mode_id=self.modes[mode],
                    tic=10.0,
                    t0=0.0,
                    t1=60.0,
                )
            )
            await session.commit()
        self.files[name], self.samples[name] = file_id, item_id
        return item_id

    def key(self, name: str) -> str:
        """The origin key of a seeded sample's part."""
        return origin_key(self.files[name], "+", 0.0, 60.0)

    async def copies(self, batch_id: str) -> list[SampleItem]:
        async with self.factory() as session:
            return list(
                await session.scalars(
                    select(SampleItem)
                    .where(SampleItem.sample_batch_id == batch_id)
                    .order_by(SampleItem.sample_item_name)
                )
            )

    async def held(self, batch_id: str) -> list[str]:
        """The names of the seeded samples the batch holds a copy of, sorted,
        once per copy."""
        names = {file_id: name for name, file_id in self.files.items()}
        return sorted(names[c.sample_file_id] for c in await self.copies(batch_id))

    async def batch(self, batch_id: str) -> SampleBatch:
        async with self.factory() as session:
            return await session.get(SampleBatch, batch_id)


@pytest_asyncio.fixture
async def world(async_session_factory, roles):
    world = World(async_session_factory, gen_id(6).lower())
    users = {
        "person": User(
            email=f"recipe-person-{world.suffix}@test.com",
            username=f"recipe_person_{world.suffix}",
            hashed_password="123456",
            is_active=True,
            is_verified=False,
            role_id=roles["guest"].role_id,
        ),
        "colleague": User(
            email=f"recipe-colleague-{world.suffix}@test.com",
            username=f"recipe_colleague_{world.suffix}",
            hashed_password="123456",
            is_active=True,
            is_verified=False,
            role_id=roles["guest"].role_id,
        ),
    }
    async with async_session_factory() as session:
        session.add_all(users.values())
        session.add_all(
            [
                Workspace(
                    workspace_id=world.workspaces["inst"],
                    workspace_name=f"Acquisitions recipe {world.suffix}",
                    is_system=True,
                ),
                Workspace(
                    workspace_id=world.workspaces["foreign"],
                    workspace_name=f"Acquisitions recipe foreign {world.suffix}",
                    is_system=True,
                ),
                Workspace(
                    workspace_id=world.workspaces["own"],
                    workspace_name=f"Recipe own {world.suffix}",
                ),
            ]
        )
        session.add_all(
            [
                IonizationMode(
                    ionization_mode_id=world.modes["x"],
                    ionization_mode_name=f"Recipe X {world.suffix}",
                    ionization_mode_polarity="+",
                    ionization_mechanism_ids=["recipe-x"],
                    is_active=False,
                ),
                # The next version of X: the same mode, edited.
                IonizationMode(
                    ionization_mode_id=world.modes["x2"],
                    ionization_mode_name=f"Recipe X {world.suffix}",
                    ionization_mode_polarity="+",
                    ionization_mechanism_ids=["recipe-x"],
                    version=2,
                    supersedes_id=world.modes["x"],
                ),
                IonizationMode(
                    ionization_mode_id=world.modes["y"],
                    ionization_mode_name=f"Recipe Y {world.suffix}",
                    ionization_mode_polarity="+",
                    ionization_mechanism_ids=["recipe-y"],
                ),
            ]
        )
        await session.flush()
        for workspace, role in (("inst", "guest"), ("own", "owner")):
            session.add(
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=world.workspaces[workspace],
                    user_id=users["person"].id,
                    workspace_role=role,
                )
            )
        # A guest of the person's workspace, and of nothing else.
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=world.workspaces["own"],
                user_id=users["colleague"].id,
                workspace_role="guest",
            )
        )
        for name, workspace, dataset_type in (
            ("inst", "inst", "ACQUISITION"),
            ("foreign", "foreign", "ACQUISITION"),
            ("own", "own", "ANALYSIS"),
            ("own_acq", "own", "ACQUISITION"),
        ):
            session.add(
                Dataset(
                    dataset_id=world.datasets[name],
                    workspace_id=world.workspaces[workspace],
                    dataset_name=f"Recipe {name} {world.suffix}",
                    dataset_type=dataset_type,
                )
            )
        await session.flush()
        session.add(
            TargetCollection(
                target_collection_id=world.collection,
                target_collection_name=f"Recipe collection {world.suffix}",
                workspace_id=world.workspaces["own"],
            )
        )
        for name in ("inst", "foreign"):
            session.add(
                SampleBatch(
                    sample_batch_id=world.batches[name],
                    dataset_id=world.datasets[name],
                    sample_batch_name=f"Recipe {name} acquisitions",
                    sample_batch_type="ACQUISITION",
                    polarity="+",
                )
            )
        await session.commit()
        for user in users.values():
            await session.refresh(user)
    world.users = users
    await world.acquire("s1", minutes=0)
    await world.acquire("s2", minutes=10)
    await world.acquire("s3", minutes=20, mode="y")
    await world.acquire("f1", minutes=5, where="foreign")
    yield world
    async with async_session_factory() as session:
        await session.execute(
            delete(TargetCollection).where(
                TargetCollection.target_collection_id == world.collection
            )
        )
        await session.execute(
            delete(Workspace).where(
                Workspace.workspace_id.in_(world.workspaces.values())
            )
        )
        await session.execute(
            delete(SampleFile).where(
                SampleFile.sample_file_id.in_(world.files.values())
            )
        )
        await session.execute(
            delete(IonizationMode).where(
                IonizationMode.ionization_mode_id.in_(world.modes.values())
            )
        )
        await session.execute(
            delete(User).where(User.id.in_([u.id for u in users.values()]))
        )
        await session.commit()


@pytest_asyncio.fixture
async def person(world):
    async with _client(world.users["person"]) as client:
        yield client


@pytest_asyncio.fixture
async def colleague(world):
    async with _client(world.users["colleague"]) as client:
        yield client


async def _build(client, world, sample_filter=None, **body) -> dict:
    response = await client.post(
        FROM_FILTER,
        json={
            "filter": sample_filter or world.filter,
            "dataset_id": world.datasets["own"],
            "sample_batch_name": f"From a filter {gen_id(4)}",
            **body,
        },
    )
    assert response.status_code == 202, response.text
    return response.json()


async def _preview(client, batch_id) -> dict:
    response = await client.get(f"/api/sample/batches/{batch_id}/refresh")
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _counts(client, dataset_id) -> dict[str, int]:
    """The dataset's recipe batches' new-sample counts, by batch id."""
    response = await client.get(
        "/api/sample/batches/refresh/counts", params={"dataset_id": dataset_id}
    )
    assert response.status_code == 200, response.text
    return {row["sample_batch_id"]: row["new"] for row in response.json()["data"]}


async def _refresh(client, batch_id, **body):
    return await client.post(f"/api/sample/batches/{batch_id}/refresh", json=body)


async def _delete(client, world, batch_id, name) -> None:
    copy = next(
        c for c in await world.copies(batch_id) if c.sample_file_id == world.files[name]
    )
    response = await client.delete(f"/api/sample/items/{copy.sample_item_id}")
    assert response.status_code == 200, response.text


# --- Building a batch ---------------------------------------------------------


@pytest.mark.asyncio
async def test_a_batch_built_from_a_filter_holds_what_it_selects(person, world):
    answer = await _build(person, world)
    batch_id = answer["data"]["sample_batch_id"]

    assert answer["count"] == 3
    # The foreign instrument's sample is outside the person's record
    assert await world.held(batch_id) == ["s1", "s2", "s3"]
    copies = await world.copies(batch_id)
    assert {c.sample_item_type for c in copies} == {"UNKNOWN"}
    assert {c.origin_key for c in copies} == {world.key(n) for n in ("s1", "s2", "s3")}

    batch = await world.batch(batch_id)
    assert batch.sample_batch_type == "ANALYSIS"
    assert batch.polarity == "+-"
    assert batch.dataset_id == world.datasets["own"]
    # The copies carry no matches: the batch is flagged for matching
    assert batch.status == "rematch"
    recipe = batch.source_filter
    assert recipe["filter"] == {"v": 1, "instrument": [world.instrument]}
    assert recipe["built_by"] == world.users["person"].id
    assert recipe["built_utc"] is not None
    assert recipe["refreshed_utc"] is None
    assert recipe["excluded"] == []


@pytest.mark.asyncio
async def test_the_batch_read_shows_its_recipe(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]

    read = await person.get(f"/api/sample/batches/{batch_id}")

    assert read.json()["data"]["source_filter"]["filter"] == world.filter


@pytest.mark.asyncio
async def test_a_selection_above_the_threshold_asks_first_and_makes_nothing(
    person, world
):
    name = f"Too many {gen_id(4)}"
    response = await person.post(
        FROM_FILTER,
        json={
            "filter": world.filter,
            "dataset_id": world.datasets["own"],
            "sample_batch_name": name,
            "confirm_above": 2,
        },
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "confirmation_required"
    assert detail["count"] == 3
    assert detail["confirm_above"] == 2
    async with world.factory() as session:
        made = await session.scalars(
            select(SampleBatch).where(SampleBatch.sample_batch_name == name)
        )
        assert made.all() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm_above", [3, None])
async def test_a_confirmed_selection_is_built(person, world, confirm_above):
    answer = await _build(person, world, confirm_above=confirm_above)

    assert await world.held(answer["data"]["sample_batch_id"]) == ["s1", "s2", "s3"]


@pytest.mark.asyncio
async def test_the_default_threshold_is_the_sdk_loaders(person, world):
    assert DEFAULT_CONFIRM_ABOVE == 100
    for minute in range(DEFAULT_CONFIRM_ABOVE - 2):
        await world.acquire(f"extra{minute}", minutes=30 + minute)
    # 101 samples now
    response = await person.post(
        FROM_FILTER,
        json={
            "filter": world.filter,
            "dataset_id": world.datasets["own"],
            "sample_batch_name": "Default threshold",
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"]["count"] == DEFAULT_CONFIRM_ABOVE + 1


@pytest.mark.asyncio
async def test_an_acquisition_dataset_is_refused(person, world):
    response = await person.post(
        FROM_FILTER,
        json={
            "filter": world.filter,
            "dataset_id": world.datasets["own_acq"],
            "sample_batch_name": "In an acquisition dataset",
        },
    )

    assert response.status_code == 422
    async with world.factory() as session:
        made = await session.scalars(
            select(SampleBatch).where(
                SampleBatch.dataset_id == world.datasets["own_acq"]
            )
        )
        assert made.all() == []


@pytest.mark.asyncio
async def test_a_dataset_the_person_only_reads_is_refused(colleague, world):
    response = await colleague.post(
        FROM_FILTER,
        json={
            "filter": world.filter,
            "dataset_id": world.datasets["own"],
            "sample_batch_name": "By a guest",
        },
    )

    assert response.status_code == 403


# --- The refresh --------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_refresh_with_nothing_new_appends_nothing(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]

    preview = await _preview(person, batch_id)
    assert preview["new"]["count"] == 0
    assert preview["new"]["samples"] == []
    assert preview["excluded"]["count"] == 0

    response = await _refresh(person, batch_id)
    assert response.status_code == 202, response.text
    assert await world.held(batch_id) == ["s1", "s2", "s3"]
    # The refresh is recorded
    assert (await world.batch(batch_id)).source_filter["refreshed_utc"] is not None


@pytest.mark.asyncio
async def test_a_sample_that_arrives_is_previewed_and_appended_once(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)
    await world.acquire("s5", minutes=50)

    preview = await _preview(person, batch_id)
    assert preview["new"]["count"] == 2
    assert [s["sample_item_id"] for s in preview["new"]["samples"]] == [
        world.samples["s4"],
        world.samples["s5"],
    ]
    assert preview["new"]["samples"][0]["origin_key"] == world.key("s4")
    # The span of the new samples' starts
    assert preview["new"]["datetime_utc_from"].startswith("2026-06-01T12:40:00")
    assert preview["new"]["datetime_utc_to"].startswith("2026-06-01T12:50:00")

    assert (await _refresh(person, batch_id)).status_code == 202
    assert await world.held(batch_id) == ["s1", "s2", "s3", "s4", "s5"]

    # Again: nothing is copied twice
    assert (await _preview(person, batch_id))["new"]["count"] == 0
    assert (await _refresh(person, batch_id)).status_code == 202
    assert await world.held(batch_id) == ["s1", "s2", "s3", "s4", "s5"]


@pytest.mark.asyncio
async def test_a_reprocessed_sample_is_not_appended_again(person, world):
    """Re-processing recreates a file's acquisition samples under new ids;
    their origin key is the same, so the batch already holds them."""
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == world.samples["s1"])
            .values(sample_item_id=gen_id())
        )
        await session.commit()

    assert (await _preview(person, batch_id))["new"]["count"] == 0
    assert (await _refresh(person, batch_id)).status_code == 202
    assert await world.held(batch_id) == ["s1", "s2", "s3"]


@pytest.mark.asyncio
async def test_a_refresh_reads_the_record_of_the_person_asking(person, world):
    """The foreign instrument's sample matches the filter but is outside the
    person's record: no refresh of theirs brings it in."""
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]

    preview = await _preview(person, batch_id)
    assert preview["new"]["count"] == 0
    assert (await _refresh(person, batch_id)).status_code == 202
    assert "f1" not in await world.held(batch_id)


@pytest.mark.asyncio
async def test_a_refresh_flags_the_batch_for_matching(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            update(SampleBatch)
            .where(SampleBatch.sample_batch_id == batch_id)
            .values(status="ready")
        )
        await session.commit()
    await world.acquire("s4", minutes=40)

    assert (await _refresh(person, batch_id)).status_code == 202

    assert (await world.batch(batch_id)).status == "rematch"


@pytest.mark.asyncio
async def test_a_refresh_changes_no_copy(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    before = {
        c.sample_item_id: (c.sample_item_name, c.ionization_mode_id, c.t0, c.t1)
        for c in await world.copies(batch_id)
    }
    async with world.factory() as session:
        # The acquisition record moves under the copies
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == world.samples["s1"])
            .values(ionization_mode_id=world.modes["y"])
        )
        await session.commit()
    await world.acquire("s4", minutes=40)

    assert (await _refresh(person, batch_id)).status_code == 202

    after = {
        c.sample_item_id: (c.sample_item_name, c.ionization_mode_id, c.t0, c.t1)
        for c in await world.copies(batch_id)
    }
    assert {k: after[k] for k in before} == before
    assert len(after) == 4


@pytest.mark.asyncio
async def test_a_batch_without_a_recipe_has_nothing_to_refresh(person, world):
    created = await person.post(
        "/api/sample/batches",
        json={
            "dataset_id": world.datasets["own"],
            "sample_batch_name": "By hand",
            "target_collection_ids": [],
        },
    )
    batch_id = created.json()["data"]["sample_batch_id"]
    assert created.json()["data"]["source_filter"] is None

    preview = await person.get(f"/api/sample/batches/{batch_id}/refresh")
    assert preview.status_code == 409
    assert preview.json()["detail"]["code"] == "no_recipe"
    refresh = await _refresh(person, batch_id)
    assert refresh.status_code == 409
    assert refresh.json()["detail"]["code"] == "no_recipe"

    # A copy into it and out of it leaves it a batch as it always was
    copied = await person.post(
        "/api/sample/items/copy",
        json={"sample_item_ids": [world.samples["s1"]], "sample_batch_id": batch_id},
    )
    assert copied.status_code == 202, copied.text
    await _delete(person, world, batch_id, "s1")
    assert (await world.batch(batch_id)).source_filter is None


@pytest.mark.asyncio
async def test_a_refresh_while_another_append_runs_is_refused(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)

    async with recipe_claim(batch_id) as claimed:
        assert claimed
        response = await _refresh(person, batch_id)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "append_running"
    assert "s4" not in await world.held(batch_id)


@pytest.mark.asyncio
async def test_a_guest_previews_and_cannot_refresh(person, colleague, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)

    # The guest reads no instrument: the recipe selects nothing for them
    preview = await _preview(colleague, batch_id)
    assert preview["new"]["count"] == 0
    assert (await _refresh(colleague, batch_id)).status_code == 403
    assert "s4" not in await world.held(batch_id)


@pytest.mark.asyncio
async def test_a_locked_batch_is_not_refreshed(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)
    async with world.factory() as session:
        await session.execute(
            update(SampleBatch)
            .where(SampleBatch.sample_batch_id == batch_id)
            .values(locked=1)
        )
        await session.commit()

    assert (await _refresh(person, batch_id)).status_code == 403
    assert "s4" not in await world.held(batch_id)


# --- Exclusions ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_deleted_copy_is_excluded_and_offered_back(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]

    await _delete(person, world, batch_id, "s2")

    assert (await world.batch(batch_id)).source_filter["excluded"] == [world.key("s2")]
    preview = await _preview(person, batch_id)
    assert preview["new"]["count"] == 0
    assert preview["excluded"]["count"] == 1
    assert preview["excluded"]["samples"][0]["origin_key"] == world.key("s2")
    # A refresh does not bring it back
    assert (await _refresh(person, batch_id)).status_code == 202
    assert await world.held(batch_id) == ["s1", "s3"]

    # Re-included, it is appended and leaves the list
    response = await _refresh(person, batch_id, re_include=[world.key("s2")])
    assert response.status_code == 202, response.text
    assert await world.held(batch_id) == ["s1", "s2", "s3"]
    assert (await world.batch(batch_id)).source_filter["excluded"] == []


@pytest.mark.asyncio
async def test_copies_deleted_together_are_all_excluded(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    ids = [
        c.sample_item_id
        for c in await world.copies(batch_id)
        if c.sample_file_id in (world.files["s1"], world.files["s3"])
    ]

    response = await person.post(
        "/api/sample/items/delete", json={"sample_item_ids": ids}
    )

    assert response.status_code == 200, response.text
    assert (await world.batch(batch_id)).source_filter["excluded"] == sorted(
        [world.key("s1"), world.key("s3")]
    )


@pytest.mark.asyncio
async def test_a_copy_moved_out_is_excluded(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    other = (await _build(person, world, {"v": 1, "polarity": ["-"]}))["data"]
    copy = next(
        c for c in await world.copies(batch_id) if c.sample_file_id == world.files["s1"]
    )

    moved = await person.post(
        "/api/sample/items/move",
        json={
            "sample_item_ids": [copy.sample_item_id],
            "sample_batch_id": other["sample_batch_id"],
        },
    )

    assert moved.status_code == 202, moved.text
    assert (await world.batch(batch_id)).source_filter["excluded"] == [world.key("s1")]
    assert (await _preview(person, batch_id))["new"]["count"] == 0


@pytest.mark.asyncio
async def test_a_key_not_excluded_cannot_be_re_included(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)

    response = await _refresh(person, batch_id, re_include=[world.key("s1")])

    assert response.status_code == 422
    assert response.json()["detail"]["not_excluded"] == [world.key("s1")]
    assert "s4" not in await world.held(batch_id)


# --- Corrected chemistry -----------------------------------------------------


@pytest.mark.asyncio
async def test_a_copy_whose_chemistry_was_corrected_is_listed(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        # s1's file is bound to another mode, and its acquisition sample is
        # recreated under it, as re-processing does
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == world.samples["s1"])
            .values(sample_item_id=gen_id(), ionization_mode_id=world.modes["y"])
        )
        await session.commit()

    changed = (await _preview(person, batch_id))["changed"]

    copy = next(
        c for c in await world.copies(batch_id) if c.sample_file_id == world.files["s1"]
    )
    assert [entry["sample_item_id"] for entry in changed] == [copy.sample_item_id]
    entry = changed[0]
    assert entry["origin_key"] == world.key("s1")
    assert entry["ionization_mode_id"] == world.modes["x"]
    assert entry["acquisition_ionization_mode_id"] == world.modes["y"]
    assert entry["ionization_mode_name"] == f"Recipe X {world.suffix}"
    assert entry["acquisition_ionization_mode_name"] == f"Recipe Y {world.suffix}"


@pytest.mark.asyncio
async def test_a_new_version_of_the_same_mode_is_no_corrected_chemistry(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == world.samples["s1"])
            .values(ionization_mode_id=world.modes["x2"])
        )
        await session.commit()

    assert (await _preview(person, batch_id))["changed"] == []


@pytest.mark.asyncio
async def test_a_copy_whose_part_is_gone_is_not_listed(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_item_id == world.samples["s1"])
        )
        await session.commit()

    assert (await _preview(person, batch_id))["changed"] == []


# --- The recipe ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_edited_recipe_changes_what_the_next_refresh_adds(person, world):
    narrow = {**world.filter, "chemistry": ["recipe-x"]}
    batch_id = (await _build(person, world, narrow))["data"]["sample_batch_id"]
    assert await world.held(batch_id) == ["s1", "s2"]
    await _delete(person, world, batch_id, "s1")

    edited = await person.put(
        f"/api/sample/batches/{batch_id}/recipe",
        json={"filter": {**world.filter, "chemistry": ["recipe-y"]}},
    )
    assert edited.status_code == 200, edited.text
    recipe = edited.json()["data"]
    assert recipe["filter"]["chemistry"] == ["recipe-y"]
    assert recipe["edited_by"] == world.users["person"].id
    # The exclusions and the history stay
    assert recipe["excluded"] == [world.key("s1")]
    assert recipe["built_by"] == world.users["person"].id

    # Nothing is removed; the new filter's samples are added
    assert await world.held(batch_id) == ["s2"]
    assert (await _refresh(person, batch_id)).status_code == 202
    assert await world.held(batch_id) == ["s2", "s3"]


@pytest.mark.asyncio
async def test_a_batch_built_by_hand_can_be_given_a_recipe(person, world):
    created = await person.post(
        "/api/sample/batches",
        json={
            "dataset_id": world.datasets["own"],
            "sample_batch_name": "Recipe later",
            "target_collection_ids": [],
        },
    )
    batch_id = created.json()["data"]["sample_batch_id"]
    copied = await person.post(
        "/api/sample/items/copy",
        json={"sample_item_ids": [world.samples["s1"]], "sample_batch_id": batch_id},
    )
    assert copied.status_code == 202

    given = await person.put(
        f"/api/sample/batches/{batch_id}/recipe", json={"filter": world.filter}
    )

    assert given.status_code == 200, given.text
    assert given.json()["data"]["built_by"] == world.users["person"].id
    assert given.json()["data"]["edited_by"] is None
    # The copy made by hand is held: its key is its part's
    assert (await _preview(person, batch_id))["new"]["count"] == 2
    assert (await _refresh(person, batch_id)).status_code == 202
    assert await world.held(batch_id) == ["s1", "s2", "s3"]


@pytest.mark.asyncio
async def test_a_recipe_it_cannot_read_is_refused_until_edited(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        batch = await session.get(SampleBatch, batch_id)
        batch.source_filter = {**batch.source_filter, "filter": {"v": 2}}
        await session.commit()

    preview = await person.get(f"/api/sample/batches/{batch_id}/refresh")
    assert preview.status_code == 409
    assert preview.json()["detail"]["code"] == "recipe_unreadable"

    edited = await person.put(
        f"/api/sample/batches/{batch_id}/recipe", json={"filter": world.filter}
    )
    assert edited.status_code == 200, edited.text
    assert (await _preview(person, batch_id))["new"]["count"] == 0


@pytest.mark.asyncio
async def test_an_acquisition_batch_gets_no_recipe(person, world):
    batch_id = gen_id()
    async with world.factory() as session:
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=world.datasets["own_acq"],
                sample_batch_name="Recipe own acquisitions",
                sample_batch_type="ACQUISITION",
                polarity="+",
                locked=0,
            )
        )
        await session.commit()

    response = await person.put(
        f"/api/sample/batches/{batch_id}/recipe", json={"filter": world.filter}
    )

    assert response.status_code == 422
    assert (await world.batch(batch_id)).source_filter is None


@pytest.mark.asyncio
async def test_a_guest_cannot_edit_the_recipe(person, colleague, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]

    response = await colleague.put(
        f"/api/sample/batches/{batch_id}/recipe",
        json={"filter": {"v": 1, "polarity": ["-"]}},
    )

    assert response.status_code == 403
    assert (await world.batch(batch_id)).source_filter["filter"] == world.filter


# --- More of the same, line by line ---------------------------------------------


@pytest.mark.asyncio
async def test_a_batch_is_built_with_its_collections(person, world):
    answer = await _build(person, world, target_collection_ids=[world.collection])

    async with world.factory() as session:
        attached = await session.scalars(
            select(TargetCollectionInSampleBatch.target_collection_id).where(
                TargetCollectionInSampleBatch.sample_batch_id
                == answer["data"]["sample_batch_id"]
            )
        )
        assert attached.all() == [world.collection]


@pytest.mark.asyncio
async def test_a_locked_dataset_gets_no_batch(person, world):
    async with world.factory() as session:
        await session.execute(
            update(Dataset)
            .where(Dataset.dataset_id == world.datasets["own"])
            .values(locked=1)
        )
        await session.commit()

    response = await person.post(
        FROM_FILTER,
        json={
            "filter": world.filter,
            "dataset_id": world.datasets["own"],
            "sample_batch_name": "In a locked dataset",
        },
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_the_recipe_of_a_locked_batch_is_not_edited(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            update(SampleBatch)
            .where(SampleBatch.sample_batch_id == batch_id)
            .values(locked=1)
        )
        await session.commit()

    response = await person.put(
        f"/api/sample/batches/{batch_id}/recipe",
        json={"filter": {"v": 1, "polarity": ["-"]}},
    )

    assert response.status_code == 403
    assert (await world.batch(batch_id)).source_filter["filter"] == world.filter


@pytest.mark.asyncio
async def test_a_preview_lists_the_first_samples_and_counts_them_all(
    person, world, monkeypatch
):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    for name, minutes in (("s4", 40), ("s5", 50), ("s6", 60)):
        await world.acquire(name, minutes=minutes)
    monkeypatch.setattr(service, "MAX_LISTED", 2)

    new = (await _preview(person, batch_id))["new"]

    assert new["count"] == 3
    assert [s["sample_item_id"] for s in new["samples"]] == [
        world.samples["s4"],
        world.samples["s5"],
    ]
    assert new["datetime_utc_to"].startswith("2026-06-01T13:00:00")


@pytest.mark.asyncio
async def test_a_part_held_again_is_not_offered_back(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await _delete(person, world, batch_id, "s2")
    copied = await person.post(
        "/api/sample/items/copy",
        json={"sample_item_ids": [world.samples["s2"]], "sample_batch_id": batch_id},
    )
    assert copied.status_code == 202

    preview = await _preview(person, batch_id)

    assert preview["excluded"]["count"] == 0
    assert preview["new"]["count"] == 0


@pytest.mark.asyncio
async def test_a_deleted_item_without_a_key_excludes_nothing(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            update(SampleItem)
            .where(
                SampleItem.sample_batch_id == batch_id,
                SampleItem.sample_file_id == world.files["s1"],
            )
            .values(origin_key=None)
        )
        await session.commit()

    await _delete(person, world, batch_id, "s1")

    assert (await world.batch(batch_id)).source_filter["excluded"] == []


@pytest.mark.asyncio
async def test_the_changed_copies_are_those_of_the_record_the_reader_reads(
    person, colleague, world
):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == world.samples["s1"])
            .values(ionization_mode_id=world.modes["y"])
        )
        await session.commit()

    assert len((await _preview(person, batch_id))["changed"]) == 1
    # The colleague reads no instrument: nothing says what the copy should read
    assert (await _preview(colleague, batch_id))["changed"] == []


@pytest.mark.asyncio
async def test_an_append_refuses_while_another_holds_the_claim(person, world):
    """The append checks the claim itself: the route's check is only a
    courtesy, and a second append queued behind it must not copy again."""
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)

    async with recipe_claim(batch_id) as claimed:
        assert claimed
        with pytest.raises(ApiException) as refused:
            await service.append_from_recipe.__wrapped__(
                sample_batch_id=batch_id, user_id=world.users["person"].id
            )

    assert refused.value.status_code == 409
    assert "s4" not in await world.held(batch_id)


@pytest.mark.asyncio
async def test_an_append_refuses_a_key_not_excluded(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)

    with pytest.raises(ApiException) as refused:
        await service.append_from_recipe.__wrapped__(
            sample_batch_id=batch_id,
            user_id=world.users["person"].id,
            re_include=[world.key("s1")],
        )

    assert refused.value.status_code == 422
    assert "s4" not in await world.held(batch_id)


@pytest.mark.asyncio
async def test_two_samples_of_one_part_are_copied_once(person, world):
    """A part the record holds twice (a file's acquisition samples in two
    batches of its workspace) is one sample to copy."""
    async with world.factory() as session:
        twin = gen_id()
        session.add(
            SampleBatch(
                sample_batch_id=twin,
                dataset_id=world.datasets["inst"],
                sample_batch_name="Recipe twin acquisitions",
                sample_batch_type="ACQUISITION",
                polarity="+",
            )
        )
        await session.flush()
        session.add(
            SampleItem(
                sample_item_id=gen_id(),
                sample_batch_id=twin,
                sample_file_id=world.files["s1"],
                sample_item_name="Recipe s1 twin",
                sample_item_type="ACQUISITION",
                sample_item_attributes={},
                polarity="+",
                ionization_mode_id=world.modes["x"],
                tic=10.0,
                t0=0.0,
                t1=60.0,
            )
        )
        await session.commit()

    answer = await _build(person, world)

    assert answer["count"] == 3
    assert await world.held(answer["data"]["sample_batch_id"]) == ["s1", "s2", "s3"]


@pytest.mark.asyncio
async def test_two_batches_built_from_one_filter_each_hold_it_all(person, world):
    first = (await _build(person, world))["data"]["sample_batch_id"]
    second = (await _build(person, world))["data"]["sample_batch_id"]

    assert await world.held(first) == ["s1", "s2", "s3"]
    assert await world.held(second) == ["s1", "s2", "s3"]


@pytest.mark.asyncio
async def test_exclusions_add_up_over_deletes(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]

    await _delete(person, world, batch_id, "s3")
    await _delete(person, world, batch_id, "s1")

    assert (await world.batch(batch_id)).source_filter["excluded"] == sorted(
        [world.key("s1"), world.key("s3")]
    )


# --- Copying a whole batch ------------------------------------------------------


async def _copy_batch(client, world, batch_id) -> str:
    """Copy the whole batch into the same dataset; the copy's id."""
    name = f"A copy {gen_id(6)}"
    response = await client.post(
        f"/api/sample/batches/{batch_id}/copy",
        json={
            "dataset_id": world.datasets["own"],
            "sample_batch_name": name,
            "sample_batch_description": "",
        },
    )
    assert response.status_code == 202, response.text
    async with world.factory() as session:
        return (
            await session.scalars(
                select(SampleBatch.sample_batch_id).where(
                    SampleBatch.sample_batch_name == name
                )
            )
        ).one()


@pytest.mark.asyncio
async def test_a_copied_batch_refreshes_and_keeps_the_removals(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await _delete(person, world, batch_id, "s2")

    copy_id = await _copy_batch(person, world, batch_id)

    assert await world.held(copy_id) == ["s1", "s3"]
    preview = await _preview(person, copy_id)
    assert preview["new"]["count"] == 0
    assert [s["origin_key"] for s in preview["excluded"]["samples"]] == [
        world.key("s2")
    ]

    # A sample removed from the copy stays out of the copy, and of it alone
    await _delete(person, world, copy_id, "s1")
    preview = await _preview(person, copy_id)
    assert preview["new"]["count"] == 0
    assert {s["origin_key"] for s in preview["excluded"]["samples"]} == {
        world.key("s1"),
        world.key("s2"),
    }
    assert (await world.batch(batch_id)).source_filter["excluded"] == [world.key("s2")]

    # What arrives after is all a refresh of the copy adds
    await world.acquire("s4", minutes=40)
    assert (await _refresh(person, copy_id)).status_code == 202
    assert await world.held(copy_id) == ["s3", "s4"]
    assert await world.held(batch_id) == ["s1", "s3"]


@pytest.mark.asyncio
async def test_a_copied_recipe_is_built_now_by_the_person_copying(
    person, colleague, world
):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    assert (await _refresh(person, batch_id)).status_code == 202
    edited = await person.put(
        f"/api/sample/batches/{batch_id}/recipe", json={"filter": world.filter}
    )
    assert edited.status_code == 200, edited.text
    async with world.factory() as session:
        await session.execute(
            update(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == world.workspaces["own"],
                WorkspaceMember.user_id == world.users["colleague"].id,
            )
            .values(workspace_role="editor")
        )
        await session.commit()
    before = datetime.now(timezone.utc)

    copy_id = await _copy_batch(colleague, world, batch_id)

    original = (await world.batch(batch_id)).source_filter
    recipe = (await world.batch(copy_id)).source_filter
    assert original["built_by"] == original["edited_by"] == world.users["person"].id
    assert original["refreshed_utc"] is not None
    assert recipe["built_by"] == world.users["colleague"].id
    assert before <= datetime.fromisoformat(recipe["built_utc"])
    assert recipe["edited_by"] is None
    assert recipe["edited_utc"] is None
    for kept in ("filter", "excluded", "refreshed_utc"):
        assert recipe[kept] == original[kept]


@pytest.mark.asyncio
async def test_a_copy_of_a_batch_built_by_hand_has_no_recipe(person, world):
    created = await person.post(
        "/api/sample/batches",
        json={
            "dataset_id": world.datasets["own"],
            "sample_batch_name": "By hand",
            "target_collection_ids": [],
        },
    )
    batch_id = created.json()["data"]["sample_batch_id"]
    copied = await person.post(
        "/api/sample/items/copy",
        json={"sample_item_ids": [world.samples["s1"]], "sample_batch_id": batch_id},
    )
    assert copied.status_code == 202, copied.text

    copy_id = await _copy_batch(person, world, batch_id)

    assert await world.held(copy_id) == ["s1"]
    assert (await world.batch(copy_id)).source_filter is None


@pytest.mark.asyncio
async def test_a_recipe_it_cannot_read_is_copied_as_stored(person, world):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        batch = await session.get(SampleBatch, batch_id)
        batch.source_filter = {**batch.source_filter, "filter": {"v": 2}}
        await session.commit()

    copy_id = await _copy_batch(person, world, batch_id)

    assert await world.held(copy_id) == ["s1", "s2", "s3"]
    assert (await world.batch(copy_id)).source_filter["filter"] == {"v": 2}


@pytest.mark.asyncio
async def test_a_refresh_waits_for_the_copy_of_the_batch(person, world, monkeypatch):
    """The new batch has its recipe before its samples: a refresh in between
    would append them a second time."""
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    copy_items = sample_batches_controller.copy_sample_items
    refused = []

    async def refreshed_meanwhile(**kwargs):
        refused.append(await _refresh(person, kwargs["sample_batch_id"]))
        return await copy_items(**kwargs)

    monkeypatch.setattr(
        sample_batches_controller, "copy_sample_items", refreshed_meanwhile
    )

    copy_id = await _copy_batch(person, world, batch_id)

    assert [r.status_code for r in refused] == [409]
    assert refused[0].json()["detail"]["code"] == "append_running"
    assert await world.held(copy_id) == ["s1", "s2", "s3"]


@pytest.mark.asyncio
async def test_a_copy_ends_with_the_batchs_whole_record(person, world, monkeypatch):
    """A batch being copied into has no count of new samples, so the event that
    asks for it again comes once the claim is released, as after a refresh."""
    own = world.datasets["own"]
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)
    copy_items = sample_batches_controller.copy_sample_items
    during, sent = [], []

    async def counted_meanwhile(**kwargs):
        during.append(await _counts(person, own))
        result = await copy_items(**kwargs)
        # What the batch reads as once its samples are in, not as it was made
        async with world.factory() as session:
            await session.execute(
                update(SampleBatch)
                .where(SampleBatch.sample_batch_id == kwargs["sample_batch_id"])
                .values(status="recalibrate")
            )
            await session.commit()
        return result

    async def updated(**event):
        sent.append((event, await _counts(person, own)))

    monkeypatch.setattr(
        sample_batches_controller, "copy_sample_items", counted_meanwhile
    )
    monkeypatch.setattr(sample_batches_controller, "emit_record_updated", updated)

    copy_id = await _copy_batch(person, world, batch_id)

    assert during == [{batch_id: 1}]
    [(event, counts)] = sent
    assert counts == {batch_id: 1, copy_id: 1}
    assert (event["record_type"], event["record_id"]) == ("batch", copy_id)
    assert event["room"] == own
    assert event.get("changed_fields") is None
    assert event["record"]["status"] == "recalibrate"
    assert event["record"]["source_filter"]["filter"] == world.filter


@pytest.mark.asyncio
async def test_a_copy_deleted_meanwhile_ends_without_an_event(
    person, world, monkeypatch
):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    sent = []

    async def deleted_meanwhile(**kwargs):
        async with world.factory() as session:
            await session.delete(
                await session.get(SampleBatch, kwargs["sample_batch_id"])
            )
            await session.commit()

    async def updated(**event):
        sent.append(event)

    monkeypatch.setattr(
        sample_batches_controller, "copy_sample_items", deleted_meanwhile
    )
    monkeypatch.setattr(sample_batches_controller, "emit_record_updated", updated)

    await sample_batches_controller.copy_sample_batch.__wrapped__(
        sample_batch_id=batch_id,
        dataset_id=world.datasets["own"],
        sample_batch_name="Gone",
        sample_batch_description="",
        user_id=world.users["person"].id,
    )

    assert sent == []


@pytest.mark.asyncio
async def test_a_copy_adds_nothing_to_a_batch_a_refresh_is_filling(
    person, world, monkeypatch
):
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    create = sample_batches_controller.create_sample_batch

    async with AsyncExitStack() as held:

        async def claimed_at_once(**kwargs):
            created = await create(**kwargs)
            assert await held.enter_async_context(
                recipe_claim(created["data"]["sample_batch_id"])
            )
            return created

        monkeypatch.setattr(
            sample_batches_controller, "create_sample_batch", claimed_at_once
        )
        with pytest.raises(ApiException) as refused:
            await sample_batches_controller.copy_sample_batch.__wrapped__(
                sample_batch_id=batch_id,
                dataset_id=world.datasets["own"],
                sample_batch_name="Claimed",
                sample_batch_description="",
                user_id=world.users["person"].id,
            )

    assert refused.value.status_code == 409
    assert await world.held(refused.value.tech_message["sample_batch_id"]) == []


# --- The count of new samples -------------------------------------------------


@pytest.mark.asyncio
async def test_the_count_is_the_previews_for_each_batch_with_a_recipe(person, world):
    own = world.datasets["own"]
    everything = (await _build(person, world))["data"]["sample_batch_id"]
    first_half_hour = (
        await _build(
            person,
            world,
            {**world.filter, "datetime_utc": {"to": "2026-06-01T12:30:00Z"}},
        )
    )["data"]["sample_batch_id"]
    by_hand = await person.post(
        "/api/sample/batches",
        json={
            "dataset_id": own,
            "sample_batch_name": "By hand",
            "sample_batch_type": "ANALYSIS",
            "polarity": "+-",
            "target_collection_ids": [],
        },
    )
    assert by_hand.status_code == 201, by_hand.text
    # A recipe batch of another dataset is not this dataset's
    async with world.factory() as session:
        session.add(
            SampleBatch(
                sample_batch_id=gen_id(),
                dataset_id=world.datasets["own_acq"],
                sample_batch_name="Elsewhere",
                sample_batch_type="ANALYSIS",
                polarity="+-",
                source_filter={"filter": world.filter},
            )
        )
        await session.commit()
    assert await _counts(person, own) == {everything: 0, first_half_hour: 0}

    # An exclusion is not new, and two arrivals are, to the batch whose filter
    # selects them
    await _delete(person, world, everything, "s2")
    await world.acquire("s4", minutes=40)
    await world.acquire("s5", minutes=50)

    counts = await _counts(person, own)
    assert counts == {everything: 2, first_half_hour: 0}
    for batch_id, count in counts.items():
        assert (await _preview(person, batch_id))["new"]["count"] == count

    assert (await _refresh(person, everything)).status_code == 202
    assert await _counts(person, own) == {everything: 0, first_half_hour: 0}


@pytest.mark.asyncio
async def test_the_count_reads_the_record_of_the_person_asking(
    person, colleague, world
):
    """The colleague reads the batch and no instrument: nothing is new to them."""
    batch_id = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)
    await world.acquire("f2", minutes=45, where="foreign")

    assert await _counts(person, world.datasets["own"]) == {batch_id: 1}
    assert await _counts(colleague, world.datasets["own"]) == {batch_id: 0}
    assert (await _preview(colleague, batch_id))["new"]["count"] == 0


@pytest.mark.asyncio
async def test_a_dataset_the_person_cannot_read_is_not_counted(colleague, world):
    response = await colleague.get(
        "/api/sample/batches/refresh/counts",
        params={"dataset_id": world.datasets["inst"]},
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_a_batch_being_added_to_is_left_out_of_the_count(person, world):
    own = world.datasets["own"]
    filling = (await _build(person, world))["data"]["sample_batch_id"]
    other = (await _build(person, world))["data"]["sample_batch_id"]
    await world.acquire("s4", minutes=40)

    async with recipe_claim(filling) as claimed:
        assert claimed
        assert await _counts(person, own) == {other: 1}

    assert await _counts(person, own) == {filling: 1, other: 1}


@pytest.mark.asyncio
async def test_a_recipe_that_cannot_be_read_is_left_out_of_the_count(person, world):
    own = world.datasets["own"]
    unreadable = (await _build(person, world))["data"]["sample_batch_id"]
    other = (await _build(person, world))["data"]["sample_batch_id"]
    async with world.factory() as session:
        await session.execute(
            update(SampleBatch)
            .where(SampleBatch.sample_batch_id == unreadable)
            .values(source_filter={"filter": {"v": 99}})
        )
        await session.commit()

    assert await _counts(person, own) == {other: 0}
