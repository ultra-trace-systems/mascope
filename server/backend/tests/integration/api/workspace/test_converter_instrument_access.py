"""
Tests: the file converter passes the instrument checks with an uploader's token.

The converter adds a file's instrument config before the file has a record,
and reads it back by the file's name when it detects the peaks again, each
with a token of whoever asked for the work. Here the committed raw file goes
through the converter for real, and its calls to the server reach this app
over HTTP with a real ``file-converter`` token. Only the processing the
server starts once the file is registered is left out.

Fixtures used:
- ``acquisitions_workspace``, the ``test-orbion`` instrument workspace;
  ``acq_editor_user`` is its editor, the standard editor is not a member
- ``ws_alpha``, where the standard editor is an editor
"""

import asyncio
import shutil
from unittest.mock import AsyncMock

import ms2_fixture
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from mascope_backend.api.controllers.sample.files import sample_files_controller
from mascope_backend.api.controllers.sample.files.process import (
    service as process_service,
)
from mascope_backend.api.new.auth.access_token.service import create_access_token
from mascope_backend.app.fast import fast
from mascope_backend.db import (
    AccessToken,
    Instrument,
    InstrumentFunction,
    SampleFile,
    SampleItem,
    hash_access_token,
)
from mascope_backend.db.id import gen_id
from mascope_backend.file_converter import api


@pytest.fixture(autouse=True)
def _no_post_create_work(monkeypatch):
    """Stub the work a registration starts; see ``test_upload_attribution``."""
    monkeypatch.setattr(
        process_service, "spawn_auto_process_sample_file", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        sample_files_controller,
        "create_acquisition_datasets",
        AsyncMock(return_value={"results": 0, "data": []}),
    )


@pytest_asyncio.fixture
async def server(monkeypatch):
    """The converter's requests, answered by this app. The converter runs in
    a thread of its own and its requests on the test's loop."""
    loop = asyncio.get_running_loop()
    async with AsyncClient(transport=ASGITransport(app=fast)) as client:

        def request(method, url, **kwargs):
            return asyncio.run_coroutine_threadsafe(
                client.request(method, url, **kwargs), loop
            ).result(timeout=60)

        monkeypatch.setattr(api.requests, "request", request)
        yield


@pytest_asyncio.fixture
async def token(async_session_factory):
    """Make a converter token of an account, as an upload does."""
    made = []

    async def make(user) -> str:
        made.append(await create_access_token(user=user, service_name="file-converter"))
        return made[-1]

    yield make
    async with async_session_factory() as session:
        await session.execute(
            delete(AccessToken).where(
                AccessToken.token_hash.in_([hash_access_token(t) for t in made])
            )
        )
        await session.commit()


@pytest_asyncio.fixture
async def convert(async_session_factory, tmp_path, server):
    """Convert the committed raw file as one of ``instrument``.

    :return: A coroutine function: the instrument and the uploader's token ->
        the file's row, None where the server has none.
    """
    if not ms2_fixture.SOURCE_FILE.exists():
        pytest.skip(f"sample file missing: {ms2_fixture.SOURCE_FILE}")
    filenames, instruments = [], []

    async def run(instrument: str, access_token: str) -> SampleFile | None:
        instruments.append(instrument)
        source = tmp_path / f"{instrument}_{gen_id(8)}.raw"
        shutil.copy(ms2_fixture.SOURCE_FILE, source)
        filestore = tmp_path / f"filestore-{source.stem}"
        filestore.mkdir()

        def conversion() -> str:
            with ms2_fixture.convert(source, filestore, access_token) as done:
                return done.props.filename

        filename = await asyncio.to_thread(conversion)
        filenames.append(filename)
        async with async_session_factory() as session:
            return await session.scalar(
                select(SampleFile).where(SampleFile.filename == filename)
            )

    yield run

    async with async_session_factory() as session:
        ours = select(SampleFile.sample_file_id).where(
            SampleFile.filename.in_(filenames)
        )
        functions = (
            await session.scalars(
                select(SampleFile.instrument_function_id).where(
                    SampleFile.filename.in_(filenames)
                )
            )
        ).all()
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_file_id.in_(ours))
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.filename.in_(filenames))
        )
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument_function_id.in_(functions)
            )
        )
        await session.execute(
            delete(Instrument).where(
                Instrument.name.in_(instruments), Instrument.name != "test-orbion"
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_a_file_of_an_existing_instrument_converts(
    acquisitions_workspace, acq_editor_user, token, convert
):
    file = await convert("test-orbion", await token(acq_editor_user))

    assert file is not None
    assert file.instrument_function_id is not None


@pytest.mark.asyncio
async def test_a_new_instruments_first_file_converts(test_users, token, convert):
    """It has no workspace yet: processing the registered file makes it."""
    file = await convert(
        f"new-orbi-{gen_id(6)}".lower(), await token(test_users["editor"])
    )

    assert file is not None
    assert file.instrument_function_id is not None


@pytest.mark.asyncio
async def test_a_file_of_an_instrument_the_uploader_is_not_in_does_not(
    acquisitions_workspace, test_users, token, convert
):
    """The upload is refused before this; the converter's own call is too."""
    with pytest.raises(Exception, match="Status code: 403"):
        await convert("test-orbion", await token(test_users["editor"]))


@pytest.mark.asyncio
async def test_a_rebuild_reads_the_functions_of_a_file_reached_through_a_sample(
    async_session_factory,
    acquisitions_workspace,
    acq_editor_user,
    test_users,
    alpha_batch,
    token,
    convert,
):
    """An editor who opens a batch with an outdated file has its peaks
    detected again with their own token, a member of the instrument or not."""
    file = await convert("test-orbion", await token(acq_editor_user))
    rebuilder = await token(test_users["editor"])

    with pytest.raises(ValueError, match="HTTP 403"):
        await asyncio.to_thread(
            api.fetch_instrument_functions, file.filename, rebuilder
        )

    async with async_session_factory() as session:
        session.add(
            SampleItem(
                sample_item_id=gen_id(),
                sample_batch_id=alpha_batch,
                sample_file_id=file.sample_file_id,
                sample_item_name="Rebuilt",
                sample_item_type="ANALYSIS",
                sample_item_attributes={},
                polarity="+",
                tic=1.0,
                t0=0.0,
                t1=60.0,
            )
        )
        await session.commit()

    peakshape, resolution = await asyncio.to_thread(
        api.fetch_instrument_functions, file.filename, rebuilder
    )
    assert set(peakshape) == {"x", "y"}
    assert resolution(200.0) > 0
