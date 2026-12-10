"""
The headers of an ``HTTPException`` reach the response ``handle_exception`` answers.

Every rate limiter raises ``HTTPException(429, headers={"Retry-After": ...})``.
``handle_exception`` rebuilds the response from the processed exception, and
it used to drop those headers, so no client learned when to retry (#2430).
It now sends them as FastAPI's own handler does: all of them, the status and
the body unchanged.
"""

import json

import pytest
from fastapi import HTTPException, status

from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.lib.exceptions.api_exceptions import handle_exception


# What every JSONResponse carries on its own.
BARE_HEADERS = {"content-length", "content-type"}


def body_without_error_id(response) -> dict:
    """The response body, its per-call random error id taken out."""
    body = json.loads(response.body)
    detail = body.get("detail")
    if isinstance(detail, dict):
        detail.pop("error_id", None)
    return body


def throttled(headers=None) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many requests. Please wait and try again.",
        headers=headers,
    )


def test_http_exception_keeps_its_headers():
    response = handle_exception(throttled({"Retry-After": "42"}), "Request failed")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "42"


def test_every_header_is_kept_not_retry_after_alone():
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized",
        headers={"WWW-Authenticate": "Bearer", "X-Extra": "1"},
    )
    response = handle_exception(exc, "Authorization failed")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.headers["X-Extra"] == "1"


def test_headers_leave_the_status_and_body_alone():
    with_headers = handle_exception(throttled({"Retry-After": "42"}), "Request failed")
    without = handle_exception(throttled(), "Request failed")

    assert with_headers.status_code == without.status_code == 429
    assert body_without_error_id(with_headers) == body_without_error_id(without)


def test_http_exception_without_headers_answers_as_before():
    response = handle_exception(throttled(), "Request failed")

    assert response.status_code == 429
    assert set(response.headers) == BARE_HEADERS


@pytest.mark.parametrize(
    ("exc", "expected_status"),
    [(ValueError("bad value"), 400), (RuntimeError("internal"), 500)],
)
def test_other_exceptions_answer_as_before(exc, expected_status):
    response = handle_exception(exc, "Request failed")

    assert response.status_code == expected_status
    assert set(response.headers) == BARE_HEADERS


@pytest.mark.asyncio
async def test_an_in_body_limiter_reaches_the_client_through_api_route():
    # enforce_user_rate_limit raises inside a route's body, where @api_route
    # answers the exception through handle_exception.
    @api_route(public=True)
    async def handler():
        raise throttled({"Retry-After": "7"})

    response = await handler()

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "7"
