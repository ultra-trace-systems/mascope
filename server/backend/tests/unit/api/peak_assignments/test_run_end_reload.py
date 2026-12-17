"""
Unit tests for the reload a sample's run sends when it ends any way but
completed: failed, cancelled, refused at adoption, or an import abandoned.

Every open view of the batch keeps its own list of the sample's runs, and
*Assign sample* waits while that list holds one in flight. The decorator's
``peak_assignment_reload`` goes out on success only, and only for a run that is
its own process, so a run that failed or was cancelled anywhere else (another
person's, one nested under ingest, one a worker shutdown cancelled) read as
running in those views until the page was reloaded. These pin the run's own
signal: one reload to the batch's room, never in the way of what ended the run.
The success path's reload stays where it was, after the fold.
"""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from mascope_backend.api.lib import api_features, utils
from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.api.new.peak_assignments import (
    batch_reload,
    import_service,
    service,
)


BATCH = "batch-1"
SAMPLE = "si-1"
RUN = "run-1"


class _Events:
    """What reached the database and the socket, in order."""

    def __init__(self):
        self.log = []

    def reloads(self) -> list:
        return [entry for entry in self.log if entry[0] == "reload"]


def _claim(acquired=True):
    @asynccontextmanager
    async def _held(kind, resource_id):
        yield acquired

    return _held


@pytest.fixture
def events(monkeypatch):
    """A run's surroundings stubbed out, the reload recorded where it is sent.

    The batch helper itself runs, so its gate and its room are what is tested.
    """
    log = _Events()

    async def _emit(record_type, room):
        log.log.append(("reload", record_type, room))

    async def _finalize(run_id, status, error=None):
        log.log.append(("finalize", run_id, status))

    sample = SimpleNamespace(
        sample_item_id=SAMPLE, sample_item_name="sample", sample_batch_id=BATCH
    )
    monkeypatch.setattr(batch_reload, "peak_assignment_enabled", lambda: True)
    monkeypatch.setattr(batch_reload, "emit_record_reload", _emit)
    monkeypatch.setattr(service, "_finalize_run", _finalize)
    monkeypatch.setattr(service, "fetch_sample", AsyncMock(return_value=sample))
    monkeypatch.setattr(service, "ineligible_reason", lambda sample: None)
    monkeypatch.setattr(
        service,
        "_create_run",
        AsyncMock(return_value=SimpleNamespace(peak_assignment_run_id=RUN)),
    )
    monkeypatch.setattr(
        service,
        "_adopt_run",
        AsyncMock(return_value=SimpleNamespace(peak_assignment_run_id=RUN)),
    )
    return log


def _stages(monkeypatch, error: BaseException) -> None:
    monkeypatch.setattr(service, "run_stages", AsyncMock(side_effect=error))


@pytest.mark.asyncio
async def test_a_run_that_raises_tells_its_batch_and_keeps_its_error(
    monkeypatch, events
):
    error = RuntimeError("engine broke")
    _stages(monkeypatch, error)

    with pytest.raises(RuntimeError) as raised:
        await service._assign_sample(SAMPLE, process_id="proc-1")

    assert raised.value is error
    assert events.log == [
        ("finalize", RUN, "failed"),
        ("reload", "peak_assignment", BATCH),
    ]


@pytest.mark.asyncio
async def test_a_nested_run_that_fails_tells_its_batch_too(monkeypatch, events):
    """A run under another process (ingest, a batch pass) is never its own
    process, so the decorator sends it nothing: the run's own signal must."""
    _stages(monkeypatch, RuntimeError("engine broke"))

    with pytest.raises(RuntimeError):
        await service._assign_sample(SAMPLE, process_id="child", parent_id="parent")

    assert events.reloads() == [("reload", "peak_assignment", BATCH)]


