"""A validator of a query model bound with ``Depends()`` answers as validation.

FastAPI checks each query value's type itself and answers 422, but it builds
a query model bound with ``Depends()`` inside the dependency, outside its own
validation. A ``field_validator`` or ``model_validator`` that raised there
raised pydantic's ``ValidationError`` out of the dependency, a ``ValueError``,
which the ``ValueError`` handler answered 400 with pydantic's dump: the input
value, ``validation error for <Model>`` and a docs URL, in the answer and in
the log. It is answered now as the same failure in a request body is.
"""

import sys

from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel, field_validator, model_validator
from test_utils import captured_logs

from mascope_backend.app.fast import (
    fast,
    validation_exception_handler,
    value_exception_handler,
)


# ``mascope_backend.app`` exports the app object under the module's name.
fast_module = sys.modules[value_exception_handler.__module__]


SECRET = "s3cr3t-input-value"


class RangeQueryParams(BaseModel):
    """A query model whose validators refuse values, as the app's do."""

    name: str | None = None
    low: float | None = None
    high: float | None = None

    @field_validator("name")
    @classmethod
    def refuse_name(cls, value):
        if value is not None and value.startswith("s3cr3t"):
            raise ValueError("name is not one the server knows")
        return value

    @model_validator(mode="after")
    def check_range(self):
        if self.low is not None and self.high is not None and self.high <= self.low:
            raise ValueError("high must be greater than low")
        return self


def _refuse():
    raise ValueError("refused by the dependency")


def _app() -> FastAPI:
    """A route that binds a query model with ``Depends()``, and the real handlers."""
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(ValueError, value_exception_handler)

    @app.get("/range")
    async def _range(query_params: RangeQueryParams = Depends()):
        return query_params.model_dump()

    @app.get("/plain")
    async def _plain(_=Depends(_refuse)):
        return {}

    return app


def test_the_real_app_registers_both_handlers():
    assert fast.exception_handlers.get(ValueError) is value_exception_handler
    assert (
        fast.exception_handlers.get(RequestValidationError)
        is validation_exception_handler
    )


def test_a_field_validator_failure_answers_422_without_the_input():
    response = TestClient(_app()).get("/range", params={"name": SECRET})

    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"error", "detail"}
    assert set(body["detail"]) == {"error_id"}
    assert body["error"] == (
        "Validation error on route GET /range. "
        "Value error, name is not one the server knows"
    )
    for leaked in (SECRET, "errors.pydantic.dev", "validation error for"):
        assert leaked not in response.text


def test_a_model_validator_failure_answers_422_with_its_message():
    response = TestClient(_app()).get("/range", params={"low": 5, "high": 1})

    assert response.status_code == 422
    assert response.json()["error"] == (
        "Validation error on route GET /range. "
        "Value error, high must be greater than low"
    )


def test_the_log_line_holds_the_field_and_message_not_the_input():
    with captured_logs() as records:
        TestClient(_app()).get("/range", params={"name": SECRET})

    lines = [r for r in records if "Validation error on route" in r["message"]]
    assert len(lines) == 1
    line = lines[0]
    assert line["level"].name == "INFO"
    assert line["extra"]["status_code"] == 422
    assert "name: Value error, name is not one the server knows" in line["message"]
    for leaked in (SECRET, "errors.pydantic.dev", "validation error for"):
        assert leaked not in line["message"]
    assert line["exception"] is None


def test_the_errors_handed_on_carry_no_input(monkeypatch):
    handed_on = []
    real = fast_module.handle_exception

    def _spy(exc, *args, **kwargs):
        handed_on.append(exc)
        return real(exc, *args, **kwargs)

    monkeypatch.setattr(fast_module, "handle_exception", _spy)
    TestClient(_app()).get("/range", params={"name": SECRET})

    (exc,) = handed_on
    assert isinstance(exc, RequestValidationError)
    assert [error["loc"] for error in exc.errors()] == [("name",)]
    assert all("input" not in error for error in exc.errors())
    assert SECRET not in str(exc)


def test_a_wrong_query_type_still_answers_422():
    response = TestClient(_app()).get("/range", params={"low": "x"})

    assert response.status_code == 422


def test_a_plain_value_error_from_a_dependency_still_answers_400():
    response = TestClient(_app()).get("/plain")

    assert response.status_code == 400
    assert response.json()["error"] == "Invalid value. refused by the dependency."
