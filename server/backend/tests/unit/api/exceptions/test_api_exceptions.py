"""
Unit tests for API exception processing.

Focus: error responses must never leak internal details to clients.
Tracebacks and raw messages of unexpected exceptions stay in the server
logs, correlated to the response through an opaque ``error_id``.
"""

import json
import uuid

import pandas as pd
import pytest
from asyncpg.exceptions import CannotConnectNowError, TooManyConnectionsError
from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from test_utils import captured_logs

from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    api_e_response_json,
    compose_user_message,
    handle_exception,
    is_expected_client_error,
    process_exception,
)
from mascope_backend.runtime import runtime
from mascope_runtime.logging import SENTRY_FINGERPRINT


def _raise_and_process(exc: Exception, context: str = "Test context") -> ApiException:
    """Process an exception from inside an except block, as production code does."""
    try:
        raise exc
    except Exception as e:
        return process_exception(e, context)


class TestProcessExceptionDoesNotLeakInternals:
    def test_unexpected_exception_detail_is_opaque(self):
        secret_path = "/app/.runtime/env/data/temp/secret-file"
        api_exc = _raise_and_process(FileNotFoundError(2, "No such file", secret_path))

        serialized = json.dumps(api_exc.tech_message)
        assert "traceback" not in serialized.lower()
        assert secret_path not in serialized
        assert set(api_exc.tech_message) == {"error_id"}
        assert len(api_exc.tech_message["error_id"]) == 32

    def test_unexpected_exception_user_message_is_generic(self):
        secret_path = "/app/.runtime/env/data/temp/secret-file"
        api_exc = _raise_and_process(FileNotFoundError(2, "No such file", secret_path))

        assert api_exc.status_code == 500
        assert secret_path not in api_exc.user_message
        assert api_exc.user_message.startswith("Test context. Unexpected error")
        # The message carries a short reference to the logged error_id so the
        # user can quote it to support.
        assert f"(ref: {api_exc.tech_message['error_id'][:8]})" in api_exc.user_message

    def test_response_json_contains_no_traceback(self):
        try:
            raise KeyError("internal_column_name")
        except Exception as e:
            response = handle_exception(e, "Test context")

        body = json.loads(response.body)
        assert response.status_code == 500
        assert "traceback" not in json.dumps(body).lower()
        assert list(body["detail"]) == ["error_id"]

    def test_api_exception_payload_is_preserved(self):
        payload = {"skipped_items": ["a", "b"]}
        api_exc = _raise_and_process(
            ApiException("Partial success", payload, status_code=207)
        )

        assert api_exc.status_code == 207
        assert api_exc.user_message == "Partial success"
        assert api_exc.tech_message["skipped_items"] == ["a", "b"]
        assert "error_id" in api_exc.tech_message
        assert "traceback" not in api_exc.tech_message

    def test_value_error_keeps_validation_message(self):
        api_exc = _raise_and_process(ValueError("mz must be positive"))

        assert api_exc.status_code == 400
        assert "mz must be positive" in api_exc.user_message
        assert set(api_exc.tech_message) == {"error_id"}

    def test_attribute_error_message_is_generic(self):
        api_exc = _raise_and_process(
            AttributeError("'NoneType' object has no attribute '_engine'")
        )

        # 500, not 400: an attribute the code did not expect is a fault here,
        # and nothing the caller sent can fix it. Clients act on the class -
        # the File Agent sets a file aside for good on a 4xx and retries a
        # 5xx - so reporting a server fault as a client error stranded files.
        assert api_exc.status_code == 500
        assert "_engine" not in api_exc.user_message
        assert api_exc.user_message.startswith("Test context. Unexpected error")

    def test_runtime_error_message_is_generic(self):
        secret_path = "/app/.runtime/secrets/jwt_secret_key.txt"
        api_exc = _raise_and_process(RuntimeError(f"cannot open {secret_path}"))

        assert api_exc.status_code == 500
        assert secret_path not in api_exc.user_message
        assert api_exc.user_message.startswith("Test context. Unexpected error")

    def test_validation_error_input_never_reaches_client_or_log(self):
        # A RequestValidationError renders the offending "input" (which can be a
        # password) in both its str() and the logged traceback's final line.
        secret = "hunter2-must-not-leak"
        exc = RequestValidationError(
            [
                {
                    "type": "missing",
                    "loc": ("body", "password"),
                    "msg": "Field required",
                    "input": {"username": "demo", "password": secret},
                }
            ]
        )

        # Rendered lines rather than captured_logs() records: the formatted
        # traceback is part of what must not carry the value.
        logged: list[str] = []
        sink_id = runtime.logger.add(
            lambda message: logged.append(str(message)), level="TRACE"
        )
        try:
            api_exc = _raise_and_process(exc)
        finally:
            runtime.logger.remove(sink_id)

        assert api_exc.status_code == 422
        # Client sees the validator message (field location) but never the value.
        assert secret not in json.dumps(api_exc.tech_message)
        assert secret not in api_exc.user_message
        assert "Field required" in api_exc.user_message
        # And the value never reaches the server log either.
        assert secret not in "".join(logged)

    def test_an_unknown_key_is_named_once_its_value_never(self):
        # A key the model does not take (#319): the client is told which, once
        # although a union of two models reports it for each, and never the
        # value it carried.
        secret = "hunter2-must-not-leak"
        errors = [
            {
                "type": "extra_forbidden",
                "loc": ("body", "match_params", model, "mz_tolerence"),
                "msg": "Extra inputs are not permitted",
                "input": secret,
            }
            for model in ("TofMatchParams", "OrbiMatchParams")
        ]
        api_exc = _raise_and_process(RequestValidationError(errors))

        assert api_exc.status_code == 422
        assert api_exc.user_message == (
            "Test context. Extra inputs are not permitted: 'mz_tolerence'"
        )
        assert secret not in json.dumps(api_exc.tech_message)

    def test_api_exception_string_payload_keeps_error_id(self):
        api_exc = _raise_and_process(
            ApiException("Cannot change scope", "collection is locked", 409)
        )

        assert api_exc.status_code == 409
        assert "error_id" in api_exc.tech_message
        assert api_exc.tech_message["detail"] == "collection is locked"


