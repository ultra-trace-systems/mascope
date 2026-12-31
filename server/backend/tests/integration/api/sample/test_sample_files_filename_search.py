"""
Integration tests: the Raw files search, ``filename_contains``.

Both list routes, ``GET /api/sample/files`` and ``/recent``, take it: a
case-insensitive substring match on ``sample_file.filename`` that the count and
the page both apply, so a file on a later page of the unsearched list is found.
LIKE's wildcards in the typed text, ``%`` and ``_``, and the escape character
match themselves. ``filename`` stays the exact match the duplicate check on
create relies on.

Run against the real routes and a real database, because the match is
Postgres' own.
"""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete

from mascope_backend.db import SampleFile
from mascope_backend.db.id import gen_id


#: The seeded files by the name the tests know them under, with the part of
#: their filename after the instrument. Listed newest first, so `target` is the
#: last of them: on the last page of a page size of 2.
_NAMES = {
    "filler_1": "Blank_run.raw",
    "filler_2": "Blank_run2.raw",
    "percent": "yield 100%.raw",
    "percent_lookalike": "yield 1000.raw",
    "underscore": "lot_7.raw",
    "underscore_lookalike": "lotx7.raw",
    "slash": "a/b.raw",
    "slash_lookalike": "ab.raw",
    "target": "Spring-Calibration.raw",
}


@pytest_asyncio.fixture
async def seeded(async_session_factory):
    """The files of `_NAMES`, from an instrument of their own, a minute apart."""
    instrument = f"filename-search-{gen_id(8).lower()}"
    now = datetime.now(timezone.utc).replace(microsecond=0)
    files = {name: gen_id(16) for name in _NAMES}
    async with async_session_factory() as session:
        for age, (name, tail) in enumerate(_NAMES.items()):
            acquired = now - timedelta(minutes=age)
            session.add(
                SampleFile(
                    sample_file_id=files[name],
                    filename=f"{instrument}_{tail}",
                    instrument=instrument,
                    instrument_type="orbi",
                    datetime=acquired.replace(tzinfo=None),
                    datetime_utc=acquired,
                    length=60.0,
                    range=[100.0, 500.0],
                    polarity="-",
                )
            )
        await session.commit()
    yield {"instrument": instrument, "files": files}
    async with async_session_factory() as session:
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(files.values()))
        )
        await session.commit()


_ROUTES = [
    pytest.param("/api/sample/files", {}, id="list"),
    pytest.param("/api/sample/files/recent", {"days": 1}, id="recent"),
]


async def _answer(client, path: str, seeded: dict, **params) -> tuple[list, int]:
    """The seeded files' names the route lists, in order, and its count."""
    response = await client.get(
        path, params={"instrument": seeded["instrument"], "order": "desc"} | params
    )
    assert response.status_code == 200, response.text
    body = response.json()
    by_id = {file_id: name for name, file_id in seeded["files"].items()}
    return [by_id[row["sample_file_id"]] for row in body["data"]], body["results"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "extra"), _ROUTES)
async def test_a_file_on_a_later_page_is_found_by_part_of_its_name(
    admin_client, seeded, path, extra
):
    """Unsearched, the target is on the last page; searched, on the first."""
    listed, total = await _answer(admin_client, path, seeded, page=0, limit=2, **extra)
    assert "target" not in listed
    assert total == len(_NAMES)

    listed, total = await _answer(
        admin_client,
        path,
        seeded,
        filename_contains="calibration",
        page=0,
        limit=2,
        **extra,
    )
    assert listed == ["target"]
    assert total == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("typed", ["SPRING-cal", "spring-calibration.RAW", "g-C"])
async def test_the_search_ignores_case(admin_client, seeded, typed):
    listed, _ = await _answer(
        admin_client, "/api/sample/files", seeded, filename_contains=typed
    )
    assert listed == ["target"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        # Unescaped, `%` would match any run of characters, `1000` included.
        ("100%", ["percent"]),
        # Unescaped, `_` would match any one character, `x` included.
        ("lot_", ["underscore"]),
        # SQLAlchemy's escape character, which has to be escaped itself.
        ("a/b", ["slash"]),
    ],
)
async def test_wildcards_match_themselves(admin_client, seeded, typed, expected):
    listed, total = await _answer(
        admin_client, "/api/sample/files", seeded, filename_contains=typed
    )
    assert listed == expected
    assert total == len(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "extra"), _ROUTES)
async def test_the_count_is_the_matches(admin_client, seeded, path, extra):
    """Every match counted, while the page holds only the first of them."""
    listed, total = await _answer(
        admin_client,
        path,
        seeded,
        filename_contains="blank",
        page=0,
        limit=1,
        **extra,
    )
    assert listed == ["filler_1"]
    assert total == 2


@pytest.mark.asyncio
async def test_filename_still_matches_exactly(admin_client, seeded):
    """A part of a name is not the name: the duplicate check on create reads
    this filter, and a substring there would refuse a new file."""
    instrument = seeded["instrument"]
    listed, _ = await _answer(
        admin_client, "/api/sample/files", seeded, filename=f"{instrument}_Blank_run"
    )
    assert listed == []

    listed, _ = await _answer(
        admin_client,
        "/api/sample/files",
        seeded,
        filename=f"{instrument}_Blank_run.raw",
    )
    assert listed == ["filler_1"]


@pytest.mark.asyncio
async def test_the_search_narrows_the_other_filters_answer(admin_client, seeded):
    """With another filter in force, a file must pass both."""
    listed, _ = await _answer(
        admin_client,
        "/api/sample/files",
        seeded,
        filename_contains="calibration",
        datetime_max=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
    )
    assert listed == []
