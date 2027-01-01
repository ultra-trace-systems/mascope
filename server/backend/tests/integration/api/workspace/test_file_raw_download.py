"""
Tests: the raw-file download task behind ``POST /api/file/download``.

What it leaves in the user's temp directory: more than one file is written
into one zip there, and nothing else is, each found as the source data
route finds it; one file is not copied at all, but
named by its id for the web app to fetch from where it is stored
(``GET /api/sample/files/{id}/raw``, ``test_sample_file_raw_route.py``). Each sample file of this
module resolves to a raw file of its own under ``tmp_path``; the route's
access checks are ``test_file_download_access.py``'s.

Before the zip is written, the members' summed size is held to the free-space
floor the uploads keep in the same temp store (``[backend]
tus_min_free_disk_gb``); the notification lists at most ten names of the files
found and of those missing, with the counts.

Fixtures used:
- ``sample_file`` and ``beta_sample_file`` - two sample file records
- ``forty_files`` - forty more, made here
"""

import datetime
import os
import threading
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi import HTTPException

from mascope_backend.api.lib import disk_floor
from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.api.new.file import service
from mascope_backend.db import SampleFile
from mascope_backend.db.id import gen_id
from mascope_file import name as mascope_name


#: The task without its notification wrapper, which keeps a warning to the
#: notification it sends; the body raises it.
download_files = service.download_files.__wrapped__


@pytest.fixture
def stored(monkeypatch, tmp_path):
    """Resolve each sample file to a raw file of its own under ``tmp_path``,
    holding the file's name as its bytes, and the user's temp directory to
    ``tmp_path / "temp"``. Yields that temp directory."""
    store = tmp_path / "store"
    temp = tmp_path / "temp"
    temp.mkdir()
    # One file and many are found by the source data route's own lookup.
    monkeypatch.setattr(mascope_name.runtime.meta, "filestore", str(store))
    monkeypatch.setattr(mascope_name, "get_sample_file_type", lambda _f: "orbi_raw")
    monkeypatch.setattr(
        mascope_name,
        "parse_path_from_item_filename",
        lambda name: os.path.join(str(store), name),
    )
    with patch(
        "mascope_backend.api.new.temp.storage.user_temp_dir",
        return_value=str(temp),
    ):
        yield temp


async def _filename(async_session_factory, sample_file_id) -> str:
    async with async_session_factory() as session:
        return (await session.get(SampleFile, sample_file_id)).filename


async def _store(stored, async_session_factory, *sample_file_ids) -> list[str]:
    """Write the raw file of each sample file; return their names."""
    names = []
    for sample_file_id in sample_file_ids:
        name = await _filename(async_session_factory, sample_file_id)
        folder = stored.parent / "store" / name
        folder.mkdir(parents=True)
        (folder / "data.raw").write_bytes(name.encode())
        names.append(name)
    return names


@pytest.mark.asyncio
async def test_two_files_leave_only_their_zip(
    stored, async_session_factory, sample_file, beta_sample_file
):
    names = await _store(stored, async_session_factory, sample_file, beta_sample_file)

    result = await download_files(
        sample_file_ids=[sample_file, beta_sample_file], user_id=1
    )

    download = result["_notification_data"]["download"]
    assert download.startswith("sample_files_") and download.endswith(".zip")
    # No folder of copies beside the zip: the zip is all the temp dir holds.
    assert os.listdir(stored) == [download]
    with zipfile.ZipFile(stored / download) as archive:
        assert sorted(archive.namelist()) == sorted(f"{n}.raw" for n in names)
        for name in names:
            assert archive.read(f"{name}.raw") == name.encode()


@pytest.mark.asyncio
async def test_the_zip_is_written_off_the_event_loop(
    stored, async_session_factory, sample_file, beta_sample_file, monkeypatch
):
    # A bundle of raw files is the slowest write the route makes; written on
    # the loop's own thread, it would hold every other request until done.
    await _store(stored, async_session_factory, sample_file, beta_sample_file)
    zip_files = service._zip_files
    threads = []

    def recording(*args, **kwargs):
        threads.append(threading.get_ident())
        return zip_files(*args, **kwargs)

    monkeypatch.setattr(service, "_zip_files", recording)
    await download_files(sample_file_ids=[sample_file, beta_sample_file], user_id=1)

    assert len(threads) == 1
    assert threads[0] != threading.get_ident()