class TestApiExceptionStr:
    """
    ``str(ApiException)`` must carry the user message: error monitoring
    groups issues by it, and callers that log a bare ``f"{e}"`` would
    otherwise record nothing about the cause.
    """

    def test_str_is_the_user_message(self):
        exc = ApiException("Calibration warning: few peaks", {"data": {}}, 200)

        assert str(exc) == "Calibration warning: few peaks"
        assert f"gave up: {exc}" == "gave up: Calibration warning: few peaks"

    def test_str_excludes_the_tech_message(self):
        secret_path = "/app/.runtime/secrets/jwt_secret_key.txt"
        exc = ApiException("Upload failed", {"path": secret_path}, 500)

        assert str(exc) == "Upload failed"
        assert secret_path not in str(exc)

    def test_processed_log_line_names_the_cause(self):
        with captured_logs() as records:
            _raise_and_process(
                ApiException("m/z fitting warning: few peaks", {"data": {}}, 200),
                context="Warning during Calibration Mz Fit",
            )

        assert len(records) == 1
        assert "m/z fitting warning: few peaks" in records[0]["message"]


class TestProcessExceptionLogLevels:
    """
    Routine client errors must stay below WARNING (records at WARNING and
    above are exported to error monitoring), while server-side faults must
    log at ERROR with their traceback attached.
    """

    def _process_and_capture(self, exc: Exception) -> dict:
        with captured_logs() as records:
            _raise_and_process(exc)
        assert len(records) == 1
        return records[0]

    @pytest.mark.parametrize(
        "exc",
        [
            HTTPException(status_code=401, detail="Not authenticated"),
            HTTPException(status_code=404, detail="Sample not found"),
            HTTPException(status_code=409, detail="Duplicate file"),
            ValueError("mz must be positive"),
            ApiException("Partial success", {"skipped_items": []}, status_code=207),
            RequestValidationError(
                [
                    {
                        "type": "missing",
                        "loc": ("body", "name"),
                        "msg": "Field required",
                        "input": {},
                    }
                ]
            ),
        ],
    )
    def test_expected_client_errors_log_at_info(self, exc):
        record = self._process_and_capture(exc)
        assert record["level"].name == "INFO"

    @pytest.mark.parametrize(
        "exc",
        [
            FileNotFoundError(2, "No such file", "/some/path"),  # default -> 500
            RuntimeError("boom"),  # 500
            HTTPException(status_code=500, detail="Upstream failed"),
            # Faults that reach the pipeline as ordinary Python exceptions
            AttributeError("'NoneType' object has no attribute '_engine'"),
            SQLAlchemyError("connection reset"),
        ],
    )
    def test_server_faults_log_at_error_with_traceback(self, exc):
        record = self._process_and_capture(exc)
        assert record["level"].name == "ERROR"
        assert record["exception"] is not None


