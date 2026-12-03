"""The batch ledger's reload, sent by the paths that declare none.

A sample deleted or moved, a sample file deleted and a released pin recompute
a batch's peaks outside a background task, so no decorator sends their
reload. They call ``emit_batch_ledger_reload``, which is gated on the opt-in
flag as ``handle_reloads`` is (``test_reload_gating.py``), and which never
raises: the change it reports has already committed.
"""

from unittest.mock import AsyncMock

import pytest
from test_utils import captured_logs  # the tests root, on sys.path

from mascope_backend.api.new.peak_assignments import batch_reload


@pytest.mark.asyncio
async def test_the_reload_goes_to_the_batchs_room(monkeypatch):
    emit = AsyncMock()
    monkeypatch.setattr(batch_reload, "emit_record_reload", emit)
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")

    await batch_reload.emit_batch_ledger_reload("batch-1")

    emit.assert_awaited_once_with(record_type="peak_assignment", room="batch-1")


@pytest.mark.asyncio
async def test_the_reload_is_skipped_when_disabled(monkeypatch):
    emit = AsyncMock()
    monkeypatch.setattr(batch_reload, "emit_record_reload", emit)
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "0")

    await batch_reload.emit_batch_ledger_reload("batch-1")

    emit.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_reload_is_logged_and_not_raised(monkeypatch):
    emit = AsyncMock(side_effect=RuntimeError("socket gone"))
    monkeypatch.setattr(batch_reload, "emit_record_reload", emit)
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")

    with captured_logs("ERROR") as logs:
        await batch_reload.emit_batch_ledger_reload("batch-1")

    [logged] = logs
    assert "peak_assignment_reload" in logged["message"]
    assert "batch-1" in logged["message"]
    assert "socket gone" in str(logged["exception"])
