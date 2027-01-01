"""
Tests: ``POST /api/cheminfo/mz/query`` beside the worker's other requests.

A composition search can run long. These pin what it leaves alone while it
does - the event loop and the worker's ``db_semaphore`` permits - and that it
ends with its request. The finder is replaced with one that runs until it is
stopped or let go; the sign-in, the session and the middleware are real.
"""

import asyncio
import json
import threading
import time

import pytest
import pytest_asyncio
from sqlalchemy import select

from mascope_backend import db as db_module
from mascope_backend.api.new.cheminfo import service
from mascope_backend.app.fast import fast
from mascope_backend.db import IonizationMechanism
from mascope_backend.db.id import gen_id
from mascope_tools.composition.exceptions import CompositionSearchStopped


ROUTE = "/api/cheminfo/mz/query"
PERMITS = 2
WAIT_S = 20


@pytest_asyncio.fixture
async def mechanism_id(async_session_factory):
    """A stored mechanism's id, added for the test when the database has none."""
    async with async_session_factory() as session:
        found = (await session.execute(select(IonizationMechanism))).scalars().first()
        if found is not None:
            yield found.ionization_mechanism_id
            return
        added = IonizationMechanism(
            ionization_mechanism_id=gen_id(),
            ionization_mechanism_polarity="+",
            ionization_mechanism="[M+H]+",
        )
        session.add(added)
        await session.commit()
        yield added.ionization_mechanism_id
        await session.delete(added)
        await session.commit()


@pytest.fixture
def held_search(monkeypatch):
    """A finder that runs until the test lets it go or the service stops it."""

    class _Held:
        def __init__(self):
            self.started = threading.Event()
            self.finish = threading.Event()
            self.stopped = threading.Event()

        def __call__(self, *args, should_stop, **kwargs):
            self.started.set()
            deadline = time.monotonic() + WAIT_S
            while time.monotonic() < deadline and not self.finish.wait(0.005):
                if should_stop():
                    self.stopped.set()
                    raise CompositionSearchStopped("stopped")
            return []

    held = _Held()
    monkeypatch.setattr(service, "find_compositions", held)
    monkeypatch.setattr(service, "_composition_search_lock", asyncio.Lock())
    yield held
    held.finish.set()


async def _until(event: threading.Event) -> None:
    async with asyncio.timeout(WAIT_S):
        while not event.is_set():
            await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_searches_beyond_the_permits_leave_other_requests_served(
    editor_client, mechanism_id, held_search, monkeypatch
):
    monkeypatch.setattr(db_module, "db_semaphore", asyncio.Semaphore(PERMITS))
    body = {"mz": 180.1, "ionization_mechanism_ids": [mechanism_id]}
    searches = [
        asyncio.create_task(editor_client.post(ROUTE, json=body))
        for _ in range(PERMITS + 1)
    ]
    try:
        await _until(held_search.started)
        # Every search has signed in by now, or would be waiting for a permit.
        await asyncio.sleep(0.2)
        read = await asyncio.wait_for(editor_client.get("/api/workspaces"), WAIT_S / 2)
        assert read.status_code == 200, read.text
        assert not held_search.finish.is_set()
    finally:
        held_search.finish.set()
        answers = await asyncio.wait_for(asyncio.gather(*searches), WAIT_S)

    assert [answer.status_code for answer in answers] == [200] * len(searches)
    # Each permit came back once: not lost, and not given back twice.
    assert db_module.db_semaphore._value == PERMITS


@pytest.mark.asyncio
async def test_a_search_ends_when_its_client_disconnects(
    editor_client, mechanism_id, held_search
):
    """Driven as ASGI: httpx's transport cannot hang up on a request."""
    body = json.dumps({"mz": 180.1, "ionization_mechanism_ids": [mechanism_id]})
    request = editor_client.build_request(
        "POST", ROUTE, content=body, headers={"Content-Type": "application/json"}
    )
    messages: asyncio.Queue = asyncio.Queue()
    messages.put_nowait(
        {"type": "http.request", "body": body.encode(), "more_body": False}
    )
    sent = []

    async def send(message):
        sent.append(message)

    call = asyncio.create_task(
        fast(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": ROUTE,
                "raw_path": ROUTE.encode(),
                "query_string": b"",
                "root_path": "",
                "headers": [(k.lower(), v) for k, v in request.headers.raw],
                "client": ("127.0.0.1", 1),
                "server": ("test", 80),
            },
            messages.get,
            send,
        )
    )
    await _until(held_search.started)
    assert not held_search.stopped.is_set()

    messages.put_nowait({"type": "http.disconnect"})
    await _until(held_search.stopped)
    await asyncio.wait_for(call, WAIT_S)
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] in (
        [],
        [499],
    )