def _raised_in(*modules: str, exc: Exception | None = None):
    """
    A callable that raises through one frame per module, the last one raising.

    The frames carry the modules' names and a path in an install, which is
    what the handler reads, so a test can place a raise in any package without
    a real fault in it. Mascope's modules get such a path too, as a deployment
    has them.
    """
    exc = exc or ValueError("bad value")
    call = None
    for index, module in enumerate(reversed(modules)):
        source = "def call():\n    " + ("raise exc" if index == 0 else "inner()")
        namespace = {
            "__name__": module,
            "__file__": f"/opt/lib/site-packages/{module.replace('.', '/')}.py",
            "exc": exc,
            "inner": call,
        }
        exec(source, namespace)
        call = namespace["call"]
    return call


class _Model(BaseModel):
    count: int


class TestThirdPartyValueError:
    """
    A ValueError a third-party library raised is answered 400 like any other,
    and logged at WARNING so that error monitoring receives it.
    """

    def _process(self, call) -> tuple[ApiException, Exception, dict]:
        with captured_logs() as records:
            try:
                call()
            except Exception as e:
                error = e
                api_exc = process_exception(e, "Test context")
        assert len(records) == 1
        return api_exc, error, records[0]

    def test_a_real_library_fault_warns_and_is_answered_as_before(self):
        api_exc, error, record = self._process(
            lambda: pd.DataFrame({"a": [1, 2]}, index=[1])
        )

        assert api_exc.status_code == 400
        assert api_exc.user_message == f"Test context. {error}."
        assert set(api_exc.tech_message) == {"error_id"}
        assert record["level"].name == "WARNING"
        assert "ValueError raised inside pandas, answered 400" in record["message"]
        assert str(error) in record["message"]
        assert record["exception"].value is error
        assert record["extra"]["status_code"] == 400
        assert record["extra"]["error_id"] == api_exc.tech_message["error_id"]
        assert not is_expected_client_error(error, 400)

    def test_a_subclass_is_named_by_its_own_type(self):
        _, _, record = self._process(lambda: pd.Timestamp("garbage"))

        assert record["level"].name == "WARNING"
        assert "DateParseError raised inside pandas" in record["message"]

    def test_monitoring_groups_by_where_it_was_raised(self):
        """Not by the message, which can carry a size or a value."""
        fingerprints = [
            self._process(_raised_in(module, exc=ValueError(text)))[2]["extra"][
                SENTRY_FINGERPRINT
            ]
            for module, text in [
                ("scipy.optimize", "size 10"),
                ("scipy.optimize", "size 11"),
                ("scipy.signal", "size 10"),
            ]
        ]

        assert fingerprints[0] == [
            "third-party-value-error:ValueError:scipy.optimize.call"
        ]
        assert fingerprints[0] == fingerprints[1] != fingerprints[2]

    @pytest.mark.parametrize(
        "modules, level",
        [
            (("mascope_backend.api", "scipy.optimize"), "WARNING"),
            # The innermost frame decides, not any frame on the way.
            (("starlette.routing", "mascope_backend.api"), "INFO"),
            (("mascope_backend.api", "mascope_tools.composition"), "INFO"),
            (("mascope_backend.api",), "INFO"),
            (("mascope.cli",), "INFO"),
            # A standard library frame counts as its caller's.
            (("mascope_backend.api", "uuid"), "INFO"),
            (("mascope_backend.api", "zarr.core", "json.decoder"), "WARNING"),
            # A name that only starts like ours is not ours.
            (("mascopelike",), "WARNING"),
        ],
    )
    def test_the_innermost_package_sets_the_level(self, modules, level):
        api_exc, _, record = self._process(_raised_in(*modules))

        assert record["level"].name == level
        assert api_exc.status_code == 400

    @pytest.mark.parametrize(
        "error",
        [
            pytest.param(lambda: _Model(count="many"), id="pydantic"),
            pytest.param(lambda: json.loads("{"), id="json"),
            pytest.param(lambda: b"\xff".decode("utf-8"), id="unicode"),
        ],
    )
    def test_what_a_client_causes_through_a_library_stays_at_info(self, error):
        with pytest.raises(ValueError) as caught:
            error()

        # Raised afresh from a library's frame, the case that would warn. Its
        # first traceback goes, or that one's frames would be the innermost.
        raised = caught.value.with_traceback(None)
        api_exc, _, record = self._process(_raised_in("orjson", exc=raised))

        assert record["level"].name == "INFO"
        assert api_exc.status_code == 400

    def test_a_typo_the_standard_library_refuses_stays_at_info(self):
        namespace = {"__name__": "mascope_backend.api", "uuid": uuid}
        exec("def call():\n    uuid.UUID('x')", namespace)

        _, _, record = self._process(namespace["call"])

        assert record["level"].name == "INFO"

    def test_code_that_is_not_an_installed_package_stays_at_info(self):
        """Such as this module, or a script: it is no library's fault."""

        def call():
            raise ValueError("bad value")

        assert self._process(call)[2]["level"].name == "INFO"

    def test_an_error_that_was_never_raised_is_routine(self):
        """It has no traceback to read a package from."""
        assert is_expected_client_error(ValueError("bad value"), 400)

    def test_another_exception_from_a_library_is_still_an_error(self):
        _, _, record = self._process(_raised_in("scipy.optimize", exc=KeyError("x")))

        assert record["level"].name == "ERROR"


