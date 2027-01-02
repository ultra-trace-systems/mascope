"""
Integration tests: ``deduplicate`` on the match compound and ion lists.

With ``show_target_collection`` a match is reached once per collection that
holds its target. ``deduplicate`` keeps one row of it, the one of the
collection whose type comes first in TARGETS > DIAGNOSTICS > CALIBRANTS. The
lists used to cut their page first and drop the repeats from that page alone,
so the total was one page's and a match could be on two pages.

Run against a real database, because the pick is a ``DISTINCT ON``.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, text

from mascope_backend.api.controllers.match.compounds.match_compounds_controller import (
    get_match_compounds,
)
from mascope_backend.api.controllers.match.ions.match_ions_controller import (
    get_match_ions,
)
from mascope_backend.db import (
    Dataset,
    IonizationMechanism,
    IonizationMode,
    MatchCompound,
    MatchIon,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    TargetIon,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


_NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)

#: The batch's collections by type, in the order of their ids: the reverse of
#: the priority, so the lowest id alone never picks the right one.
_TYPES = ["OTHER", "CALIBRANTS", "DIAGNOSTICS", "TARGETS", "TARGETS"]

#: The collections (positions in ``_TYPES``) each compound is in, and the one
#: it is shown with. They are written in this order, which puts the collection
#: to keep neither first nor last where there are three or more.
_MEMBERSHIP = [
    ([4, 1, 3, 0, 2], 3),
    ([0, 2, 1], 2),
    ([0, 1], 1),
]

#: Match scores per (compound, sample item): their order is neither the ids'
#: order nor its reverse.
_SCORES = {(0, 0): 0.5, (0, 1): 0.2, (1, 0): 0.9, (1, 1): 0.1, (2, 0): 0.3, (2, 1): 0.7}


def _ids(length: int, count: int) -> list[str]:
    """Ids that sort by their last character, in any collation."""
    prefix = gen_id(length - 1)
    return [f"{prefix}{n}" for n in range(count)]


@pytest_asyncio.fixture(scope="module", autouse=True)
async def sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


@pytest_asyncio.fixture(scope="module")
async def world(async_session_factory, test_users):
    """Three compounds of one ion each, matched in two samples of a batch."""
    workspace, dataset, batch = gen_id(), gen_id(), gen_id()
    mode, mechanism = gen_id(), gen_id()
    collections = _ids(16, len(_TYPES))
    compounds, ions = _ids(16, 3), _ids(16, 3)
    items, files = _ids(16, 2), _ids(16, 2)
    owner = test_users["owner"]

    async with async_session_factory() as session:

        async def write(*rows):
            for row in rows:
                session.add(row)
                await session.flush()

        await write(
            Workspace(
                workspace_id=workspace,
                workspace_name=f"Dedup WS {workspace}",
                workspace_description="Match list deduplication workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            ),
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=workspace,
                user_id=owner.id,
                workspace_role="owner",
                granted_at=_NOW,
                granted_by=owner.id,
            ),
            Dataset(
                dataset_id=dataset,
                workspace_id=workspace,
                dataset_name=f"Dedup DS {dataset}",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            ),
            SampleBatch(
                sample_batch_id=batch,
                dataset_id=dataset,
                sample_batch_name="Dedup Batch",
                sample_batch_utc_created=_NOW,
                polarity="+",
            ),
            IonizationMechanism(
                ionization_mechanism_id=mechanism,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"dedup {mechanism}",
            ),
            IonizationMode(
                ionization_mode_id=mode,
                ionization_mode_name="Dedup Mode",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[mechanism],
            ),
        )
        for item, file in zip(items, files, strict=True):
            await write(
                SampleFile(
                    sample_file_id=file,
                    filename=f"test-orbion_{file}.raw",
                    instrument="test-orbion",
                    datetime=_NOW.replace(tzinfo=None),
                    datetime_utc=_NOW,
                    length=60.0,
                    range={"min": 0, "max": 500},
                    polarity="+",
                ),
                SampleItem(
                    sample_item_id=item,
                    sample_batch_id=batch,
                    sample_file_id=file,
                    ionization_mode_id=mode,
                    sample_item_name="Dedup Item",
                    sample_item_type="ANALYSIS",
                    sample_item_attributes={},
                    polarity="+",
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=_NOW,
                ),
            )
        for collection, kind in zip(collections, _TYPES, strict=True):
            await write(
                TargetCollection(
                    target_collection_id=collection,
                    target_collection_name=f"Dedup {collection}",
                    target_collection_type=kind,
                    workspace_id=workspace,
                ),
                TargetCollectionInSampleBatch(
                    target_collection_id=collection, sample_batch_id=batch
                ),
            )
        for compound, ion, (members, _) in zip(
            compounds, ions, _MEMBERSHIP, strict=True
        ):
            await write(
                TargetCompound(
                    target_compound_id=compound,
                    target_compound_name=f"Dedup {compound}",
                    target_compound_formula="C6H12O6",
                ),
                *[
                    TargetCompoundInTargetCollection(
                        target_compound_id=compound,
                        target_collection_id=collections[member],
                    )
                    for member in members
                ],
                TargetIon(
                    target_ion_id=ion,
                    target_compound_id=compound,
                    ionization_mechanism_id=mechanism,
                    target_ion_formula="C6H13O6+",
                ),
            )
        for (n, m), score in _SCORES.items():
            values = {
                "sample_item_id": items[m],
                "match_score": score,
                "match_category": 1,
                "sample_peak_intensity_sum": 1.0,
            }
            await write(
                MatchCompound(
                    match_compound_id=gen_id(32),
                    target_compound_id=compounds[n],
                    **values,
                ),
                MatchIon(match_ion_id=gen_id(32), target_ion_id=ions[n], **values),
            )
        await session.commit()

    yield SimpleNamespace(
        batch=batch,
        targets={"target_compound_id": compounds, "target_ion_id": ions},
        items=items,
        collections=collections,
    )

    async with async_session_factory() as session:
        for statement in (
            delete(TargetCompound).where(
                TargetCompound.target_compound_id.in_(compounds)
            ),
            delete(TargetCollection).where(
                TargetCollection.target_collection_id.in_(collections)
            ),
            delete(Workspace).where(Workspace.workspace_id == workspace),
            delete(SampleFile).where(SampleFile.sample_file_id.in_(files)),
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == mode),
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id == mechanism
            ),
        ):
            await session.execute(statement)
        await session.commit()


LISTS = pytest.mark.parametrize(
    ("controller", "target"),
    [
        (get_match_compounds, "target_compound_id"),
        (get_match_ions, "target_ion_id"),
    ],
    ids=["compounds", "ions"],
)

SORTS = pytest.mark.parametrize(
    "sort",
    [
        {},
        {"sort": "match_score", "order": "asc"},
        {"sort": "match_score", "order": "desc"},
    ],
    ids=["unsorted", "ascending", "descending"],
)


def _expected(world, target: str, sort: dict) -> list[tuple]:
    """(target, sample item, collection) of each row, in the list's order."""
    keys = list(_SCORES)
    if sort:
        keys.sort(key=_SCORES.get, reverse=sort["order"] == "desc")
    return [
        (
            world.targets[target][n],
            world.items[m],
            world.collections[_MEMBERSHIP[n][1]],
        )
        for n, m in keys
    ]