@pytest.mark.asyncio
async def test_a_cancelled_run_tells_its_batch_and_stays_cancelled(monkeypatch, events):
    _stages(monkeypatch, asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await service._assign_sample(SAMPLE, process_id="proc-1")

    assert events.log == [
        ("finalize", RUN, "cancelled"),
        ("reload", "peak_assignment", BATCH),
    ]


@pytest.mark.asyncio
async def test_the_cancelled_runs_reload_is_under_the_shield(monkeypatch, events):
    """A second cancellation arriving while the run is ended aborts neither the
    terminal write nor the reload after it."""
    _stages(monkeypatch, asyncio.CancelledError())
    finalizing = asyncio.Event()
    release = asyncio.Event()

    async def _slow_finalize(run_id, status, error=None):
        finalizing.set()
        await release.wait()
        events.log.append(("finalize", run_id, status))

    monkeypatch.setattr(service, "_finalize_run", _slow_finalize)

    task = asyncio.create_task(service._assign_sample(SAMPLE, process_id="proc-1"))
    await finalizing.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    # The shielded inner task goes on after the outer one is cancelled.
    for _ in range(10):
        await asyncio.sleep(0)

    assert events.log == [
        ("finalize", RUN, "cancelled"),
        ("reload", "peak_assignment", BATCH),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error", [RuntimeError("engine broke"), asyncio.CancelledError()]
)
async def test_a_reload_that_fails_changes_neither_end(monkeypatch, events, error):
    _stages(monkeypatch, error)

    async def _broken(record_type, room):
        raise ConnectionError("redis gone")

    monkeypatch.setattr(batch_reload, "emit_record_reload", _broken)

    with pytest.raises(type(error)) as raised:
        await service._assign_sample(SAMPLE, process_id="proc-1")

    assert raised.value is error
    assert events.log[0][2] == (
        "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
    )


@pytest.mark.asyncio
async def test_a_failed_terminal_write_still_tells_the_batch(monkeypatch, events):
    """The write's own error is logged and the run's is raised, as before; the
    views read their list again either way."""
    error = RuntimeError("engine broke")
    _stages(monkeypatch, error)
    monkeypatch.setattr(
        service, "_finalize_run", AsyncMock(side_effect=ConnectionError("db gone"))
    )

    with pytest.raises(RuntimeError) as raised:
        await service._assign_sample(SAMPLE, process_id="proc-1")

    assert raised.value is error
    assert events.reloads() == [("reload", "peak_assignment", BATCH)]


@pytest.mark.asyncio
async def test_no_reload_with_the_feature_off(monkeypatch, events):
    _stages(monkeypatch, RuntimeError("engine broke"))
    monkeypatch.setattr(batch_reload, "peak_assignment_enabled", lambda: False)

    with pytest.raises(RuntimeError):
        await service._assign_sample(SAMPLE, process_id="proc-1")

    assert events.reloads() == []


@pytest.mark.asyncio
async def test_an_adopted_run_whose_sample_stopped_being_eligible_tells_its_batch(
    monkeypatch, events
):
    monkeypatch.setattr(service, "ineligible_reason", lambda sample: "no peaks")

    result = await service._assign_sample(SAMPLE, run_id=RUN)

    assert result["status"] == "skipped"
    assert events.log == [
        ("finalize", RUN, "failed"),
        ("reload", "peak_assignment", BATCH),
    ]


@pytest.mark.asyncio
async def test_an_ineligible_sample_with_no_run_sends_nothing_of_its_own(
    monkeypatch, events
):
    """No run was made, so none ended: the skip is the decorator's to report."""
    monkeypatch.setattr(service, "ineligible_reason", lambda sample: "no peaks")

    await service._assign_sample(SAMPLE, process_id="proc-1")

    assert events.log == []


@pytest.mark.asyncio
async def test_a_successful_run_tells_its_batch_once_after_the_fold(
    monkeypatch, events
):
    """The run reads completed while the fold still holds the sample, and a
    launch in that gap is refused: the views are told only once it is folded."""

    async def _fold(sample_item_id):
        events.log.append(("fold", sample_item_id))

    async def _utils_emit(record_type, room):
        events.log.append(("reload", record_type, room))

    async def _keep(ctx):
        return await service.keep_run(ctx)

    ctx = MagicMock()
    ctx.run_id = RUN
    ctx.sample = SimpleNamespace(
        sample_item_id=SAMPLE, sample_item_name="sample", sample_batch_id=BATCH
    )
    ctx.decoy_plan = None
    ctx.search = None
    ctx.fragments.summary = {"ladders": []}
    ctx.progress = AsyncMock()

    async def _run_stages(run_ctx):
        result = await _keep(ctx)
        return SimpleNamespace(result=result)

    monkeypatch.setattr(service, "run_stages", _run_stages)
    monkeypatch.setattr(
        service.run_config, "_record_resolved_profile", AsyncMock(return_value=None)
    )
    model_record = MagicMock()
    monkeypatch.setattr(service, "measurement_model_record", model_record)
    monkeypatch.setattr(service, "scoring_snapshot", MagicMock())
    monkeypatch.setattr(service, "ledger_rows", lambda ctx: ([], [], []))
    monkeypatch.setattr(service, "fold_sample_into_batch_peaks", _fold)
    monkeypatch.setattr(service, "assignment_claim", _claim())
    monkeypatch.setattr(service, "in_flight_run_id", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "move_to_current_versions", AsyncMock())
    monkeypatch.setattr(utils, "_peak_assignment_enabled", lambda: True)
    monkeypatch.setattr(utils, "emit_record_reload", _utils_emit)
    monkeypatch.setattr(api_features, "handle_notifications", AsyncMock())

    result = await service.assign_sample_peaks(
        sample_item_id=SAMPLE, independent_transaction=True, process_id="proc-1"
    )

    assert result["status"] == "success"
    assert events.log == [
        ("finalize", RUN, "completed"),
        ("fold", SAMPLE),
        ("reload", "peak_assignment", [BATCH]),
    ]
    # The run keeps the sample's calibrated window with its model (MAS-1697).
    assert model_record.call_args.kwargs["window"] is ctx.window
    # And its instrument class, R(200) of its width model (MAS-1709).
    assert model_record.call_args.kwargs["instrument_class"] is ctx.instrument_class


@pytest.mark.asyncio
async def test_an_abandoned_import_tells_its_batch(monkeypatch, events):
    sample = SimpleNamespace(
        sample_item_id=SAMPLE, sample_item_name="sample", sample_batch_id=BATCH
    )
    abandoned = {"status": "success", "data": [{"run_status": "abandoned"}]}
    monkeypatch.setattr(import_service, "fetch_sample", AsyncMock(return_value=sample))
    monkeypatch.setattr(import_service, "assignment_claim", _claim())
    monkeypatch.setattr(
        import_service, "_abandon_run", AsyncMock(return_value=abandoned)
    )

    result = await import_service.abandon_import_run(SAMPLE, RUN)

    assert result is abandoned
    assert events.reloads() == [("reload", "peak_assignment", BATCH)]


@pytest.mark.asyncio
async def test_an_import_left_standing_sends_nothing(monkeypatch, events):
    """A refused abandon removed nothing, so no view has anything to read."""
    sample = SimpleNamespace(
        sample_item_id=SAMPLE, sample_item_name="sample", sample_batch_id=BATCH
    )
    monkeypatch.setattr(import_service, "fetch_sample", AsyncMock(return_value=sample))
    monkeypatch.setattr(import_service, "assignment_claim", _claim())
    monkeypatch.setattr(
        import_service,
        "_abandon_run",
        AsyncMock(side_effect=import_service.DuplicateException("not an import")),
    )

    with pytest.raises(ApiException):
        await import_service.abandon_import_run(SAMPLE, RUN)

    assert events.reloads() == []