@pytest.mark.asyncio
async def test_two_downloads_in_one_second_do_not_collide(
    stored, async_session_factory, sample_file, beta_sample_file, monkeypatch
):
    await _store(stored, async_session_factory, sample_file, beta_sample_file)

    class FrozenClock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 4, 12, 0, 0)

    monkeypatch.setattr(service, "datetime", SimpleNamespace(datetime=FrozenClock))
    downloads = []
    for _ in range(2):
        result = await download_files(
            sample_file_ids=[sample_file, beta_sample_file], user_id=1
        )
        downloads.append(result["_notification_data"]["download"])
    first, second = downloads

    assert first != second
    assert first.startswith("sample_files_2026-11-04_120000_")
    assert sorted(os.listdir(stored)) == sorted([first, second])


@pytest.mark.asyncio
async def test_a_missing_file_is_left_out_of_the_zip(
    stored, async_session_factory, sample_file, beta_sample_file
):
    (name,) = await _store(stored, async_session_factory, sample_file)
    missing = await _filename(async_session_factory, beta_sample_file)

    with pytest.raises(ApiException) as warning:
        await download_files(sample_file_ids=[sample_file, beta_sample_file], user_id=1)

    data = warning.value.tech_message["data"]
    assert data["found"] == [name]
    assert data["not_found"] == [missing]
    assert os.listdir(stored) == [data["download"]]
    with zipfile.ZipFile(stored / data["download"]) as archive:
        assert archive.namelist() == [f"{name}.raw"]


@pytest.mark.asyncio
async def test_no_file_found_leaves_nothing_behind(
    stored, sample_file, beta_sample_file
):
    with pytest.raises(ApiException) as warning:
        await download_files(sample_file_ids=[sample_file, beta_sample_file], user_id=1)

    assert warning.value.tech_message["data"]["download"] is None
    assert os.listdir(stored) == []


