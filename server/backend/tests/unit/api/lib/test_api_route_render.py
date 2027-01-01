"""
How ``@api_route`` renders a handler's result, and what it does when it cannot.

Starlette renders JSON with ``allow_nan=False``, so one NaN or +/-Infinity
anywhere in a payload raises ValueError at render time. Left to
``process_exception``, that ValueError reads as a bad request: the client is
told a sound request was a 400, and the failure is logged at INFO, below the
WARNING floor of error monitoring, where nobody hears of it. So a non-finite
float is sent as null with a WARNING naming the route and the field, and a
body that cannot be rendered at all is a 500 logged at ERROR.
"""

import datetime
import json
from typing import Any

import numpy as np
import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from test_utils import captured_logs

from mascope_backend.api.lib import api_features
from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    ResponseRenderError,
)
from mascope_runtime.logging import SENTRY_FINGERPRINT


def strict_loads(body: bytes):
    """Parse like a browser's ``JSON.parse``: reject NaN/Infinity literals."""

    def reject(literal):
        raise ValueError(f"non-strict JSON literal: {literal}")

    return json.loads(body, parse_constant=reject)


def route_returning(payload, status_code: int = 200):
    """A public ``@api_route`` handler that returns ``payload``."""

    @api_route(status_code=status_code, public=True)
    async def handler():
        return payload

    return handler


class Held(BaseModel):
    """A model whose field takes anything, a numpy scalar included."""

    value: Any


class Shaped(BaseModel):
    """A model with an alias, a datetime and a nested model."""

    model_config = {"populate_by_name": True}

    peak_height: Any = Field(alias="peakHeight")
    at: datetime.datetime
    inner: Held


def route_raising(exc: Exception):
    """A public ``@api_route`` handler that raises ``exc``."""

    @api_route(public=True)
    async def handler():
        raise exc

    return handler


class TestNonFiniteFloats:
    @pytest.mark.asyncio
    async def test_nan_and_infinity_render_as_null(self):
        handler = route_returning(
            {
                "height": [1.5, float("nan"), float("inf"), float("-inf")],
                # np.float64 subclasses float and is what xarray/pandas hand out
                "nested": {"score": np.float64("nan"), "rows": [(2.0, np.nan)]},
            }
        )

        response = await handler()

        assert response.status_code == 200
        assert strict_loads(response.body) == {
            "height": [1.5, None, None, None],
            "nested": {"score": None, "rows": [[2.0, None]]},
        }

    @pytest.mark.asyncio
    async def test_text_nan_is_not_a_float_and_survives(self):
        # Only floats are mapped: a formula or label spelled "NaN" is data.
        handler = route_returning(
            {"formula": "NaN", "labels": ["NaN", "Infinity"], "value": float("nan")}
        )

        response = await handler()

        assert strict_loads(response.body) == {
            "formula": "NaN",
            "labels": ["NaN", "Infinity"],
            "value": None,
        }

    @pytest.mark.asyncio
    async def test_one_warning_names_the_route(self):
        handler = route_returning({"a": float("nan"), "b": [float("inf")] * 3})

        # WARNING and up is what error monitoring receives.
        with captured_logs("WARNING") as records:
            await handler()

        assert [r["level"].name for r in records] == ["WARNING"]
        # Qualified by module: handler names repeat across route modules.
        route = f"{__name__}.route_returning.<locals>.handler"
        assert route in records[0]["message"]
        # One group per route in error monitoring, whatever fields it names.
        assert records[0]["extra"][SENTRY_FINGERPRINT] == [f"route-non-finite:{route}"]

    @pytest.mark.asyncio
    async def test_the_warning_names_each_field_with_its_count(self):
        # The less frequent field is found first: the order is by count.
        handler = route_returning(
            {
                "data": [
                    {"mz": 100.1, "area": float("nan"), "height": float("nan")},
                    {"mz": 100.2, "area": 1.0, "height": float("inf")},
                ]
            }
        )

        with captured_logs("WARNING") as records:
            response = await handler()

        assert len(records) == 1
        assert records[0]["message"].endswith(
            "sent as null: data[].height (2), data[].area (1)"
        )
        assert strict_loads(response.body) == {
            "data": [
                {"mz": 100.1, "area": None, "height": None},
                {"mz": 100.2, "area": 1.0, "height": None},
            ]
        }

    @pytest.mark.parametrize(
        ("fields", "ending"),
        [
            pytest.param(10, "f9 (1)", id="all-listed"),
            pytest.param(13, "f9 (1) and 3 more", id="rest-counted"),
        ],
    )
    @pytest.mark.asyncio
    async def test_the_warning_lists_at_most_ten_fields(self, fields, ending):
        handler = route_returning({f"f{i}": float("nan") for i in range(fields)})

        with captured_logs("WARNING") as records:
            await handler()

        assert records[0]["message"].endswith(ending)

    @pytest.mark.asyncio
    async def test_finite_payload_renders_strictly_and_logs_nothing(self):
        payload = {"height": [1.5, 0.0, -2.0], "formula": "NaN", "count": 3}
        handler = route_returning(payload)

        with captured_logs("WARNING") as records:
            response = await handler()

        assert records == []
        # Byte for byte what Starlette's own strict render produces.
        assert response.body == JSONResponse(content=payload).body

    @pytest.mark.asyncio
    async def test_error_payload_of_a_warning_is_rendered_the_same_way(self):
        # A 200/207 ApiException answers with data the frontend reads, e.g.
        # a calibration fit's numbers; it goes through the same render.
        handler = route_raising(
            ApiException("Fit warning", {"data": {"error_ppm": float("nan")}}, 200)
        )

        with captured_logs("WARNING") as records:
            response = await handler()

        assert response.status_code == 200
        assert strict_loads(response.body) == {
            "error": "Fit warning",
            "detail": {"data": {"error_ppm": None}},
        }
        assert [r["level"].name for r in records] == ["WARNING"]


