"""
One composition search at a time per worker, and none that nobody waits for.

The finder is replaced with one the tests hold: it runs until it is told to
finish or its stop check answers True, as the real walk does.
"""

import asyncio
import threading
import time

import pytest

from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.api.new.cheminfo import service
from mascope_tools.composition.exceptions import CompositionSearchStopped


# Generous for a loaded box; nothing here waits this long unless it fails.
WAIT_S = 20


class HeldFinder:
    """A finder that searches until the test lets it finish."""

    def __init__(self):
        self.finish = threading.Event()
        self.running = 0
        self.most_at_once = 0
        self.started: list[float] = []
        self.stopped: list[float] = []

    def __call__(self, mz, config, isotopologue_floor=None, should_stop=None):
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        self.started.append(mz)
        try:
            deadline = time.monotonic() + WAIT_S
            while time.monotonic() < deadline:
                if should_stop():
                    self.stopped.append(mz)
                    raise CompositionSearchStopped("stopped")
                if self.finish.wait(0.005):
                    return []
            raise AssertionError("nobody finished or stopped the search")
        finally:
            self.running -= 1


@pytest.fixture
def finder(monkeypatch):
    held = HeldFinder()
    monkeypatch.setattr(service, "find_compositions", held)
    # A lock of this test's own event loop.
    monkeypatch.setattr(service, "_composition_search_lock", asyncio.Lock())
    yield held
    held.finish.set()


async def _until(condition) -> None:
    async with asyncio.timeout(WAIT_S):
        while not condition():
            await asyncio.sleep(0.005)


def _search(mz: float, client_gone=None) -> asyncio.Task:
    return asyncio.create_task(
        service._search_compositions(mz, None, None, client_gone)
    )


@pytest.mark.asyncio
async def test_searches_take_turns(finder):
    searches = [_search(mz) for mz in (1.0, 2.0, 3.0)]
    await _until(lambda: finder.started)
    await asyncio.sleep(0.05)
    assert finder.started == [1.0]

    finder.finish.set()
    assert await asyncio.gather(*searches) == [[], [], []]
    assert finder.started == [1.0, 2.0, 3.0]
    assert finder.most_at_once == 1


@pytest.mark.asyncio
async def test_a_search_ends_when_its_client_goes_and_the_next_one_runs(finder):
    gone = asyncio.Event()
    abandoned = _search(1.0, gone.wait)
    waiting = _search(2.0)
    await _until(lambda: finder.started)

    gone.set()
    with pytest.raises(ApiException) as raised:
        await asyncio.wait_for(abandoned, WAIT_S)
    assert raised.value.status_code == 499
    assert finder.stopped == [1.0]

    await _until(lambda: finder.started == [1.0, 2.0])
    finder.finish.set()
    assert await waiting == []


@pytest.mark.asyncio
async def test_a_client_that_goes_while_its_search_waits_costs_no_search(finder):
    gone = asyncio.Event()
    running = _search(1.0)
    await _until(lambda: finder.started)
    abandoned = _search(2.0, gone.wait)
    await asyncio.sleep(0)
    gone.set()
    await asyncio.sleep(0.05)

    finder.finish.set()
    assert await running == []
    with pytest.raises(ApiException):
        await asyncio.wait_for(abandoned, WAIT_S)
    assert finder.stopped == [2.0]


@pytest.mark.asyncio
async def test_a_cancelled_call_ends_its_thread(finder):
    """A worker shutting down cancels its tasks; the thread must not outlive them."""
    search = _search(1.0)
    await _until(lambda: finder.started)
    search.cancel()
    with pytest.raises(asyncio.CancelledError):
        await search
    await _until(lambda: finder.stopped == [1.0])


@pytest.mark.asyncio
async def test_the_watch_on_the_client_ends_with_the_search(finder):
    left = asyncio.Event()

    async def client_gone():
        try:
            await asyncio.Event().wait()
        finally:
            left.set()

    finder.finish.set()
    assert await _search(1.0, client_gone) == []
    await asyncio.wait_for(left.wait(), WAIT_S)