def _rows(body: dict, target: str) -> list[tuple]:
    return [
        (row[target], row["sample_item_id"], row["target_collection_id"])
        for row in body["data"]
    ]


@pytest.mark.asyncio
@LISTS
@SORTS
async def test_unpaged_keeps_the_row_of_the_first_collection_type(
    world, controller, target, sort
):
    body = await controller(
        sample_batch_id=world.batch,
        show_target_collection=True,
        deduplicate=True,
        **sort,
    )
    assert _rows(body, target) == _expected(world, target, sort)
    assert body["results"] == len(_SCORES)
    kept = {row["target_collection_id"]: row for row in body["data"]}
    for collection, row in kept.items():
        assert row["target_collection_name"] == f"Dedup {collection}"
        assert (
            row["target_collection_type"]
            == (_TYPES[world.collections.index(collection)])
        )


@pytest.mark.asyncio
@LISTS
@SORTS
@pytest.mark.parametrize("limit", [1, 4])
async def test_pages_count_and_list_each_match_once(
    world, controller, target, sort, limit
):
    params = {
        "sample_batch_id": world.batch,
        "show_target_collection": True,
        "deduplicate": True,
        **sort,
    }
    unpaged = await controller(**params)

    paged = []
    for page in range(-(-len(_SCORES) // limit)):
        body = await controller(**params, page=page, limit=limit)
        assert body["results"] == len(_SCORES), page
        paged += body["data"]

    assert paged == unpaged["data"]
    assert len({(row[target], row["sample_item_id"]) for row in paged}) == len(paged)

    past_the_end = await controller(**params, page=len(_SCORES), limit=limit)
    assert (past_the_end["results"], past_the_end["data"]) == (len(_SCORES), [])


@pytest.mark.asyncio
@LISTS
async def test_deduplicate_without_the_collections_changes_nothing(
    world, controller, target
):
    """Nothing repeats a match then, and there is no collection to rank."""
    paging = {"sample_batch_id": world.batch, "page": 0, "limit": 4}
    plain = await controller(**paging)
    assert await controller(**paging, deduplicate=True) == plain
    assert plain["results"] == len(_SCORES)


@pytest.mark.asyncio
async def test_compounds_without_deduplicate_are_listed_once_per_collection(world):
    body = await get_match_compounds(
        sample_batch_id=world.batch, show_target_collection=True
    )
    per_sample = sum(len(members) for members, _ in _MEMBERSHIP)
    assert body["results"] == len(body["data"]) == per_sample * len(world.items)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "flags"),
    [
        ("/api/match/compounds", ["show_target_compound"]),
        (
            "/api/match/ions",
            ["show_target_compound", "show_target_ion", "show_ionization_mechanism"],
        ),
    ],
    ids=["compounds", "ions"],
)
async def test_the_route_answers_a_sorted_page_with_every_detail(
    owner_client, world, path, flags
):
    """The sorted list re-selects the added columns from a subquery: each is
    still there, and the rows serialize with their null columns."""
    response = await owner_client.get(
        path,
        params={
            "sample_batch_id": world.batch,
            "show_target_collection": True,
            "deduplicate": True,
            "sort": "match_score",
            "order": "desc",
            "page": 0,
            "limit": 1,
            **dict.fromkeys(flags, True),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["results"] == len(_SCORES)
    (row,) = body["data"]
    assert row["match_score"] == max(_SCORES.values())
    assert row["unit"] == "counts"
    assert row["target_compound_formula"] == "C6H12O6"
