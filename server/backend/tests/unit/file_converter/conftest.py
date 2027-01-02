"""Fixtures for tests that convert a whole file.

The conversion is the real one, into a filestore of its own: the props, the
instrument functions, the peaks and the files are made as in the converter.
Only the server is a stub, which accepts every record and keeps what it was
sent.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

import mascope_backend.file_converter.base_processor as base_processor
import mascope_file.name as m_name
from mascope_backend.file_converter import api


@pytest.fixture
def filestore(tmp_path, monkeypatch) -> Path:
    """A filestore of its own, so no test reads or writes a real one."""
    root = tmp_path / "filestore"
    root.mkdir()
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(root))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return root


@pytest.fixture
def server(filestore, monkeypatch) -> SimpleNamespace:
    """A server that accepts every record.

    ``records`` holds the ``(route, body)`` of each request it was sent, and
    ``events`` each ``(event, data)`` the converter emitted. ``client`` is the
    socket client to make a processor with; every file has an upload
    registered, which reported no time zone.
    """
    records, events = [], []

    def accept(_method, url, *, json, **_kwargs):
        route = url.rsplit("/api/", 1)[1]
        records.append((route, json))
        data = {"instrument_function_id": "a-function", "sample_file_id": "a-file"}
        return SimpleNamespace(
            status_code=201, text="", json=lambda: {"data": data, "results": 1}
        )

    monkeypatch.setattr(api, "_request_with_retry", accept)
    monkeypatch.setattr(base_processor, "fetch_lender", lambda *_: None)
    context = SimpleNamespace(access_token="uploader-token")
    client = SimpleNamespace(
        emit=lambda event, data: events.append((event, data)),
        context_manager=SimpleNamespace(
            get_context=lambda _name: context, clear_context=lambda _name: None
        ),
    )
    return SimpleNamespace(client=client, records=records, events=events)
