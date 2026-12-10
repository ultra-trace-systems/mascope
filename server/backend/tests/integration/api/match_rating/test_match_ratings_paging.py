"""
Integration tests: paging ``GET /api/match_ratings``.

A rating is 0, 1 or 2, so most ratings tie on ``sort=rating``, and Postgres
promises no order among equal rows from one query to the next: ordered by
that column alone, one page could repeat a rating another page listed and
leave a third out. The id breaks the ties, in the sort's own direction, and
orders a request that names no sort.

The total was also counted on the ordered statement passed bare to
``select_from``, which SQLAlchemy deprecates; the count now reads a subquery
of the filtered, unordered statement.

Run against the real route and a real database, because the order is
Postgres'.
"""

import warnings
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.exc import SADeprecationWarning

from mascope_backend.db import (
    Dataset,
    IonizationMechanism,
    IonizationMode,
    MatchRating,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCompound,
    TargetIon,
    Workspace,
)
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

#: How many ratings the item gets, all with the same value.
_COUNT = 7

#: The page size: three pages, the last one short.
_LIMIT = 3


@pytest_asyncio.fixture
async def seeded(async_session_factory):
    """One sample item and target ion, rated ``_COUNT`` times with one value.

    The ids share a prefix and end in a digit, and are inserted in descending
    id order, so the order the rows were written in is not their id order.
    Read as the owner, a superuser, so the route's workspace check passes
    without a membership."""
    workspace, dataset, batch, file, item = (gen_id() for _ in range(5))
    mechanism, mode, compound, ion = (gen_id() for _ in range(4))
    prefix = gen_id(31)
    ids = [f"{prefix}{n}" for n in range(_COUNT)]
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=workspace,
                workspace_name=f"Rating WS {workspace}",
                workspace_description="Match rating paging test workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=dataset,
                workspace_id=workspace,
                dataset_name=f"Rating DS {dataset}",
                dataset_description="Match rating paging test dataset",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=batch,
                dataset_id=dataset,
                sample_batch_name="Rating Batch",
                sample_batch_utc_created=_NOW,
            )
        )
        session.add(
            SampleFile(
                sample_file_id=file,
                filename=f"rating-paging_{file}.raw",
                instrument="rating-paging",
                instrument_type="orbi",
                datetime=_NOW.replace(tzinfo=None),
                datetime_utc=_NOW,
                length=60.0,
                range={"min": 0, "max": 500},
                polarity="+",
            )
        )
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=mechanism,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"[M+H]+ {mechanism}",
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=mode,
                ionization_mode_name="Rating Mode",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[mechanism],
            )
        )
        session.add(
            SampleItem(
                sample_item_id=item,
                sample_batch_id=batch,
                sample_file_id=file,
                ionization_mode_id=mode,
                sample_item_name="Rating Item",
                sample_item_type="ANALYSIS",
                sample_item_attributes={},
                polarity="+",
                tic=1000.0,
                t0=0.0,
                t1=60.0,
                sample_item_utc_created=_NOW,
            )
        )
        session.add(
            TargetCompound(
                target_compound_id=compound,
                target_compound_name=f"Rating Compound {compound}",
                target_compound_formula="C6H12O6",
            )
        )
        session.add(
            TargetIon(
                target_ion_id=ion,
                target_compound_id=compound,
                ionization_mechanism_id=mechanism,
                target_ion_formula="C6H13O6+",
            )
        )
        await session.flush()
        for rating_id in reversed(ids):
            session.add(
                MatchRating(
                    match_rating_id=rating_id,
                    sample_item_id=item,
                    target_ion_id=ion,
                    match_rating_utc_created=_NOW,
                    rating=1,
                )
            )
            # One INSERT per rating, in this order.
            await session.flush()
        await session.commit()
    yield {"item": item, "ids": ids}
    async with async_session_factory() as session:
        # The workspace takes its dataset, batch, item and ratings with it,
        # and the compound its ion.
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace)
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id == file)
        )
        await session.execute(
            delete(TargetCompound).where(TargetCompound.target_compound_id == compound)
        )
        await session.execute(
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == mode)
        )
        await session.execute(
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id == mechanism
            )
        )
        await session.commit()


async def _page(client, seeded: dict, page: int, **params) -> dict:
    response = await client.get(
        "/api/match_ratings",
        params={"sample_item_id": seeded["item"], "page": page, "limit": _LIMIT}
        | params,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _paged_ids(client, seeded: dict, **params) -> list[str]:
    """The ids on pages 0, 1 and 2 joined, checking each page's total."""
    listed = []
    for page in range(-(-_COUNT // _LIMIT)):
        body = await _page(client, seeded, page, **params)
        assert body["results"] == _COUNT
        listed += [row["match_rating_id"] for row in body["data"]]
    return listed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("order", "descending"), [(None, False), ("asc", False), ("desc", True)]
)
async def test_pages_of_tied_ratings_list_each_once_in_id_order(
    owner_client, seeded, order, descending
):
    params = {"sort": "rating"} | ({"order": order} if order else {})
    listed = await _paged_ids(owner_client, seeded, **params)

    assert listed == sorted(seeded["ids"], reverse=descending)


@pytest.mark.asyncio
@pytest.mark.parametrize(("order", "descending"), [(None, False), ("desc", True)])
async def test_unsorted_pages_list_each_once_in_id_order(
    owner_client, seeded, order, descending
):
    listed = await _paged_ids(
        owner_client, seeded, **({"order": order} if order else {})
    )

    assert listed == sorted(seeded["ids"], reverse=descending)


@pytest.mark.asyncio
async def test_counting_raises_no_deprecation_warning(owner_client, seeded):
    """The client runs the app in-process, so a warning turned into an error
    here fails the request."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", SADeprecationWarning)
        body = await _page(owner_client, seeded, 0, sort="rating")

    assert body["results"] == _COUNT
