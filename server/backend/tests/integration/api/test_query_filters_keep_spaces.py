"""
Integration tests: a space in a name filter reaches the query as a space.

``filename``, ``method_file`` and ``ionization_mechanism`` (the last in
``ionization/test_ionization_mechanism_listing.py``) once had every space
rewritten to ``+``, a workaround for clients that sent a plus unencoded: a
name with a space in it could not be found by its own name (GitHub #1076).
Each filter is asked here for a stored name that holds both a space and a
plus, sent as a correct client sends it (``%2B`` for the plus).

A bare ``+`` in one of these fields now arrives as a space and matches
nothing: each route answers an empty list, never a 404.
"""

from datetime import datetime, timezone
from urllib.parse import quote

import pytest
import pytest_asyncio
from sqlalchemy import delete, text

from mascope_backend.db import (
    Dataset,
    InstrumentFunction,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id


@pytest_asyncio.fixture(scope="module", autouse=True)
async def spaced_sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


@pytest_asyncio.fixture
async def seeded(async_session_factory, test_users):
    """One sample, its file and its instrument config, every name with a
    space and a plus in it; a batch the editor may read."""
    now = datetime.now(timezone.utc)
    key = gen_id(8)
    ids = {
        name: gen_id(16) for name in ("workspace", "dataset", "batch", "item", "file")
    }
    ids["config"] = gen_id(32)
    ids["instrument"] = f"plus filter {key}"
    ids["filename"] = f"{ids['instrument']}_run a+b.raw"
    ids["method_file"] = f"C:\\methods\\plus filter {key} a+b.meth"
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids["workspace"],
                workspace_name=f"Plus filter {ids['workspace']}",
                workspace_status="active",
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(16),
                workspace_id=ids["workspace"],
                user_id=test_users["editor"].id,
                workspace_role="editor",
            )
        )
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="Plus filter",
                dataset_type="ANALYSIS",
                dataset_utc_created=now,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name="Plus filter",
                sample_batch_utc_created=now,
            )
        )
        session.add(
            InstrumentFunction(
                instrument_function_id=ids["config"],
                instrument=ids["instrument"],
                method_file=ids["method_file"],
                datetime_utc=now,
                peakshape={},
                resolution_function=[1.0],
            )
        )
        session.add(
            SampleFile(
                sample_file_id=ids["file"],
                instrument_function_id=ids["config"],
                filename=ids["filename"],
                instrument=ids["instrument"],
                instrument_type="orbi",
                datetime=now.replace(tzinfo=None),
                datetime_utc=now,
                length=60.0,
                range=[100.0, 500.0],
                polarity="+",
                method_file=ids["method_file"],
            )
        )
        await session.flush()
        session.add(
            SampleItem(
                sample_item_id=ids["item"],
                sample_batch_id=ids["batch"],
                sample_file_id=ids["file"],
                sample_item_name="Plus filter",
                sample_item_type="SAMPLE",
                sample_item_attributes={},
                polarity="+",
                tic=1000.0,
                t0=0.0,
                t1=60.0,
                sample_item_utc_created=now,
            )
        )
        await session.commit()
    yield ids
    async with async_session_factory() as session:
        # The workspace takes its dataset, batch and item with it.
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids["workspace"])
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id == ids["file"])
        )
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument_function_id == ids["config"]
            )
        )
        await session.commit()


def _bare(value: str) -> str:
    """``value`` encoded as a hand-written URL has it: the plus left bare."""
    return quote(value, safe="+")


def _data(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return response.json()["data"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/sample/files", "/api/sample/files/recent"])
async def test_sample_files_by_a_filename_with_a_space(admin_client, seeded, path):
    rows = _data(await admin_client.get(path, params={"filename": seeded["filename"]}))

    assert [row["sample_file_id"] for row in rows] == [seeded["file"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/sample/files", "/api/sample/files/recent"])
async def test_sample_files_by_a_filename_with_a_bare_plus_are_none(
    admin_client, seeded, path
):
    rows = _data(await admin_client.get(f"{path}?filename={_bare(seeded['filename'])}"))

    assert rows == []


@pytest.mark.asyncio
async def test_samples_by_a_filename_with_a_space(editor_client, seeded):
    rows = _data(
        await editor_client.get(
            "/api/samples",
            params={"sample_batch_id": seeded["batch"], "filename": seeded["filename"]},
        )
    )

    assert [row["sample_item_id"] for row in rows] == [seeded["item"]]


@pytest.mark.asyncio
async def test_samples_by_a_filename_with_a_bare_plus_are_none(editor_client, seeded):
    rows = _data(
        await editor_client.get(
            f"/api/samples?sample_batch_id={seeded['batch']}"
            f"&filename={_bare(seeded['filename'])}"
        )
    )

    assert rows == []


@pytest.mark.asyncio
async def test_instrument_configs_by_a_method_file_with_a_space(guest_client, seeded):
    rows = _data(
        await guest_client.get(
            "/api/instrument_configs",
            params={
                "instrument": seeded["instrument"],
                "method_file": seeded["method_file"],
            },
        )
    )

    assert [row["instrument_function_id"] for row in rows] == [seeded["config"]]


@pytest.mark.asyncio
async def test_instrument_configs_by_a_method_file_with_a_bare_plus_are_none(
    guest_client, seeded
):
    rows = _data(
        await guest_client.get(
            f"/api/instrument_configs?instrument={quote(seeded['instrument'])}"
            f"&method_file={_bare(seeded['method_file'])}"
        )
    )

    assert rows == []


@pytest.mark.asyncio
async def test_instrument_configs_by_a_filename_with_a_space(guest_client, seeded):
    """The route reads the instrument off the name, up to its first ``_``."""
    rows = _data(
        await guest_client.get(
            "/api/instrument_configs", params={"filename": seeded["filename"]}
        )
    )

    assert [row["instrument_function_id"] for row in rows] == [seeded["config"]]