class TestComposeUserMessage:
    """Nested error contexts must not stack into "Failed to X. Failed to Y. ..."."""

    def test_prepends_context_to_plain_message(self):
        assert (
            compose_user_message("Failed to Update Workspace", "Name is required.")
            == "Failed to Update Workspace. Name is required."
        )

    def test_does_not_stack_failed_to_prefixes(self):
        inner = "Failed to Create Sample Item. Sample not found."
        assert compose_user_message("Failed to Import Sample Items", inner) == inner

    def test_does_not_repeat_identical_context(self):
        inner = "Failed to Update Workspace. Name is required."
        assert compose_user_message("Failed to Update Workspace", inner) == inner

    def test_empty_inner_message_returns_context(self):
        assert compose_user_message("Failed to Update Workspace", "") == (
            "Failed to Update Workspace."
        )

    def test_http_exception_detail_is_not_duplicated(self):
        api_exc = _raise_and_process(
            HTTPException(
                status_code=429,
                detail="Too many requests. Please wait and try again.",
            ),
            context="Request failed",
        )

        assert api_exc.status_code == 429
        assert api_exc.user_message == (
            "Request failed. Too many requests. Please wait and try again."
        )
        assert api_exc.user_message.count("Too many requests") == 1

    def test_http_exception_with_failed_detail_keeps_single_prefix(self):
        api_exc = _raise_and_process(
            HTTPException(status_code=500, detail="Failed to get metadata."),
            context="Failed to Get Sample File Metadata",
        )

        assert api_exc.user_message == "Failed to get metadata."


class TestApiEResponseJson:
    def test_detail_field_carries_tech_message(self):
        exc = ApiException("User message", {"error_id": "abc123"}, status_code=500)
        response = api_e_response_json(exc)

        body = json.loads(response.body)
        assert body == {"error": "User message", "detail": {"error_id": "abc123"}}


@pytest.mark.parametrize(
    "exc, expected_status",
    [
        (RuntimeError("boom"), 500),
        (ValueError("bad value"), 400),
        (AttributeError("missing attr"), 500),
    ],
)
def test_status_codes_and_opaque_detail(exc, expected_status):
    api_exc = _raise_and_process(exc)
    assert api_exc.status_code == expected_status
    assert set(api_exc.tech_message) == {"error_id"}


def test_pool_timeout_maps_to_503():
    """
    Connection-pool starvation is transient server congestion: it must answer
    503, the status that says "busy, come back", rather than the generic
    SQLAlchemyError 500, so batch clients like the file converter retry
    promptly instead of treating it as a fault to report.
    """
    from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

    api_exc = _raise_and_process(
        SQLAlchemyTimeoutError("QueuePool limit of size 3 overflow 7 reached")
    )

    assert api_exc.status_code == 503
    assert "busy" in api_exc.user_message.lower()
    assert "QueuePool" not in api_exc.user_message


@pytest.mark.parametrize(
    "exc",
    [
        TooManyConnectionsError("sorry, too many clients already"),
        CannotConnectNowError("the database system is starting up"),
        OperationalError("select", {}, Exception("server closed the connection")),
    ],
    ids=["too many clients", "starting up", "lost connection"],
)
def test_a_database_that_refuses_a_connection_maps_to_503(exc):
    """
    A refusal at connect arrives as asyncpg's own exception, which no
    SQLAlchemy case matches. It is the same congestion as pool starvation,
    and answers the same 503, so the caller - auto-processing's retry, the
    file converter - comes back instead of giving the file up.
    """
    api_exc = _raise_and_process(exc)

    assert api_exc.status_code == 503
    assert "busy" in api_exc.user_message.lower()
    assert "too many clients" not in api_exc.user_message


def test_a_missing_file_still_maps_to_500():
    """The database's classes only: a plain OSError is not a busy database."""
    api_exc = _raise_and_process(FileNotFoundError(2, "No such file", "/some/path"))

    assert api_exc.status_code == 500
