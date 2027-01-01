"""Tests: nullable string columns leave a frame as None, not NaN.

pandas 3 types text columns as its Arrow-backed ``str`` dtype, whose only
missing sentinel is NaN - so a SQL NULL that used to survive as ``None``
through an object column now arrives as a float NaN. starlette renders
responses with ``allow_nan=False``, so a single NULL name in a match response
would 500 the whole request.
"""

import json

import numpy as np
import pandas as pd
import pytest

from mascope_backend.api.lib.utils import strings_json_safe
from mascope_backend.json_safe import (
    non_finite_paths,
    non_finite_to_none,
    numpy_scalars_to_python,
)


def test_missing_string_becomes_none():
    df = pd.DataFrame({"target_compound_name": ["caffeine", None]})

    records = strings_json_safe(df).to_dict(orient="records")

    assert [r["target_compound_name"] for r in records] == ["caffeine", None]


def test_result_is_json_serializable_with_allow_nan_false():
    """This is the property that actually matters - it is what starlette does."""
    df = pd.DataFrame({"name": ["alpha", None], "formula": [None, "CO2"]})

    records = strings_json_safe(df).to_dict(orient="records")

    # Would raise ValueError("Out of range float values...") on a NaN.
    assert json.loads(json.dumps(records, allow_nan=False)) == [
        {"name": "alpha", "formula": None},
        {"name": None, "formula": "CO2"},
    ]


def test_object_columns_holding_lists_are_left_alone():
    """Only genuine string columns are touched.

    ``target_collection_ids`` rides along as a list column; widening the check
    to every object column would rewrite its contents.
    """
    df = pd.DataFrame(
        {
            "name": ["alpha", None],
            "target_collection_ids": pd.Series([[1, 2], [3]], dtype=object),
        }
    )

    records = strings_json_safe(df).to_dict(orient="records")

    assert records[0]["target_collection_ids"] == [1, 2]
    assert records[1]["target_collection_ids"] == [3]


def test_numeric_nan_is_not_touched():
    """Numeric NaN is a different problem, handled by ``snr_columns_json_safe``."""
    df = pd.DataFrame({"name": ["alpha", None], "signal_to_noise": [1.5, np.nan]})

    result = strings_json_safe(df)

    assert result["signal_to_noise"].isna().tolist() == [False, True]


def test_frame_without_missing_values_is_unchanged():
    df = pd.DataFrame({"name": ["alpha", "beta"], "n": [1, 2]})

    pd.testing.assert_frame_equal(strings_json_safe(df), df)


def test_the_input_frame_is_not_mutated():
    df = pd.DataFrame({"name": ["alpha", None]})

    strings_json_safe(df)

    assert df["name"].isna().tolist() == [False, True]


# The walk the Socket.IO codec runs on every packet: numpy scalars to Python
# values, then non-finite floats to None, and whether it converted any.


@pytest.mark.parametrize(
    ("scalar", "expected"),
    [
        (np.float32(1.5), 1.5),
        (np.int64(3), 3),
        (np.uint8(7), 7),
        (np.bool_(True), True),
        (np.bool_(False), False),
    ],
    ids=["float32", "int64", "uint8", "bool", "bool-false"],
)
def test_a_numpy_scalar_becomes_its_python_value(scalar, expected):
    result, converted = numpy_scalars_to_python({"rows": [(scalar, "x")]})

    assert result == {"rows": [[expected, "x"]]}
    assert type(result["rows"][0][0]) is type(expected)
    assert converted is True


@pytest.mark.parametrize(
    "value",
    [np.float32("nan"), np.float32("inf"), np.float32("-inf"), np.float16("nan")],
    ids=["float32-nan", "float32-inf", "float32-minus-inf", "float16-nan"],
)
def test_a_non_finite_numpy_scalar_becomes_none(value):
    result, converted = numpy_scalars_to_python([value, {"e": value}])

    assert result == [None, {"e": None}]
    assert converted is True
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    "payload",
    [
        {"a": 1, "b": [1.5, float("nan"), "NaN", None, True]},
        {"a": np.float64(2.5), "b": (np.float64("nan"),)},
        {"s": np.str_("C6H6")},
    ],
    ids=["plain", "float64", "str_"],
)
def test_a_payload_with_nothing_to_convert_says_so(payload):
    result, converted = numpy_scalars_to_python(payload)

    assert converted is False
    # The same result the non-finite walk gives it.
    assert result == non_finite_to_none(payload)