@pytest.mark.asyncio
async def test_a_failed_zip_leaves_nothing_behind(
    stored, async_session_factory, sample_file, beta_sample_file, monkeypatch
):
    await _store(stored, async_session_factory, sample_file, beta_sample_file)

    def unwritable(*_args, **_kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr(service, "_zip_files", unwritable)
    with pytest.raises(OSError):
        await download_files(sample_file_ids=[sample_file, beta_sample_file], user_id=1)

    assert os.listdir(stored) == []


@pytest.mark.asyncio
async def test_a_tof_file_keeps_its_h5_extension_in_the_zip(
    stored, async_session_factory, sample_file, beta_sample_file, monkeypatch
):
    names = []
    for sample_file_id in (sample_file, beta_sample_file):
        name = await _filename(async_session_factory, sample_file_id)
        folder = stored.parent / "store" / name
        folder.mkdir(parents=True)
        (folder / "data.h5").write_bytes(name.encode())
        names.append(name)
    monkeypatch.setattr(mascope_name, "get_sample_file_type", lambda _f: "tof_h5")

    result = await download_files(
        sample_file_ids=[sample_file, beta_sample_file], user_id=1
    )

    download = result["_notification_data"]["download"]
    with zipfile.ZipFile(stored / download) as archive:
        assert sorted(archive.namelist()) == sorted(f"{n}.h5" for n in names)


@pytest.mark.asyncio
async def test_a_file_whose_name_leaves_its_directory_is_left_out_of_the_zip(
    stored, async_session_factory, sample_file, beta_sample_file
):
    # As for the single file below: a name with a separator leads to a raw
    # file planted beside the store. The zip does not carry it.
    (name,) = await _store(stored, async_session_factory, sample_file)
    planted = stored.parent / "elsewhere"
    planted.mkdir()
    (planted / "data.raw").write_bytes(b"not this sample's")
    steered = "../elsewhere"
    assert os.path.isfile(os.path.join(stored.parent / "store", steered, "data.raw"))

    async with async_session_factory() as session:
        row = await session.get(SampleFile, beta_sample_file)
        original = row.filename
        row.filename = steered
        await session.commit()
    try:
        with pytest.raises(ApiException) as warning:
            await download_files(
                sample_file_ids=[sample_file, beta_sample_file], user_id=1
            )
    finally:
        async with async_session_factory() as session:
            (await session.get(SampleFile, beta_sample_file)).filename = original
            await session.commit()

    data = warning.value.tech_message["data"]
    assert data["found"] == [name]
    assert data["not_found"] == [steered]
    with zipfile.ZipFile(stored / data["download"]) as archive:
        assert archive.namelist() == [f"{name}.raw"]


@pytest.mark.asyncio
async def test_one_file_is_named_by_its_id_and_not_copied(
    stored, async_session_factory, sample_file
):
    (name,) = await _store(stored, async_session_factory, sample_file)

    result = await download_files(sample_file_ids=[sample_file], user_id=1)

    notification = result["_notification_data"]
    assert notification == {"download": None, "source_download": sample_file}
    assert result["message"] == "File download: retrieved 1 file"
    assert result["data"] == {
        "found": [name],
        "not_found": [],
        "found_count": 1,
        "not_found_count": 0,
    }
    # Nothing is copied: the temp dir stays empty.
    assert os.listdir(stored) == []


@pytest.mark.asyncio
async def test_one_missing_file_is_a_warning_with_nothing_to_fetch(
    stored, async_session_factory, sample_file
):
    missing = await _filename(async_session_factory, sample_file)

    with pytest.raises(ApiException) as warning:
        await download_files(sample_file_ids=[sample_file], user_id=1)

    data = warning.value.tech_message["data"]
    assert data["download"] is None
    assert "source_download" not in data
    assert data["not_found"] == [missing]
    assert os.listdir(stored) == []


@pytest.mark.asyncio
async def test_one_file_whose_name_leaves_its_directory_is_not_found(
    stored, async_session_factory, sample_file
):
    # A name with a separator would lead out of the sample's own directory:
    # here to a raw file planted beside the store. It is not offered.
    (stored.parent / "store").mkdir()
    planted = stored.parent / "elsewhere"
    planted.mkdir()
    (planted / "data.raw").write_bytes(b"not this sample's")
    steered = "../elsewhere"
    assert os.path.isfile(os.path.join(stored.parent / "store", steered, "data.raw"))

    async with async_session_factory() as session:
        row = await session.get(SampleFile, sample_file)
        original = row.filename
        row.filename = steered
        await session.commit()
    try:
        with pytest.raises(ApiException) as warning:
            await download_files(sample_file_ids=[sample_file], user_id=1)
    finally:
        async with async_session_factory() as session:
            (await session.get(SampleFile, sample_file)).filename = original
            await session.commit()

    assert warning.value.tech_message["data"]["not_found"] == [steered]
    assert os.listdir(stored) == []


@pytest.mark.asyncio
async def test_one_file_whose_instrument_part_leaves_the_filestore_is_not_found(
    async_session_factory, sample_file, monkeypatch, tmp_path
):
    # Through the real layout, <filestore>/<instrument>/<date>/<name>: a ".."
    # instrument part leads beside the store, where a raw file is planted.
    store = tmp_path / "store"
    store.mkdir()
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(mascope_name.runtime.meta, "filestore", str(store))
    monkeypatch.setattr(mascope_name, "get_sample_file_type", lambda _f: "orbi_raw")
    steered = ".._2024.01.01_12h00m00s"
    planted = tmp_path / "2024.01.01" / steered
    planted.mkdir(parents=True)
    (planted / "data.raw").write_bytes(b"not this sample's")
    # A plain join of the layout would reach the planted file; the path helper
    # itself refuses the name now, and the download must not offer it either.
    assert os.path.isfile(
        os.path.join(str(store), "..", "2024.01.01", steered, "data.raw")
    )
    with pytest.raises(mascope_name.FilestorePathError):
        mascope_name.filename_to_datafile_path(steered)

    async with async_session_factory() as session:
        row = await session.get(SampleFile, sample_file)
        original = row.filename
        row.filename = steered
        await session.commit()
    try:
        with (
            patch(
                "mascope_backend.api.new.temp.storage.user_temp_dir",
                return_value=str(temp),
            ),
            pytest.raises(ApiException) as warning,
        ):
            await download_files(sample_file_ids=[sample_file], user_id=1)
    finally:
        async with async_session_factory() as session:
            (await session.get(SampleFile, sample_file)).filename = original
            await session.commit()

    assert warning.value.tech_message["data"]["not_found"] == [steered]
    assert os.listdir(temp) == []


@pytest.mark.asyncio
async def test_one_file_whose_name_leads_into_another_samples_directory_is_not_found(
    async_session_factory, sample_file, monkeypatch, tmp_path
):
    # Through the real layout a leading "./" puts "instB" first, and the path
    # normalises to the directory of the sample named after the rest: inside
    # the filestore, so only the one-segment check refuses it.
    store = tmp_path / "store"
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(mascope_name.runtime.meta, "filestore", str(store))
    monkeypatch.setattr(mascope_name, "get_sample_file_type", lambda _f: "orbi_raw")
    other = "instB_2024.01.01_13h00m00s"
    planted = store / "instB" / "2024.01.01" / other
    planted.mkdir(parents=True)
    (planted / "data.raw").write_bytes(b"another sample's")
    steered = f"./{other}"
    # A plain join of the layout would reach the other sample's file; the path
    # helper itself refuses the name now, and the download must not offer it.
    assert os.path.isfile(
        os.path.join(str(store), "./instB", "2024.01.01", steered, "data.raw")
    )
    with pytest.raises(mascope_name.FilestorePathError):
        mascope_name.filename_to_datafile_path(steered)

    async with async_session_factory() as session:
        row = await session.get(SampleFile, sample_file)
        original = row.filename
        row.filename = steered
        await session.commit()
    try:
        with (
            patch(
                "mascope_backend.api.new.temp.storage.user_temp_dir",
                return_value=str(temp),
            ),
            pytest.raises(ApiException) as warning,
        ):
            await download_files(sample_file_ids=[sample_file], user_id=1)
    finally:
        async with async_session_factory() as session:
            (await session.get(SampleFile, sample_file)).filename = original
            await session.commit()

    assert warning.value.tech_message["data"]["not_found"] == [steered]
    assert os.listdir(temp) == []


# ============= The free-space floor =============


@pytest.fixture
def disk(monkeypatch):
    """The free space and the floor the zip is held to, as a test sets them.

    :return: ``set(free, floor)``; the paths the free space was read at are
        in ``read``.
    """
    read: list[str] = []
    state = {"free": None, "floor": 0}

    def free_disk_bytes(path):
        read.append(path)
        return state["free"]

    monkeypatch.setattr(disk_floor, "free_disk_bytes", free_disk_bytes)
    monkeypatch.setattr(disk_floor, "min_free_bytes", lambda: state["floor"])

    def set_disk(free, floor):
        state.update(free=free, floor=floor)

    set_disk.read = read
    return set_disk


@pytest.mark.asyncio
async def test_a_zip_that_would_go_below_the_floor_is_not_written(
    stored, async_session_factory, sample_file, beta_sample_file, disk
):
    names = await _store(stored, async_session_factory, sample_file, beta_sample_file)
    needed = sum(len(name.encode()) for name in names)
    floor = 10 * 1024**3
    # One byte short of the members' sum and the floor.
    disk(free=floor + needed - 1, floor=floor)

    with pytest.raises(ApiException) as refusal:
        await download_files(sample_file_ids=[sample_file, beta_sample_file], user_id=1)

    assert refusal.value.status_code == 507
    assert refusal.value.tech_message == {
        "free_bytes": floor + needed - 1,
        "needed_bytes": needed,
        "min_free_bytes": floor,
    }
    assert refusal.value.user_message == (
        "Not enough free disk space for this download: 10.0 GB free, the "
        "download needs 0.0 GB and 10.0 GB must remain free. Retry once space "
        "has been freed."
    )
    # Read where the zip would go, the caller's temp directory, and nothing
    # is left there.
    assert disk.read == [str(stored)]
    assert os.listdir(stored) == []


@pytest.mark.asyncio
async def test_the_refusal_names_the_three_sizes(
    stored, async_session_factory, sample_file, beta_sample_file, disk
):
    await _store(stored, async_session_factory, sample_file, beta_sample_file)
    disk(free=int(3.5 * 1024**3), floor=12 * 1024**3)

    with pytest.raises(ApiException) as refusal:
        await download_files(sample_file_ids=[sample_file, beta_sample_file], user_id=1)

    message = refusal.value.user_message
    assert "3.5 GB free" in message
    assert "the download needs 0.0 GB" in message
    assert "12.0 GB must remain free" in message
    assert message.endswith("Retry once space has been freed.")


@pytest.mark.asyncio
async def test_a_zip_that_leaves_the_floor_free_is_written(
    stored, async_session_factory, sample_file, beta_sample_file, disk
):
    names = await _store(stored, async_session_factory, sample_file, beta_sample_file)
    needed = sum(len(name.encode()) for name in names)
    floor = 10 * 1024**3
    disk(free=floor + needed, floor=floor)

    result = await download_files(
        sample_file_ids=[sample_file, beta_sample_file], user_id=1
    )

    assert os.listdir(stored) == [result["_notification_data"]["download"]]


@pytest.mark.asyncio
async def test_a_floor_of_zero_writes_the_zip(
    stored, async_session_factory, sample_file, beta_sample_file, disk
):
    await _store(stored, async_session_factory, sample_file, beta_sample_file)
    disk(free=0, floor=0)

    result = await download_files(
        sample_file_ids=[sample_file, beta_sample_file], user_id=1
    )

    assert os.listdir(stored) == [result["_notification_data"]["download"]]


@pytest.mark.asyncio
async def test_free_space_that_cannot_be_read_writes_the_zip(
    stored, async_session_factory, sample_file, beta_sample_file, disk
):
    await _store(stored, async_session_factory, sample_file, beta_sample_file)
    disk(free=None, floor=1024**4)

    result = await download_files(
        sample_file_ids=[sample_file, beta_sample_file], user_id=1
    )

    assert os.listdir(stored) == [result["_notification_data"]["download"]]


@pytest.mark.asyncio
async def test_one_file_is_not_held_to_the_floor(
    stored, async_session_factory, sample_file, disk
):
    # One file is not copied, so it takes no space to hold to the floor.
    await _store(stored, async_session_factory, sample_file)
    disk(free=0, floor=1024**4)

    result = await download_files(sample_file_ids=[sample_file], user_id=1)

    assert result["_notification_data"]["source_download"] == sample_file
    assert disk.read == []


# ============= The lookup =============


@pytest.mark.asyncio
async def test_any_number_of_ids_is_one_bind_parameter(stored):
    # IN (...) would bind one parameter per id, and the driver refuses more
    # than 32767; as one array the lookup finds nothing and says so.
    ids = [gen_id() for _ in range(40_000)]

    with pytest.raises(HTTPException) as not_found:
        await download_files(sample_file_ids=ids, user_id=1)

    assert not_found.value.status_code == 404


# ============= The notification =============


@pytest_asyncio.fixture
async def forty_files(async_session_factory):
    """Forty sample file records of this test's own."""
    file_ids = [gen_id() for _ in range(40)]
    now = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    async with async_session_factory() as session:
        for file_id in file_ids:
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"test-orbion_{file_id}.raw",
                    instrument="test-orbion",
                    datetime=now.replace(tzinfo=None),
                    datetime_utc=now,
                    length=60.0,
                    range={"min": 0, "max": 500},
                    polarity="+",
                )
            )
        await session.commit()
    return file_ids


