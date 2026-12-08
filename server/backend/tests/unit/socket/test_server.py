"""
Tests for the socket server's NaN-safe JSON codec.

Python's default JSON encoder renders non-finite floats as the bare literals
``NaN`` / ``Infinity``, which are invalid JSON. The browser's socket.io parser
rejects such a packet with a parse error and drops the connection, so a single
non-finite float in any emitted payload (e.g. a NaN isotope height in an
ion-focus visualization trace) used to kill the client socket. The codec wired
into the socket server must therefore render every payload as strict JSON.
"""

import json

import numpy as np
import pytest
from socketio import packet as sio_packet
from test_utils import captured_logs

from mascope_backend.socket.server import _NanSafeJson
from mascope_runtime.logging import SENTRY_FINGERPRINT


def strict_loads(payload: str):
    """Parse like a browser's ``JSON.parse``: reject NaN/Infinity literals."""

    def reject(literal):
        raise ValueError(f"non-strict JSON literal: {literal}")

    return json.loads(payload, parse_constant=reject)


class TestNanSafeJson:
    def test_non_finite_floats_render_as_null(self):
        dumped = _NanSafeJson.dumps(
            {"y": [0, float("nan"), float("inf"), float("-inf")]}
        )

        assert strict_loads(dumped) == {"y": [0, None, None, None]}

    def test_numpy_float64_nan_renders_as_null(self):
        # np.float64 is a float subclass; visualization payloads pick them up
        # e.g. from ``np.max`` fallbacks and xarray ``.item()`` calls.
        dumped = _NanSafeJson.dumps({"height": np.float64("nan")})

        assert strict_loads(dumped) == {"height": None}

    def test_nested_containers_are_sanitized(self):
        dumped = _NanSafeJson.dumps(
            {"traces": [{"y": (1.0, float("nan"))}, {"meta": {"e": float("inf")}}]}
        )

        assert strict_loads(dumped) == {
            "traces": [{"y": [1.0, None]}, {"meta": {"e": None}}]
        }

    def test_finite_payloads_pass_through(self):
        payload = {"a": 1, "b": [1.5, "x", None, True], "c": 7e300}

        assert strict_loads(_NanSafeJson.dumps(payload)) == payload

    def test_loads_stays_standard(self):
        assert _NanSafeJson.loads('{"a": 1.5}') == {"a": 1.5}


class TestSocketPacketEncoding:
    def test_emitted_packets_are_strict_json(self):
        # Importing the server module wires the codec into the socket.io packet
        # class, so every emitted packet encodes non-finite floats as null.
        pkt = sio_packet.Packet(
            sio_packet.EVENT,
            data=["visualization_signal_sum_spectrum", {"y": [float("nan")]}],
        )

        encoded = pkt.encode()

        assert "NaN" not in encoded
        assert '"y":[null]' in encoded


