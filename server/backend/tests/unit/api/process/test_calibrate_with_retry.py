"""
Unit tests for ``calibrate_with_retry``.

On an Orbitrap file the retry loop widens the m/z error tolerance until a
poor spectrum yields enough calibration peaks. A TOF file has one attempt, at
its own tolerance (``calibration_attempts``). Tests verify which failures it
retries, and that giving up on a data condition stays below the
error-monitoring threshold (records at WARNING and above are exported; see
mascope_runtime.logging).

All external dependencies are mocked - no DB, file I/O, or Socket.IO required.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from test_utils import captured_logs

from mascope_backend.api.controllers.sample.files.process.service import (
    CALIBRATION_ITERATIONS,
    calibrate_with_retry,
    calibration_attempts,
)
from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.runtime import runtime


_SVC = "mascope_backend.api.controllers.sample.files.process.service"

_SAMPLE = {
    "sample_item_id": "si-001",
    "sample_item_name": "2025-09-20 10:30:00",
    "filename": "Orbion_2025.09.20_test_file.raw",
}

#: A TOF sample: its instrument's name says so, where no file on disk does.
_TOF_SAMPLE = {**_SAMPLE, "filename": "RetryTof_2025.09.20_10h30m00s_test"}

_FEW_PEAKS = ApiException(
    "m/z fitting sample '2025-09-20 10:30:00' warning: Not enough calibration peaks",
    {"data": {"warning": "Not enough calibration peaks", "error": None}},
    200,
)


async def _run(
    side_effect, user_id: int | None = 1, sample: dict = _SAMPLE
) -> tuple[AsyncMock, list]:
    """Run calibrate_with_retry against a mocked calibration, capturing logs.

    Also mocks the failure recorder and the notification emitter so neither a
    database nor a Socket.IO server is needed; the mocks and the return value
    are exposed as attributes on the returned calibrate mock (``recorder`` /
    ``notifier`` / ``result``) for outcome assertions.
    """
    # Without a side effect, a calibration that applied a verified fit.
    calibrate = AsyncMock(
        side_effect=side_effect,
        return_value={"data": {"verified": True, "quality_issues": []}},
    )
    recorder = AsyncMock()
    notifier = AsyncMock()
    with (
        captured_logs() as records,
        patch(f"{_SVC}.calibration_mz_calibrate_sample", calibrate),
        patch(f"{_SVC}._record_calibration_failure", recorder),
        patch(f"{_SVC}.emit_user_notification", notifier),
    ):
        result = await calibrate_with_retry(
            sample=sample, sample_file_id="sf-001", user_id=user_id
        )
    calibrate.recorder = recorder
    calibrate.notifier = notifier
    calibrate.result = result
    return calibrate, records


def _emitted(notifier: AsyncMock):
    """The single UserNotification the emitter mock was handed."""
    assert notifier.await_count == 1
    return notifier.await_args.args[0]


def _monitored(records: list) -> list:
    """Records that would reach error monitoring (WARNING and above)."""
    return [r for r in records if r["level"].no >= runtime.logger.level("WARNING").no]


@pytest.mark.asyncio
async def test_succeeds_without_retrying():
    calibrate, records = await _run(None)

    assert calibrate.await_count == 1
    assert _monitored(records) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [200, 207, 422])
async def test_retryable_statuses_use_every_attempt(status_code):
    """A fit warning or a failed fit is what the widening tolerance targets."""
    calibrate, _ = await _run(
        ApiException("m/z fitting warning: few peaks", {}, status_code)
    )

    assert calibrate.await_count == CALIBRATION_ITERATIONS


@pytest.mark.asyncio
async def test_giving_up_on_a_poor_spectrum_is_not_monitored():
    """Expected data condition, reported to the user through notifications."""
    _, records = await _run(ApiException("m/z fitting warning: few peaks", {}, 200))

    assert _monitored(records) == []
    give_up = [r for r in records if "Gave up m/z calibration" in r["message"]]
    assert len(give_up) == 1
    # The cause travels with the record instead of an empty tail.
    assert "few peaks" in give_up[0]["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [404, 500, 503])
async def test_faults_stop_the_loop_and_are_monitored(status_code):
    """A wider tolerance cannot clear these, so do not spend attempts on them."""
    calibrate, records = await _run(ApiException("Database failed", {}, status_code))

    assert calibrate.await_count == 1
    monitored = _monitored(records)
    assert len(monitored) == 1
    assert monitored[0]["level"].name == "ERROR"
    assert monitored[0]["exception"] is not None
    assert "Database failed" in monitored[0]["message"]


def _tolerances(answer):
    """A calibration that answers every attempt so, and the tolerance and
    refine window of each attempt it was asked for."""
    calls = []

    async def calibrate(**kwargs):
        params = kwargs["mz_calibration_params"]
        calls.append((params.mz_error_tolerance, params.refine_window))
        if isinstance(answer, Exception):
            raise answer
        return answer

    return calibrate, calls


@pytest.mark.asyncio
async def test_tolerance_doubles_between_attempts():
    """An Orbitrap file: 5 to 320 ppm, the refine window kept wider."""
    calibrate, calls = _tolerances(
        ApiException("m/z fitting warning: few peaks", {}, 200)
    )

    await _run(calibrate)

    assert calls == [
        (5.0, 50),
        (10.0, 50),
        (20.0, 50),
        (40.0, 50),
        (80.0, 81.0),
        (160.0, 161.0),
        (320.0, 321.0),
    ]
    assert len(calls) == CALIBRATION_ITERATIONS


def test_a_tof_file_has_one_attempt_and_an_orbitrap_file_seven():
    assert calibration_attempts(_TOF_SAMPLE["filename"]) == 1
    assert calibration_attempts(_SAMPLE["filename"]) == CALIBRATION_ITERATIONS == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [200, 207, 422])
async def test_a_tof_file_is_fitted_at_its_own_tolerance_only(status_code):
    """A wider tolerance would only let a wrong peak pass as a calibrant
    (``calibration_attempts``): a TOF file that finds too few gives up at
    once, at the 15 ppm it was fitted at."""
    calibrate, calls = _tolerances(
        ApiException("m/z fitting warning: few peaks", {}, status_code)
    )

    mock, records = await _run(calibrate, sample=_TOF_SAMPLE)

    assert calls == [(15.0, 100)]
    assert mock.result.verified is False
    assert mock.result.fault is False
    mock.recorder.assert_awaited_once()
    assert mock.recorder.await_args.kwargs == {
        "attempts": 1,
        "mz_error_tolerance": 15.0,
    }
    assert not [r for r in records if "retrying" in r["message"]]
    assert _monitored(records) == []


@pytest.mark.asyncio
async def test_a_tof_give_up_claims_no_attempts_and_no_wider_tolerance():
    calibrate, records = await _run(_FEW_PEAKS, sample=_TOF_SAMPLE)

    assert calibrate.result.reason == (
        "The m/z calibration failed: Not enough calibration peaks."
    )
    notification = _emitted(calibrate.notifier)
    assert notification.status == "warning"
    assert notification.parent_id is None
    assert notification.message == (
        "Could not m/z calibrate sample '2025-09-20 10:30:00': Not enough "
        "calibration peaks. Matching and peak assignment were skipped for it."
    )
    (give_up,) = [r for r in records if "Gave up m/z calibration" in r["message"]]
    assert "at m/z error tolerance 15 for" in give_up["message"]


@pytest.mark.asyncio
async def test_a_tof_fit_at_the_first_attempt_is_applied_as_before():
    calibrate, calls = _tolerances({"data": {"verified": True}})

    mock, _ = await _run(calibrate, sample=_TOF_SAMPLE)

    assert calls == [(15.0, 100)]
    assert mock.result.verified is True
    mock.recorder.assert_not_awaited()


@pytest.mark.asyncio
async def test_success_is_verified_and_records_nothing():
    calibrate, _ = await _run(None)

    assert calibrate.result.verified is True
    assert calibrate.result.reason is None
    calibrate.recorder.assert_not_awaited()


@pytest.mark.asyncio
async def test_give_up_records_failure_and_is_not_verified():
    """The persisted marker is what makes the failure visible in the UI."""
    calibrate, _ = await _run(ApiException("m/z fitting warning: few peaks", {}, 200))

    assert calibrate.result.verified is False
    calibrate.recorder.assert_awaited_once()
    kwargs = calibrate.recorder.await_args.kwargs
    assert calibrate.recorder.await_args.args[0] == "sf-001"
    assert kwargs["attempts"] == CALIBRATION_ITERATIONS


@pytest.mark.asyncio
async def test_fault_records_failure_and_is_not_verified():
    calibrate, _ = await _run(ApiException("Database failed", {}, 500))

    assert calibrate.result.verified is False
    assert calibrate.result.reason == "The m/z calibration failed: Database failed."
    calibrate.recorder.assert_awaited_once()
    assert calibrate.recorder.await_args.kwargs["attempts"] == 1


@pytest.mark.asyncio
async def test_give_up_emits_one_summary_notification():
    """One report for the whole loop, not one per attempt per nesting level.

    The nested controllers stay quiet for a dependent task, so this summary is
    the only notice the user gets - the pipeline's own notification reports
    plain success for the file.
    """
    calibrate, _ = await _run(_FEW_PEAKS)

    notification = _emitted(calibrate.notifier)
    assert notification.status == "warning"
    # Parent-less, or the frontend logs it without ever displaying it.
    assert notification.parent_id is None
    assert notification.type == "mz_calibration"
    assert calibrate.notifier.await_args.kwargs["user_id"] == 1
    assert _SAMPLE["sample_item_name"] in notification.message
    assert f"after {CALIBRATION_ITERATIONS} attempts" in notification.message
    assert "Not enough calibration peaks" in notification.message
    # The consequence no per-attempt warning ever mentioned.
    assert "skipped" in notification.message


@pytest.mark.asyncio
async def test_fault_emits_one_error_notification():
    """A fault stops at the first attempt, so no attempt count is claimed."""
    calibrate, _ = await _run(ApiException("Database failed", {}, 500))

    notification = _emitted(calibrate.notifier)
    assert notification.status == "error"
    assert "after" not in notification.message
    assert "Database failed" in notification.message


@pytest.mark.asyncio
async def test_success_emits_no_summary():
    calibrate, _ = await _run(None)

    calibrate.notifier.assert_not_awaited()


@pytest.mark.asyncio
async def test_summary_skipped_without_a_user():
    """Nobody to notify: emit_user_notification rejects an empty audience."""
    calibrate, _ = await _run(
        ApiException("m/z fitting warning: few peaks", {}, 200), user_id=None
    )

    assert calibrate.result.verified is False
    calibrate.notifier.assert_not_awaited()


def _applied(verified: bool):
    """A calibration that applied a fit, with the verdict stamped on it."""
    issues = (
        []
        if verified
        else [
            {
                "code": "points",
                "message": (
                    "Fitted on 1 calibration point but moved the m/z axis by "
                    "78.40 ppm; below 3 points a correction of at most 5 ppm "
                    "is trusted."
                ),
            }
        ]
    )
    return lambda **_: {"data": {"verified": verified, "quality_issues": issues}}


@pytest.mark.asyncio
async def test_a_verified_fit_is_verified():
    calibrate, _ = await _run(_applied(True))

    assert calibrate.result.verified is True
    calibrate.notifier.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_fit_below_the_bar_is_not_verified_and_not_retried():
    """A wider tolerance only admits worse calibrants, so it is not tried."""
    calibrate, records = await _run(_applied(False))

    assert calibrate.result.verified is False
    assert calibrate.result.reason.startswith(
        "The m/z calibration is below the quality bar: Fitted on 1 calibration point"
    )
    assert calibrate.await_count == 1
    # The applied fit is its own record; no failure marker over it.
    calibrate.recorder.assert_not_awaited()
    assert _monitored(records) == []


@pytest.mark.asyncio
async def test_a_fit_below_the_bar_is_reported_with_its_reasons():
    calibrate, _ = await _run(_applied(False))

    notification = _emitted(calibrate.notifier)
    assert notification.status == "warning"
    assert notification.parent_id is None
    assert "Fitted on 1 calibration point" in notification.message
    assert "skipped" in notification.message


@pytest.mark.asyncio
async def test_a_give_up_says_why_in_the_calibrations_own_words():
    """The file's record may keep an earlier fit, so the reason travels here."""
    calibrate, _ = await _run(
        ApiException(
            "m/z fitting sample '2025-09-20 10:30:00' warning: "
            "Not enough calibration peaks",
            {"data": {"warning": "Not enough calibration peaks.", "error": None}},
            200,
        )
    )

    assert calibrate.result.reason == (
        "The m/z calibration failed: Not enough calibration peaks."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "returned",
    [None, {"data": {}}, {"data": {"quality_issues": []}}],
    ids=["nothing", "no data", "no verdict"],
)
async def test_a_result_without_a_verdict_is_not_verified(returned):
    """A step with no parent reports a fit's warning and returns nothing, and
    that once read as a verified fit: the sample was matched on an axis no
    calibration had checked."""
    calibrate, records = await _run(lambda **_: returned)

    assert calibrate.result.verified is False
    assert calibrate.result.reason == (
        "The m/z calibration ended without a verified fit."
    )
    assert calibrate.await_count == 1
    # Not a data condition but a caller that lost the warning: monitored.
    assert [r["level"].name for r in _monitored(records)] == ["WARNING"]


