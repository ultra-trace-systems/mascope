"""
Tests: the download budget of ``POST /api/file/download``,
``POST /api/file/download/batch`` and ``POST /api/file/mzml``, and the
one-query access check of the two routes that take a list of file ids.

A request of many files writes them into one zip in the caller's temp store,
kept for a day, and an export writes its mzML there, so how often an account
may ask bounds the space it can take. The three routes count every request,
one file or many, against the source data file route's setting
(``[backend] raw_download_limit`` per ten minutes), in a count the three share
and that is apart from that route's own (``test_sample_file_raw_route.py``).
The download and export tasks are replaced by ones that record their ids:
what they write is ``test_file_raw_download.py``'s and
``test_file_mzml_export.py``'s, the export's free-disk floor included.

Fixtures used:
- ``sample_file`` - linked to ``alpha_item`` (ws_alpha, all users are members)
- ``beta_sample_file`` - linked to ``beta_item`` (ws_beta, only owner is member)
- ``alpha_batch`` - in ws_alpha, holding ``alpha_item``
"""

import pytest
from sqlalchemy import event

from mascope_backend.api.new.auth.exceptions import ForbiddenAccessException
from mascope_backend.api.new.file import routes
from mascope_backend.api.new.workspaces.dependencies import (
    check_sample_file_access_bulk,
)
from mascope_backend.runtime import runtime
from mascope_backend.socket.storage import redis_storage_client


class _InMemoryRedis:
    """The Redis commands the rate limiter uses, over a plain dict."""

    def __init__(self):
        self.values: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.values[key] = self.values.get(key, 0) + 1
        return self.values[key]

    async def expire(self, key: str, seconds: int, nx: bool = False) -> bool:
        return True

    async def exists(self, *keys: str) -> int:
        # Asked of every cookie: none of these sessions was signed out.
        return 0

    async def ttl(self, key: str) -> int:
        return 60


@pytest.fixture(autouse=True)
def limiter(monkeypatch) -> _InMemoryRedis:
    """A limiter of this test's own: the shared Redis keeps a window across
    runs, and a run soon after another would start part way into it."""
    stub = _InMemoryRedis()
    monkeypatch.setattr(redis_storage_client, "_client", stub)
    return stub


@pytest.fixture(autouse=True)
def downloads(monkeypatch):
    """Record the sample file ids each download task is started with."""
    started: list[list[str]] = []

    async def record(sample_file_ids, **_kwargs):
        started.append(sample_file_ids)

    monkeypatch.setattr(routes, "download_files", record)
    return started


@pytest.fixture(autouse=True)
def exports(monkeypatch):
    """Record the ids each mzML export task is started with."""
    started: list[tuple[list[str], list[str]]] = []

    async def record(sample_file_ids, sample_item_ids, **_kwargs):
        started.append((sample_file_ids, sample_item_ids))

    monkeypatch.setattr(routes, "export_mzml", record)
    return started


def _files(client, *sample_file_ids):
    return client.post("/api/file/download", json={"sample_file_ids": sample_file_ids})


def _batch(client, batch_id):
    return client.post("/api/file/download/batch", json={"sample_batch_id": batch_id})


def _mzml(client, sample_file_ids=(), sample_item_ids=()):
    return client.post(
        "/api/file/mzml",
        json={
            "sample_file_ids": list(sample_file_ids),
            "sample_item_ids": list(sample_item_ids),
        },
    )


@pytest.mark.asyncio
async def test_a_files_request_past_the_limit_is_told_to_wait(
    guest_client, sample_file, alpha_item, downloads, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 2)

    answers = [await _files(guest_client, sample_file) for _ in range(3)]

    assert [resp.status_code for resp in answers] == [202, 202, 429]
    assert answers[-1].headers["Retry-After"] == "60"
    # The refused request starts no download.
    assert len(downloads) == 2


@pytest.mark.asyncio
async def test_a_batch_request_past_the_limit_is_told_to_wait(
    guest_client, alpha_batch, alpha_item, downloads, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 2)

    answers = [await _batch(guest_client, alpha_batch) for _ in range(3)]

    assert [resp.status_code for resp in answers] == [202, 202, 429]
    assert answers[-1].headers["Retry-After"] == "60"
    assert len(downloads) == 2


