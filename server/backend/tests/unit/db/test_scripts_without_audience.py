"""
Tests: the maintenance scripts that remove matches run for nobody.

Each removes its samples' matches with ``match_remove_sample``, the controller
the app runs for a user, which reports a success to the user it ran for. A
script has none, and a notification that finds neither room nor user is
logged at WARNING, as a message lost. Every WARNING goes to error monitoring,
so a run over a server's files filed one event per sample. Run through its
entry point, a script declares that nobody is listening
(``without_audience``).
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_utils import captured_logs

import mascope_signal.peak as m_peak
from mascope_backend.api.controllers.match import match_controller
from mascope_backend.db.scripts import (
    rebuild_stale_peak_stores,
    reconvert_raw_files,
    redetect_tof_borrowed_peaks,
    reflag_orbitrap_weak_peaks,
    reflag_tof_weak_peaks,
)
from mascope_backend.file_converter import reconvert
from mascope_backend.socket.notifications import service as notifications


SAMPLES = ["sample-1", "sample-2"]


@pytest.fixture
def removal(monkeypatch):
    """The real ``match_remove_sample`` and its notifications, with the
    database behind it and the Socket.IO emit stood in for."""
    removed = AsyncMock(
        return_value={"status": "success", "data": {"removed_match_isotopes_count": 1}}
    )
    sample = SimpleNamespace(sample_item_name="A sample", sample_batch_id="batch-1")
    monkeypatch.setattr(
        match_controller, "fetch_sample", AsyncMock(return_value=sample)
    )
    monkeypatch.setattr(match_controller, "remove_matches", removed)
    monkeypatch.setattr(
        match_controller, "update_sample_modified_timestamps", AsyncMock()
    )
    monkeypatch.setattr(notifications, "emit_user_notification", AsyncMock())
    return removed


@pytest.fixture
def detection(monkeypatch):
    """A detection that only runs its step before the write, in the worker
    thread the scripts detect in."""

    def compute_peaks(*_args, before_write, **_kwargs):
        before_write()
        return True

    monkeypatch.setattr(m_peak, "compute_peaks", compute_peaks)


async def _reflag_tof():
    await reflag_tof_weak_peaks.m_reflag.remove_matches(SAMPLES)


async def _reflag_orbitrap():
    await reflag_orbitrap_weak_peaks._remove_matches(SAMPLES)


async def _rebuild():
    """Before the store is written, from the detection's thread."""
    await rebuild_stale_peak_stores._detect_and_write(
        "file", (), lambda: rebuild_stale_peak_stores._remove_matches(SAMPLES)
    )


async def _redetect():
    """Before the store is written, from the detection's thread."""
    await redetect_tof_borrowed_peaks._detect(
        "file", (), lambda: redetect_tof_borrowed_peaks._remove_matches(SAMPLES)
    )


async def _reconvert():
    """Before the store is written, from the detection's thread."""
    await reconvert._write_store(
        "file",
        reconvert.PEAKS,
        (),
        lambda: reconvert.rebuild._remove_matches(SAMPLES),
        on_failure=AsyncMock(),
    )


@pytest.mark.parametrize(
    ("script", "entry", "work"),
    [
        (reflag_tof_weak_peaks, "run", _reflag_tof),
        (reflag_orbitrap_weak_peaks, "run", _reflag_orbitrap),
        (rebuild_stale_peak_stores, "run", _rebuild),
        (redetect_tof_borrowed_peaks, "_main", _redetect),
        (reconvert_raw_files, "run", _reconvert),
    ],
    ids=["reflag_tof", "reflag_orbitrap", "rebuild", "redetect", "reconvert"],
)
def test_a_script_that_removes_matches_files_no_monitoring_event(
    monkeypatch, removal, detection, script, entry, work
):
    monkeypatch.setattr(script, entry, work)
    # The reconversion sets up its logging first, which would drop the capture
    monkeypatch.setattr(
        type(script.runtime.logging), "configure", lambda *_, **__: None
    )

    with captured_logs(level="DEBUG") as records:
        script.main()

    assert removal.await_count == len(SAMPLES)
    said = [r for r in records if "match_remove_sample, status" in r["message"]]
    assert [r["level"].name for r in said] == ["DEBUG"] * len(SAMPLES)
    assert [r["message"] for r in records if r["level"].no >= 30] == []
    # The declaration ends with the run
    assert notifications._without_audience.get() is False