class TestNumpyScalars:
    """A numpy scalar other than float64 is sent, and the emitter is named."""

    @pytest.mark.parametrize(
        ("scalar", "expected"),
        [
            pytest.param(np.float32(1.5), 1.5, id="float32"),
            pytest.param(np.int64(3), 3, id="int64"),
            pytest.param(np.bool_(True), True, id="bool"),
            pytest.param(np.bool_(False), False, id="bool-false"),
        ],
    )
    def test_a_finite_scalar_is_sent_as_its_python_value(self, scalar, expected):
        dumped = _NanSafeJson.dumps(["ion_focus", {"rows": [(scalar,)]}])

        loaded = strict_loads(dumped)
        assert loaded == ["ion_focus", {"rows": [[expected]]}]
        # The JSON type survives too: a bool stays a bool, an int an int.
        assert type(loaded[1]["rows"][0][0]) is type(expected)

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(np.float32("nan"), id="float32-nan"),
            pytest.param(np.float32("inf"), id="float32-inf"),
            pytest.param(np.float32("-inf"), id="float32-minus-inf"),
            pytest.param(np.float16("nan"), id="float16-nan"),
        ],
    )
    def test_a_non_finite_scalar_is_sent_as_null(self, value):
        data = ["ion_focus", {"height": value, "nested": [{"e": value}]}]

        dumped = _NanSafeJson.dumps(data)

        assert strict_loads(dumped) == [
            "ion_focus",
            {"height": None, "nested": [{"e": None}]},
        ]

    def test_no_packet_with_a_bare_non_finite_literal_leaves_the_codec(self):
        pkt = sio_packet.Packet(
            sio_packet.EVENT,
            data=[
                "visualization_signal_sum_spectrum",
                {"y": [np.float32("nan"), np.float32("inf"), np.float32("-inf")]},
            ],
        )

        encoded = pkt.encode()

        assert "NaN" not in encoded
        assert "Infinity" not in encoded
        assert '"y":[null,null,null]' in encoded

    def test_one_warning_per_packet_names_the_event_with_its_fingerprint(self):
        data = [
            "ion_focus",
            {"a": np.float32(1.0), "b": [np.int64(2)] * 3, "c": np.float32("nan")},
        ]

        with captured_logs("WARNING") as records:
            _NanSafeJson.dumps(data)

        assert [r["level"].name for r in records] == ["WARNING"]
        assert "ion_focus" in records[0]["message"]
        assert records[0]["extra"][SENTRY_FINGERPRINT] == [
            "socket-numpy-scalar:ion_focus"
        ]

    def test_each_event_has_its_own_fingerprint(self):
        with captured_logs("WARNING") as records:
            _NanSafeJson.dumps(["first", np.int64(1)])
            _NanSafeJson.dumps(["second", np.int64(1)])

        assert [r["extra"][SENTRY_FINGERPRINT] for r in records] == [
            ["socket-numpy-scalar:first"],
            ["socket-numpy-scalar:second"],
        ]

    def test_data_without_an_event_name_is_still_sent_and_said_so(self):
        # An ack's data is the handler's return values, with no event name.
        with captured_logs("WARNING") as records:
            dumped = _NanSafeJson.dumps([np.int64(1), {"n": np.int64(2)}])

        assert strict_loads(dumped) == [1, {"n": 2}]
        assert records[0]["extra"][SENTRY_FINGERPRINT] == [
            "socket-numpy-scalar:<no event name>"
        ]

    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param(["evt", {"a": 1, "b": [1.5, "x", None, True]}], id="plain"),
            # float64 subclasses float and has always been sent as a float.
            pytest.param(
                ["evt", {"a": np.float64(2.5), "n": np.float64("nan")}], id="float64"
            ),
            # str_ subclasses str and has always been sent as text.
            pytest.param(["evt", {"s": np.str_("C6H6")}], id="str_"),
        ],
    )
    def test_a_payload_without_numpy_scalars_to_convert_logs_nothing(self, payload):
        with captured_logs("WARNING") as records:
            _NanSafeJson.dumps(payload)

        assert records == []

    def test_a_numpy_array_fails_as_it_always_has(self):
        with pytest.raises(TypeError, match="ndarray"):
            _NanSafeJson.dumps(["evt", {"y": np.array([1.0, 2.0])}])

    def test_a_numpy_dict_key_is_sent_and_said_so(self):
        with captured_logs("WARNING") as records:
            dumped = _NanSafeJson.dumps(["evt", {np.int64(3): 1, "a": 2}])

        assert strict_loads(dumped) == ["evt", {"3": 1, "a": 2}]
        assert [r["extra"][SENTRY_FINGERPRINT] for r in records] == [
            ["socket-numpy-scalar:evt"]
        ]

    @pytest.mark.parametrize(
        "scalar",
        [np.longdouble(1.5), np.clongdouble(1 + 2j)],
        ids=["longdouble", "clongdouble"],
    )
    def test_a_scalar_with_no_python_value_fails_as_it_always_has(self, scalar):
        with captured_logs("WARNING") as records:
            with pytest.raises(TypeError, match="not JSON serializable"):
                _NanSafeJson.dumps(["evt", {"v": scalar}])

        assert records == []

    @pytest.mark.parametrize(
        "scalar",
        [
            np.datetime64("2024-01-01T00:00:00", "ns"),
            np.datetime64("2024-01-01", "D"),
            np.timedelta64(5, "ns"),
        ],
        ids=["datetime64-ns", "datetime64-D", "timedelta64-ns"],
    )
    def test_a_numpy_date_fails_rather_than_leaving_as_an_integer(self, scalar):
        # .item() of a datetime64[ns] is an integer of nanoseconds, which the
        # client would read as a wrong value; the packet is refused instead.
        with captured_logs("WARNING") as records:
            with pytest.raises(TypeError, match="not JSON serializable"):
                _NanSafeJson.dumps(["evt", {"v": scalar}])

        assert records == []
