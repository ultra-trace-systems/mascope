"""
A file-converter event that names no user is dropped with one warning.

The user is the one the event's notification goes to. With none,
``emit_user_notification`` would raise, and the ``file_converter_socket_auth``
wrapper would log the ValueError at ERROR with its traceback on every such
event.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from test_utils import captured_logs

# mascope_backend.socket.auth and mascope_backend.api.new.auth import each
# other; the application boots through the api side, so do the same here.
import mascope_backend.api.new.auth  # noqa: F401
from mascope_backend.socket.events.handlers.file_converter import conversion
from mascope_runtime.logging import SENTRY_FINGERPRINT


_MODULE = "mascope_backend.socket.events.handlers.file_converter.conversion"
_DECORATORS = "mascope_backend.socket.auth.decorators"

_FILE = {"instrument": "ORBI-1", "filename": "a.raw"}
_PEAKS = {"filename": "a.raw", "sample_file_id": "sf-1", "process_id": "p-1"}

_EVENTS = [
    (
        conversion.file_processing_error,
        "file_processing_error",
        {**_FILE, "error": "boom"},
    ),
    (
        conversion.file_processing_progress,
        "file_processing_progress",
        {**_FILE, "progress": 50.0},
    ),
    (conversion.file_processing_success, "file_processing_success", dict(_FILE)),
    (
        conversion.peak_detection_progress,
        "peak_detection_progress",
        {**_PEAKS, "progress": 40},
    ),
    (conversion.peak_detection_complete, "peak_detection_complete", dict(_PEAKS)),
    (
        conversion.peak_detection_warning,
        "peak_detection_warning",
        {**_PEAKS, "message": "blank"},
    ),
    (
        conversion.peak_detection_error,
        "peak_detection_error",
        {**_PEAKS, "error": "boom"},
    ),
]


async def _emit(handler, payload):
    """Call a handler through its file_converter_socket_auth wrapper with a
    valid editor token.

    :return: The emit_user_notification mock and the captured log records.
    """
    validate = AsyncMock(
        return_value=SimpleNamespace(username="converter", role_id=200)  # editor
    )
    with (
        patch(f"{_DECORATORS}.validate_service_access_token", validate),
        patch(f"{_MODULE}.emit_user_notification", new_callable=AsyncMock) as emit,
        captured_logs() as records,
    ):
        await handler("sid-converter", {**payload, "access_token": "token"})
    validate.assert_awaited_once()
    return emit, records


@pytest.mark.asyncio
@pytest.mark.parametrize("user_id", [None, 0, "missing"])
@pytest.mark.parametrize("handler, event, payload", _EVENTS)
async def test_an_event_with_no_user_warns_and_emits_nothing(
    handler, event, payload, user_id
):
    payload = dict(payload)
    if user_id != "missing":
        payload["user_id"] = user_id

    emit, records = await _emit(handler, payload)

    emit.assert_not_awaited()
    assert [r["level"].name for r in records if r["level"].no >= 30] == ["WARNING"]
    (warning,) = [r for r in records if r["level"].name == "WARNING"]
    assert event in warning["message"]
    assert "a.raw" in warning["message"]
    if "sample_file_id" in payload:
        assert "sf-1" in warning["message"]
    assert warning["extra"][SENTRY_FINGERPRINT] == [
        f"file-converter-event-no-user:{event}"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("handler, event, payload", _EVENTS)
async def test_an_event_with_a_user_notifies_that_user(handler, event, payload):
    emit, records = await _emit(handler, {**payload, "user_id": 7})

    emit.assert_awaited_once()
    assert emit.await_args.kwargs["user_id"] == 7
    assert emit.await_args.kwargs["notification"].data["filename"] == "a.raw"
    assert not [r for r in records if r["level"].no >= 30]
