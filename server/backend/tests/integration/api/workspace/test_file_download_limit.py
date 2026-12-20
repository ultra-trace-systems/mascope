"""
Tests: the download budget of ``POST /api/file/download`` and
``POST /api/file/download/batch``.

A request of many files writes them into one zip in the caller's temp store,
kept for a day, so how often an account may ask bounds the space it can
take. Both routes count every request, one file or many, against the source
data file route's setting (``[backend] raw_download_limit`` per ten minutes),
in a count the two share and that is apart from that route's own
(``test_sample_file_raw_route.py``). The download task is replaced by one that
records its ids: what it writes is ``test_file_raw_download.py``'s.

Fixtures used:
- ``sample_file`` - linked to ``alpha_item`` (ws_alpha, all users are members)
- ``beta_sample_file`` - linked to ``beta_item`` (ws_beta, only owner is member)
- ``alpha_batch`` - in ws_alpha, holding ``alpha_item``
"""

import pytest

from mascope_backend.api.new.file import routes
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


def _files(client, *sample_file_ids):
    return client.post("/api/file/download", json={"sample_file_ids": sample_file_ids})


def _batch(client, batch_id):
    return client.post("/api/file/download/batch", json={"sample_batch_id": batch_id})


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