@pytest.mark.asyncio
async def test_a_withheld_fit_ends_the_loop_with_nothing_recorded():
    """A caller that turned the fit down (``before_apply``) wants no wider
    tolerance and no failure marker: nothing of the file changed."""
    calibrate, records = await _run_with(
        AsyncMock(return_value={"data": {"withheld": True}})
    )

    assert calibrate.await_count == 1
    assert calibrate.result.withheld is True
    assert calibrate.result.verified is False
    calibrate.recorder.assert_not_awaited()
    calibrate.notifier.assert_not_awaited()
    assert _monitored(records) == []


@pytest.mark.asyncio
async def test_the_caller_last_word_reaches_the_calibration():
    async def last_word(fit):
        return True

    calibrate = AsyncMock(return_value={"data": {"verified": True}})
    with (
        patch(f"{_SVC}.calibration_mz_calibrate_sample", calibrate),
        patch(f"{_SVC}._record_calibration_failure", AsyncMock()),
    ):
        await calibrate_with_retry(
            sample=_SAMPLE, sample_file_id="sf-001", before_apply=last_word
        )

    assert calibrate.await_args.kwargs["before_apply"] is last_word


@pytest.mark.asyncio
async def test_only_a_fault_says_it_is_one():
    """A fault may clear on a later attempt, a spectrum's failure will not:
    the re-calibration runner tries the one again and lists the other."""
    fault, _ = await _run(ApiException("Database failed", {}, 500))
    given_up, _ = await _run(ApiException("m/z fitting warning: few peaks", {}, 200))
    fitted, _ = await _run(None)

    assert fault.result.fault is True
    assert given_up.result.fault is False
    assert fitted.result.fault is False


def test_the_tolerance_widens_and_the_refine_window_follows_it():
    from mascope_backend.api.controllers.sample.files.process.service import (
        widen_mz_error_tolerance,
    )

    params = SimpleNamespace(mz_error_tolerance=15.0, refine_window=100)
    seen = []
    for _ in range(4):
        widen_mz_error_tolerance(params)
        seen.append((params.mz_error_tolerance, params.refine_window))

    # The window stays wider than the tolerance once the tolerance reaches it
    assert seen == [(30.0, 100), (60.0, 100), (120.0, 121.0), (240.0, 241.0)]


async def _run_with(calibrate: AsyncMock):
    """``_run`` with a calibration mock of the test's own."""
    recorder = AsyncMock()
    notifier = AsyncMock()
    with (
        captured_logs() as records,
        patch(f"{_SVC}.calibration_mz_calibrate_sample", calibrate),
        patch(f"{_SVC}._record_calibration_failure", recorder),
        patch(f"{_SVC}.emit_user_notification", notifier),
    ):
        result = await calibrate_with_retry(
            sample=_SAMPLE, sample_file_id="sf-001", user_id=1
        )
    calibrate.recorder = recorder
    calibrate.notifier = notifier
    calibrate.result = result
    return calibrate, records