@pytest.mark.asyncio
async def test_the_two_routes_share_one_count(
    guest_client, sample_file, alpha_batch, alpha_item, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 2)

    first = await _files(guest_client, sample_file)
    second = await _batch(guest_client, alpha_batch)
    files_again = await _files(guest_client, sample_file)
    batch_again = await _batch(guest_client, alpha_batch)

    assert [r.status_code for r in (first, second, files_again, batch_again)] == [
        202,
        202,
        429,
        429,
    ]


@pytest.mark.asyncio
async def test_the_count_is_its_own_and_leaves_the_raw_routes_alone(
    guest_client, sample_file, alpha_batch, alpha_item, limiter
):
    await _files(guest_client, sample_file)
    await _batch(guest_client, alpha_batch)

    # One key, of the download routes' own scope, for this account: nothing
    # counted under the source data file route's `sample-file-raw`.
    [key] = limiter.values
    assert key.startswith(f"mascope:ratelimit:{routes.RAW_BUNDLE_SCOPE}:user:")
    assert not key.startswith("mascope:ratelimit:sample-file-raw:")
    assert limiter.values[key] == 2


@pytest.mark.asyncio
async def test_a_request_of_many_files_counts_once(
    acq_guest_client, sample_file, beta_sample_file, limiter
):
    await _files(acq_guest_client, sample_file, beta_sample_file)

    assert list(limiter.values.values()) == [1]


@pytest.mark.asyncio
async def test_a_request_is_counted_before_its_access_check(
    guest_client, beta_sample_file, beta_item, downloads, monkeypatch
):
    # A request refused for access counts too, as on the source data file
    # route: once over the budget the account learns nothing about the file.
    monkeypatch.setattr(runtime.config, "raw_download_limit", 1)

    refused = await _files(guest_client, beta_sample_file)
    again = await _files(guest_client, beta_sample_file)

    assert (refused.status_code, again.status_code) == (403, 429)
    assert downloads == []


@pytest.mark.asyncio
async def test_a_batch_request_is_counted_before_its_access_check(
    guest_client, beta_batch, beta_item, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 1)

    refused = await _batch(guest_client, beta_batch)
    again = await _batch(guest_client, beta_batch)

    assert (refused.status_code, again.status_code) == (403, 429)


@pytest.mark.asyncio
async def test_the_limit_is_counted_per_account(
    guest_client, admin_client, sample_file, alpha_item, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 1)

    first = await _files(guest_client, sample_file)
    other = await _files(admin_client, sample_file)
    again = await _files(guest_client, sample_file)

    assert (first.status_code, other.status_code, again.status_code) == (
        202,
        202,
        429,
    )


@pytest.mark.asyncio
async def test_a_limit_of_zero_counts_nothing(
    guest_client, sample_file, alpha_batch, alpha_item, limiter, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 0)

    answers = [await _files(guest_client, sample_file) for _ in range(3)]
    answers += [await _batch(guest_client, alpha_batch) for _ in range(3)]

    assert {resp.status_code for resp in answers} == {202}
    assert limiter.values == {}


# ============= The mzML export counts in the same budget =============


@pytest.mark.asyncio
async def test_an_export_past_the_limit_is_told_to_wait(
    guest_client, sample_file, alpha_item, exports, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 2)

    answers = [await _mzml(guest_client, [sample_file]) for _ in range(3)]

    assert [resp.status_code for resp in answers] == [202, 202, 429]
    assert answers[-1].headers["Retry-After"] == "60"
    # The refused request starts no export.
    assert len(exports) == 2


@pytest.mark.asyncio
async def test_an_export_shares_the_download_routes_count(
    guest_client, sample_file, alpha_batch, alpha_item, limiter, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 3)

    answers = [
        await _files(guest_client, sample_file),
        await _batch(guest_client, alpha_batch),
        await _mzml(guest_client, sample_item_ids=[alpha_item]),
        await _files(guest_client, sample_file),
        await _mzml(guest_client, [sample_file]),
    ]

    assert [resp.status_code for resp in answers] == [202, 202, 202, 429, 429]
    [key] = limiter.values
    assert key.startswith(f"mascope:ratelimit:{routes.RAW_BUNDLE_SCOPE}:user:")


@pytest.mark.asyncio
async def test_an_export_of_many_ids_counts_once(
    acq_guest_client, sample_file, beta_sample_file, alpha_item, limiter
):
    await _mzml(acq_guest_client, [sample_file, beta_sample_file])

    assert list(limiter.values.values()) == [1]