def test_a_numpy_array_is_not_converted():
    array = np.array([1.0, np.nan], dtype=np.float32)

    result, converted = numpy_scalars_to_python({"y": array})

    assert result["y"] is array
    assert converted is False


def test_non_finite_to_none_leaves_numpy_scalars_alone():
    # Its other callers keep their result: only float64 is a float.
    scalar = np.float32("nan")

    assert non_finite_to_none({"a": scalar})["a"] is scalar


@pytest.mark.parametrize(
    ("key", "expected"),
    [(np.int64(3), 3), (np.float32(1.5), 1.5), (np.bool_(True), True)],
    ids=["int64", "float32", "bool"],
)
def test_a_numpy_dict_key_becomes_its_python_value(key, expected):
    result, converted = numpy_scalars_to_python({"m": {key: 1}})

    assert result == {"m": {expected: 1}}
    assert type(next(iter(result["m"]))) is type(expected)
    assert converted is True
    json.dumps(result)


def test_a_str_or_plain_key_is_not_counted_as_converted():
    result, converted = numpy_scalars_to_python({"a": 1, 2: 2, np.str_("s"): 3})

    assert result == {"a": 1, 2: 2, "s": 3}
    assert converted is False


@pytest.mark.parametrize(
    "scalar",
    [np.longdouble(1.5), np.clongdouble(1 + 2j)],
    ids=["longdouble", "clongdouble"],
)
def test_a_scalar_with_no_python_value_is_left_as_it_is(scalar):
    # .item() gives a numpy scalar back: it is left for json.dumps to refuse
    # as before, rather than walked again without end.
    result, converted = numpy_scalars_to_python({"v": scalar, scalar: 1})

    assert result["v"] is scalar
    assert scalar in result
    assert converted is False


# Only numbers and booleans are converted. Any other numpy scalar has no
# Python value to send as it is: .item() makes a datetime64[ns] an integer of
# nanoseconds and a datetime64[D] a date that json.dumps refuses anyway.
OTHER_NUMPY_SCALARS = [
    pytest.param(np.datetime64("2024-01-01T00:00:00", "ns"), id="datetime64-ns"),
    pytest.param(np.datetime64("2024-01-01", "D"), id="datetime64-D"),
    pytest.param(np.timedelta64(5, "ns"), id="timedelta64-ns"),
    pytest.param(np.bytes_(b"C6H6"), id="bytes_"),
]


@pytest.mark.parametrize("scalar", OTHER_NUMPY_SCALARS)
def test_a_numpy_scalar_that_is_no_number_is_left_as_it_is(scalar):
    result, converted = numpy_scalars_to_python({"v": [scalar]})

    assert result["v"][0] is scalar
    assert converted is False


@pytest.mark.parametrize("scalar", OTHER_NUMPY_SCALARS)
def test_a_numpy_key_that_is_no_number_is_left_as_it_is(scalar):
    result, converted = numpy_scalars_to_python({"m": {scalar: 1}})

    assert next(iter(result["m"])) is scalar
    assert converted is False


# Where the non-finite floats are, for the WARNING of a response that held some.

NAN = float("nan")


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        pytest.param(
            {"data": [{"height": NAN, "mz": 1.0}, {"height": np.float64("inf")}]},
            {"data[].height": 2},
            id="list-positions-collapse",
        ),
        pytest.param(
            {"fit": {"error": NAN}, "rows": [(1.0, NAN), [-float("inf")]]},
            {"fit.error": 1, "rows[][]": 2},
            id="nested-dict-tuple-list",
        ),
        pytest.param(
            {"_x": NAN, "mz_2": NAN, "a" * 64: NAN},
            {"_x": 1, "mz_2": 1, "a" * 64: 1},
            id="field-names",
        ),
        pytest.param([{"a": NAN}], {"[].a": 1}, id="list-at-the-top"),
        pytest.param(NAN, {"(top level)": 1}, id="bare-float"),
        pytest.param(
            {
                "by": {
                    "C6H6+": NAN,
                    "C6H12O6": NAN,
                    "aB3dE6gH9jK2mN5p": NAN,
                    "some file.raw": NAN,
                    7: NAN,
                    "a" * 65: NAN,
                }
            },
            {"by.*": 6},
            id="keys-that-are-data",
        ),
        pytest.param({"a": 1.5, "b": ["NaN", None, True, 3]}, {}, id="nothing"),
    ],
)
def test_non_finite_paths_counts_each_place(payload, expected):
    assert non_finite_paths(payload) == expected