@pytest.mark.asyncio
async def test_the_warning_lists_ten_names_of_each_and_the_counts(
    stored, async_session_factory, forty_files
):
    found = await _store(stored, async_session_factory, *forty_files[:25])
    missing = [f"test-orbion_{file_id}.raw" for file_id in forty_files[25:]]

    with pytest.raises(ApiException) as warning:
        await download_files(sample_file_ids=forty_files, user_id=1)

    data = warning.value.tech_message["data"]
    assert len(data["found"]) == 10 and set(data["found"]) <= set(found)
    assert len(data["not_found"]) == 10 and set(data["not_found"]) <= set(missing)
    assert (data["found_count"], data["not_found_count"]) == (25, 15)
    message = warning.value.user_message
    assert message.startswith(
        "File download: retrieved 25 files and skipped 15 files which could "
        "not be found: "
    )
    assert message.endswith(" and 5 more")
    named = message.split("could not be found: ")[1].removesuffix(" and 5 more")
    assert named.split(", ") == data["not_found"]
    # The zip still carries every file found.
    with zipfile.ZipFile(stored / data["download"]) as archive:
        assert len(archive.namelist()) == 25


@pytest.mark.asyncio
async def test_the_success_lists_ten_names_and_the_counts(
    stored, async_session_factory, forty_files
):
    found = await _store(stored, async_session_factory, *forty_files[:25])

    result = await download_files(sample_file_ids=forty_files[:25], user_id=1)

    data = result["data"]
    assert len(data["found"]) == 10 and set(data["found"]) <= set(found)
    assert data["not_found"] == []
    assert (data["found_count"], data["not_found_count"]) == (25, 0)
    assert result["message"] == "File download: retrieved 25 files"
    assert result["_notification_data"]["source_download"] is None