class TestNumpyScalars:
    """
    A numpy scalar other than float64 is sent, and the route is named.

    ``jsonable_encoder`` refuses one with a ValueError, which used to lose
    the whole answer as a 500.
    """

    ROUTE = f"{__name__}.route_returning.<locals>.handler"

    @pytest.mark.parametrize(
        ("scalar", "expected"),
        [
            pytest.param(np.float32(1.5), 1.5, id="float32"),
            pytest.param(np.int64(3), 3, id="int64"),
            pytest.param(np.bool_(True), True, id="bool"),
            pytest.param(np.bool_(False), False, id="bool-false"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_finite_scalar_is_sent_as_its_python_value(self, scalar, expected):
        handler = route_returning({"rows": [(scalar,)], "plain": 2.0})

        response = await handler()

        assert response.status_code == 200
        body = strict_loads(response.body)
        assert body == {"rows": [[expected]], "plain": 2.0}
        assert type(body["rows"][0][0]) is type(expected)

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(np.float32("nan"), id="float32-nan"),
            pytest.param(np.float32("inf"), id="float32-inf"),
            pytest.param(np.float32("-inf"), id="float32-minus-inf"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_non_finite_scalar_is_sent_as_null(self, value):
        handler = route_returning({"height": value, "nested": [{"e": value}]})

        with captured_logs("WARNING") as records:
            response = await handler()

        assert response.status_code == 200
        assert strict_loads(response.body) == {"height": None, "nested": [{"e": None}]}
        # One WARNING for the numpy scalars, and the non-finite render's own.
        fingerprints = [r["extra"].get(SENTRY_FINGERPRINT) for r in records]
        assert fingerprints.count([f"route-numpy-scalar:{self.ROUTE}"]) == 1
        assert len(records) == 2

    @pytest.mark.asyncio
    async def test_one_warning_names_the_route_with_its_fingerprint(self):
        handler = route_returning(
            {"a": np.float32(1.0), "b": [np.int64(2)] * 3, "c": np.bool_(False)}
        )

        with captured_logs("WARNING") as records:
            await handler()

        assert [r["level"].name for r in records] == ["WARNING"]
        assert self.ROUTE in records[0]["message"]
        assert "numpy" in records[0]["message"]
        assert records[0]["extra"][SENTRY_FINGERPRINT] == [
            f"route-numpy-scalar:{self.ROUTE}"
        ]

    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param({"a": 1, "b": [1.5, "x", None, True]}, id="plain"),
            pytest.param({"a": np.float64(2.5)}, id="float64"),
        ],
    )
    @pytest.mark.asyncio
    async def test_without_numpy_scalars_the_encoder_runs_once_and_logs_nothing(
        self, payload, monkeypatch
    ):
        calls = []
        encoder = api_features.jsonable_encoder

        def counting(*args, **kwargs):
            calls.append(kwargs)
            return encoder(*args, **kwargs)

        monkeypatch.setattr(api_features, "jsonable_encoder", counting)
        handler = route_returning(payload)

        with captured_logs("WARNING") as records:
            response = await handler()

        assert response.status_code == 200
        assert calls == [{}]
        assert records == []

    @pytest.mark.asyncio
    async def test_with_numpy_scalars_the_encoder_runs_twice(self, monkeypatch):
        calls = []
        encoder = api_features.jsonable_encoder

        def counting(*args, **kwargs):
            calls.append(set(kwargs))
            return encoder(*args, **kwargs)

        monkeypatch.setattr(api_features, "jsonable_encoder", counting)

        response = await route_returning({"n": np.int64(1)})()

        assert response.status_code == 200
        assert calls == [set(), {"custom_encoder"}]

    @pytest.mark.parametrize(
        "make_payload",
        [
            pytest.param(
                lambda: {"rows": ({"i": np.int64(i)} for i in range(3))},
                id="generator-value",
            ),
            pytest.param(
                lambda: {"rows": [(np.int64(i) for i in range(3))]},
                id="generator-in-list",
            ),
            pytest.param(
                lambda: {"rows": ({"i": np.int64(i)} for i in range(3)).__iter__()},
                id="generator-iter",
            ),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_body_holding_an_iterator_is_not_encoded_twice(self, make_payload):
        # The first pass consumed part of it; a second would answer 200 with
        # the first rows missing. It fails as it did before numpy scalars
        # were converted.
        handler = route_returning(make_payload())

        with captured_logs("WARNING") as records:
            response = await handler()

        assert response.status_code == 500
        assert [r["level"].name for r in records] == ["ERROR"]

    def test_a_generator_body_is_not_encoded_twice(self):
        # api_route's process_id check reads a generator body before the
        # render does, so this case is the render's own.
        body = ({"i": np.int64(i)} for i in range(3))

        with pytest.raises(ResponseRenderError):
            api_features._json_response(body, 200, {}, "r")

    @pytest.mark.parametrize(
        "scalar",
        [
            pytest.param(
                np.datetime64("2024-01-01T00:00:00", "ns"), id="datetime64-ns"
            ),
            pytest.param(np.timedelta64(5, "ns"), id="timedelta64-ns"),
        ],
    )
    def test_a_numpy_date_is_not_converted(self, scalar):
        # .item() would make it an integer of nanoseconds: a wrong value sent
        # with no error. It fails as it did before numpy scalars were converted.
        with captured_logs("WARNING") as records:
            with pytest.raises(ResponseRenderError):
                api_features._json_response({"at": scalar}, 200, {}, "r")

        assert records == []

    @pytest.mark.asyncio
    async def test_a_route_returning_a_numpy_date_answers_500(self):
        handler = route_returning({"at": np.datetime64("2024-01-01T00:00:00", "ns")})

        with captured_logs("WARNING") as records:
            response = await handler()

        assert response.status_code == 500
        # The render error alone: no WARNING that numpy scalars were sent.
        assert [r["level"].name for r in records] == ["ERROR"]
        assert "could not be rendered" in records[0]["message"]
        assert not any("returned numpy scalars" in r["message"] for r in records)

    @pytest.mark.asyncio
    async def test_a_generator_without_numpy_scalars_is_sent_as_today(self):
        response = await route_returning({"rows": (i for i in range(3))})()

        assert response.status_code == 200
        assert strict_loads(response.body) == {"rows": [0, 1, 2]}


class TestNumpyScalarsInModels:
    """
    A numpy number or boolean inside a pydantic model is sent too.

    ``jsonable_encoder`` dumps a model with ``model_dump(mode="json")`` before
    its ``custom_encoder`` sees inside, and pydantic refuses a numpy scalar in
    an ``Any`` field there, so such an answer used to be a 500 on both passes.
    """

    ROUTE = TestNumpyScalars.ROUTE

    @pytest.mark.parametrize(
        ("make_payload", "expected"),
        [
            pytest.param(lambda: Held(value=np.int64(1)), {"value": 1}, id="model"),
            pytest.param(
                lambda: [Held(value=np.int64(1)), Held(value=np.bool_(True))],
                [{"value": 1}, {"value": True}],
                id="list-of-models",
            ),
            pytest.param(
                lambda: {"row": Held(value=np.float32(1.5)), "n": 2},
                {"row": {"value": 1.5}, "n": 2},
                id="model-in-dict",
            ),
            pytest.param(
                lambda: Held(value=Held(value={"k": [np.int64(4)]})),
                {"value": {"value": {"k": [4]}}},
                id="nested-model",
            ),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_numpy_scalar_in_a_model_is_sent(self, make_payload, expected):
        with captured_logs("WARNING") as records:
            response = await route_returning(make_payload())()

        assert response.status_code == 200
        assert strict_loads(response.body) == expected
        assert [r["extra"].get(SENTRY_FINGERPRINT) for r in records] == [
            [f"route-numpy-scalar:{self.ROUTE}"]
        ]
        assert self.ROUTE in records[0]["message"]

    def test_a_model_without_numpy_scalars_dumps_as_the_encoder_dumps_it(self):
        model = Shaped(
            peak_height=2.5,
            at=datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.UTC),
            inner=Held(value={"a": [1, "x", None]}),
        )

        first = jsonable_encoder({"m": model, "ms": [model]})
        second = jsonable_encoder(
            {"m": model, "ms": [model]}, custom_encoder=api_features._NUMPY_SCALARS
        )

        assert second == first
        assert json.dumps(second) == json.dumps(first)
        assert first["m"]["peakHeight"] == 2.5
        assert first["m"]["at"] == "2026-01-02T03:04:05Z"

    @pytest.mark.asyncio
    async def test_a_non_finite_scalar_in_a_model_is_sent_as_null(self):
        handler = route_returning([Held(value=np.float32("nan")), {"n": 1}])

        with captured_logs("WARNING") as records:
            response = await handler()

        assert response.status_code == 200
        assert strict_loads(response.body) == [{"value": None}, {"n": 1}]
        fingerprints = [r["extra"].get(SENTRY_FINGERPRINT) for r in records]
        assert fingerprints.count([f"route-numpy-scalar:{self.ROUTE}"]) == 1

    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param(Held(value=1.5), id="model"),
            pytest.param({"m": [Held(value="x")]}, id="models-in-dict"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_model_that_encodes_takes_one_pass(self, payload, monkeypatch):
        dumps = []
        dump = api_features._dump_model

        def counting(model):
            dumps.append(model)
            return dump(model)

        monkeypatch.setitem(api_features._NUMPY_SCALARS, BaseModel, counting)

        with captured_logs("WARNING") as records:
            response = await route_returning(payload)()

        assert response.status_code == 200
        assert dumps == []
        assert records == []

    @pytest.mark.asyncio
    async def test_a_model_with_numpy_scalars_is_dumped_on_the_second_pass(
        self, monkeypatch
    ):
        dumps = []
        dump = api_features._dump_model

        def counting(model):
            dumps.append(model)
            return dump(model)

        monkeypatch.setitem(api_features._NUMPY_SCALARS, BaseModel, counting)
        models = [Held(value=np.int64(1)), Held(value=2)]

        response = await route_returning({"rows": models})()

        assert response.status_code == 200
        assert dumps == models

    @pytest.mark.parametrize(
        "scalar",
        [
            pytest.param(
                np.datetime64("2024-01-01T00:00:00", "ns"), id="datetime64-ns"
            ),
            pytest.param(np.timedelta64(5, "ns"), id="timedelta64-ns"),
            pytest.param(np.longdouble(1.5), id="longdouble"),
        ],
    )
    @pytest.mark.asyncio
    async def test_any_other_numpy_scalar_in_a_model_answers_500(self, scalar):
        with captured_logs("WARNING") as records:
            response = await route_returning(Held(value=scalar))()

        assert response.status_code == 500
        assert [r["level"].name for r in records] == ["ERROR"]
        assert "could not be rendered" in records[0]["message"]

    @pytest.mark.parametrize(
        ("scalar", "expected"),
        [
            pytest.param(np.int64(7), 7, id="int64"),
            pytest.param(np.bool_(False), False, id="bool"),
        ],
    )
    def test_the_fallback_converts_numbers_and_booleans(self, scalar, expected):
        python = api_features._numpy_fallback(scalar)

        assert python == expected
        assert type(python) is type(expected)

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(np.longdouble(1.5), id="longdouble"),
            pytest.param(np.datetime64("2024-01-01", "D"), id="datetime64-D"),
            pytest.param(object(), id="object"),
        ],
    )
    def test_the_fallback_refuses_anything_else(self, value):
        with pytest.raises(TypeError):
            api_features._numpy_fallback(value)


class TestRenderFailure:
    """A body that cannot be rendered is the route's fault, not the client's."""

    @pytest.mark.parametrize(
        "payload",
        [
            # jsonable_encoder raises ValueError on a type it does not know,
            # and a numpy array is not a numpy scalar: both attempts refuse it
            pytest.param({"y": np.array([1.0, 2.0])}, id="numpy-array"),
            pytest.param({"y": [np.float32(1.0), object()]}, id="numpy-and-object"),
            # these fail the non-finite fallback as well: nothing to map in them
            pytest.param({"name": "file\udcff"}, id="lone-surrogate"),
            # converted, then refused by the render: no WARNING that it was sent
            pytest.param(
                {"n": np.int64(1), "name": "file\udcff"}, id="numpy-and-surrogate"
            ),
            pytest.param({float("nan"): 1.0}, id="nan-key"),
        ],
    )
    @pytest.mark.asyncio
    async def test_it_is_a_500_logged_once_at_error(self, payload):
        handler = route_returning(payload)

        with captured_logs("INFO") as records:
            response = await handler()

        assert response.status_code == 500
        body = strict_loads(response.body)
        assert "Unexpected error" in body["error"]
        assert set(body["detail"]) == {"error_id"}
        # One ERROR with its traceback; no WARNING claiming it was rendered,
        # and no INFO record taking it for a client error.
        assert [r["level"].name for r in records] == ["ERROR"]
        assert records[0]["exception"] is not None
        # The render error's own text names the route's module and what the
        # encoder refused. It belongs in the log and never in the response.
        assert "could not be rendered" in records[0]["message"]
        assert "could not be rendered" not in response.body.decode()
        assert __name__ not in response.body.decode()

    @pytest.mark.asyncio
    async def test_a_value_error_from_the_handler_stays_a_client_error(self):
        # The handler's own ValueError still means a bad value in the request.
        handler = route_raising(ValueError("mz must be positive"))

        with captured_logs("INFO") as records:
            response = await handler()

        assert response.status_code == 400
        assert "mz must be positive" in strict_loads(response.body)["error"]
        assert [r["level"].name for r in records] == ["INFO"]


class TestResponseShape:
    @pytest.mark.asyncio
    async def test_process_id_moves_to_a_header(self):
        handler = route_returning(
            {"message": "Queued", "process_id": "abc123"}, status_code=202
        )

        response = await handler()

        assert response.status_code == 202
        assert response.headers["Process-ID"] == "abc123"
        assert strict_loads(response.body) == {"message": "Queued"}

    @pytest.mark.asyncio
    async def test_a_file_response_is_returned_as_is(self, tmp_path):
        path = tmp_path / "export.csv"
        path.write_text("mz,height\n")
        file_response = FileResponse(path)

        response = await route_returning(file_response)()

        assert response is file_response

    @pytest.mark.asyncio
    async def test_a_streamed_response_is_returned_as_is(self):
        # A handler that streams has rendered its own body, piece by piece;
        # passing it to the JSON renderer would try to encode the response
        # object itself.
        streamed = StreamingResponse(iter(['{"data":', "[]}"]))

        response = await route_returning(streamed)()

        assert response is streamed