@pytest.mark.asyncio
async def test_an_export_is_counted_before_its_access_check(
    guest_client, beta_sample_file, beta_item, exports, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 1)

    refused = await _mzml(guest_client, [beta_sample_file])
    again = await _mzml(guest_client, [beta_sample_file])

    assert (refused.status_code, again.status_code) == (403, 429)
    assert exports == []


@pytest.mark.asyncio
async def test_a_limit_of_zero_counts_no_export(
    guest_client, sample_file, alpha_item, limiter, monkeypatch
):
    monkeypatch.setattr(runtime.config, "raw_download_limit", 0)

    answers = [await _mzml(guest_client, [sample_file]) for _ in range(3)]

    assert {resp.status_code for resp in answers} == {202}
    assert limiter.values == {}


# ============= A list of file ids is checked in one query =============


@pytest.fixture
def file_reads(async_engine):
    """The statements sent that read the ``sample_file`` table itself."""
    sent: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "\nFROM sample_file \n" in statement or statement.rstrip().endswith(
            "FROM sample_file"
        ):
            sent.append(statement)

    event.listen(async_engine.sync_engine, "before_cursor_execute", capture)
    yield sent
    event.remove(async_engine.sync_engine, "before_cursor_execute", capture)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["download", "mzml"])
async def test_a_list_with_one_foreign_file_is_refused_in_one_query(
    guest_client,
    sample_file,
    beta_sample_file,
    alpha_item,
    beta_item,
    downloads,
    exports,
    file_reads,
    route,
):
    # The guest reads sample_file through ws_alpha, not beta_sample_file: the
    # list is refused, and its files are looked up once, not once per id.
    ids = [sample_file, beta_sample_file]
    post = (
        _files(guest_client, *ids) if route == "download" else _mzml(guest_client, ids)
    )

    resp = await post

    assert resp.status_code == 403
    assert len(file_reads) == 1, file_reads
    assert "= ANY" in file_reads[0]
    assert downloads == [] and exports == []


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["download", "mzml"])
async def test_a_list_of_files_held_through_a_sample_is_admitted(
    guest_client, sample_file, alpha_item, downloads, exports, route
):
    # Held only through a sample in ws_alpha, not the instrument workspace:
    # the item path of the single check still admits it in the bulk one.
    post = (
        _files(guest_client, sample_file, sample_file)
        if route == "download"
        else _mzml(guest_client, [sample_file, sample_file])
    )

    assert (await post).status_code == 202
    assert len(downloads) + len(exports) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["download", "mzml"])
async def test_an_id_that_names_no_file_is_refused(
    guest_client, sample_file, alpha_item, route
):
    ids = [sample_file, "nosuchfile000000"]
    post = (
        _files(guest_client, *ids) if route == "download" else _mzml(guest_client, ids)
    )

    assert (await post).status_code == 403


#: More ids than the driver takes parameters in one query (32767): a list
#: bound as ``IN (...)`` would fail there and answer 500.
MANY = 40_000


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["download", "mzml"])
async def test_a_list_past_the_drivers_parameter_limit_is_checked(
    guest_client, sample_file, alpha_item, route
):
    ids = [sample_file] + [f"nosuch{n:010d}" for n in range(MANY)]
    post = (
        _files(guest_client, *ids) if route == "download" else _mzml(guest_client, ids)
    )

    # Refused for the ids that name no file, not failed in the driver.
    assert (await post).status_code == 403


@pytest.mark.asyncio
async def test_a_sample_list_past_the_drivers_parameter_limit_is_checked(
    guest_client, alpha_item, exports
):
    # The ids that name no sample resolve to no workspace; the one that does
    # is ws_alpha's, which the guest reads, and the export starts.
    ids = [alpha_item] + [f"nosuch{n:010d}" for n in range(MANY)]

    resp = await _mzml(guest_client, sample_item_ids=ids)

    assert resp.status_code == 202
    assert len(exports) == 1


@pytest.mark.asyncio
async def test_the_item_check_takes_a_list_past_the_drivers_parameter_limit(
    test_users, sample_file, alpha_item
):
    # The item path of the bulk check, reached by the files whose instrument
    # workspace refuses: bound as one array, a list of any length is asked in
    # one query, and the files no sample of the guest's holds refuse it.
    ids = [sample_file] + [f"nosuch{n:010d}" for n in range(MANY)]

    await check_sample_file_access_bulk([sample_file], test_users["guest"], "guest")
    with pytest.raises(ForbiddenAccessException):
        await check_sample_file_access_bulk(ids, test_users["guest"], "guest")
