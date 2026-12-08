"""
Tests: downloading a batch's raw files via ``POST /api/file/download/batch``.

The route resolves the batch's sample files, each once, and hands them to the
same download task as ``POST /api/file/download``, whose zip and single-file
behaviour ``test_file_raw_download.py`` covers. Here: which ids it hands over,
and who may ask. The task is replaced by one that records its ids.

Fixtures used:
- ``alpha_batch`` (ws_alpha, every standard test user is a member) and
  ``beta_batch`` (ws_beta, only the owner)
- ``acq_guest_client`` - a guest of the test instrument's Acquisitions
  workspace and of no other
"""

import datetime

import pytest
import pytest_asyncio

from mascope_backend.api.new.file import routes
from mascope_backend.db import SampleBatch, SampleFile, SampleItem
from mascope_backend.db.id import gen_id


_NOW = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)


@pytest.fixture
def downloads(monkeypatch):
    """Record the sample file ids each download task is started with."""
    started: list[list[str]] = []

    async def record(sample_file_ids, **_kwargs):
        started.append(sample_file_ids)

    monkeypatch.setattr(routes, "download_files", record)
    return started


async def _batch(async_session_factory, dataset_id, files_per_item):
    """A batch in *dataset_id* with one sample per entry of *files_per_item*,
    each cut from the file of that index (made here). Returns the batch id
    and the file ids."""
    batch_id = gen_id()
    file_ids = [gen_id() for _ in range(max(files_per_item, default=-1) + 1)]
    async with async_session_factory() as session:
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=dataset_id,
                sample_batch_name="Download Batch",
                sample_batch_utc_created=_NOW,
            )
        )
        for file_id in file_ids:
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"test-orbion_{file_id}.raw",
                    instrument="test-orbion",
                    datetime=_NOW.replace(tzinfo=None),
                    datetime_utc=_NOW,
                    length=60.0,
                    range={"min": 0, "max": 500},
                    polarity="+",
                )
            )
        await session.flush()
        for index in files_per_item:
            session.add(
                SampleItem(
                    sample_item_id=gen_id(),
                    sample_batch_id=batch_id,
                    sample_file_id=file_ids[index],
                    sample_item_name=f"Item {index}",
                    sample_item_type="ANALYSIS",
                    sample_item_attributes={},
                    polarity="+",
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=_NOW,
                )
            )
        await session.commit()
    return batch_id, file_ids


@pytest_asyncio.fixture
async def shared_file_batch(async_session_factory, alpha_dataset):
    """A batch in Alpha of three samples, two of them cut from one file."""
    return await _batch(async_session_factory, alpha_dataset, [0, 1, 0])


@pytest_asyncio.fixture
async def empty_batch(async_session_factory, alpha_dataset):
    """A batch in Alpha with no samples."""
    batch_id, _ = await _batch(async_session_factory, alpha_dataset, [])
    return batch_id


@pytest.mark.asyncio
async def test_each_of_the_batchs_files_is_downloaded_once(
    guest_client, shared_file_batch, downloads
):
    batch_id, file_ids = shared_file_batch

    resp = await guest_client.post(
        "/api/file/download/batch", json={"sample_batch_id": batch_id}
    )

    assert resp.status_code == 202
    assert downloads == [sorted(file_ids)]


@pytest.mark.asyncio
async def test_a_batch_with_no_samples_is_not_found(
    guest_client, empty_batch, downloads
):
    resp = await guest_client.post(
        "/api/file/download/batch", json={"sample_batch_id": empty_batch}
    )

    assert resp.status_code == 404
    assert downloads == []


@pytest.mark.asyncio
async def test_another_workspaces_batch_is_refused(
    guest_client, beta_batch, beta_item, downloads
):
    resp = await guest_client.post(
        "/api/file/download/batch", json={"sample_batch_id": beta_batch}
    )

    assert resp.status_code == 403
    assert downloads == []


@pytest.mark.asyncio
async def test_an_outsider_is_refused(
    outsider_client, alpha_batch, alpha_item, downloads
):
    resp = await outsider_client.post(
        "/api/file/download/batch", json={"sample_batch_id": alpha_batch}
    )

    assert resp.status_code == 403
    assert downloads == []


@pytest.mark.asyncio
async def test_an_unknown_batch_is_refused(guest_client, downloads):
    resp = await guest_client.post(
        "/api/file/download/batch", json={"sample_batch_id": gen_id()}
    )

    assert resp.status_code == 403
    assert downloads == []


@pytest.mark.asyncio
async def test_an_instrument_workspace_guest_may_download(
    acq_guest_client, beta_batch, beta_item, downloads
):
    # Not a member of Beta, but a guest of the instrument's workspace: the
    # files' own route lets them download each file, so this one does too.
    resp = await acq_guest_client.post(
        "/api/file/download/batch", json={"sample_batch_id": beta_batch}
    )

    assert resp.status_code == 202
    assert len(downloads) == 1


@pytest.mark.asyncio
async def test_a_global_admin_may_download(
    admin_client, beta_batch, beta_item, downloads
):
    # A global admin is a member of every instrument workspace, not of Beta.
    resp = await admin_client.post(
        "/api/file/download/batch", json={"sample_batch_id": beta_batch}
    )

    assert resp.status_code == 202
    assert len(downloads) == 1
