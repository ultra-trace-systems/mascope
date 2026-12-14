"""A TOF file whose own spectrum cannot carry its peak width and shape takes a
neighbouring file's (MAS-1667).

Through ``_process_file`` of the TOF processor, with the server and the
filestore stubbed. With a lender at hand, the file's peaks are detected with
the lender's functions where its own fit failed or came out more than 1.3
times off, and the row stored for the file says where they came from; the
blank test and a failed fit of its own no longer make it a blank, a
detection that finds nothing does. With no lender, everything is as it was.
An Orbitrap file never asks for a lender.
"""

from functools import partial
from queue import Queue
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests
import xarray as xr
from test_utils import captured_logs

import mascope_backend.file_converter.base_processor as base_processor
from mascope_backend.api.new.instrument_configs.borrow import Lender
from mascope_backend.api.new.instrument_configs.schemas import PeakShape
from mascope_backend.file_converter import api
from mascope_signal.instrument_func.fit import InsufficientPeaksError, r_tof
from mascope_thermo.processor import RawProcessor
from mascope_tofwerk.processor import H5Processor


FILENAME = "TOF-1_2026.11.03-12h00m00s_ambient"
_A, _B = 2.0e-4, 0.01

LENDER = Lender(
    sample_file_id="lender-file",
    filename="TOF-1_2026.11.03-11h52m00s_reagent",
    instrument_function_id="lender-function",
    gap_s=-480.0,
    peakshape={"x": [-1.0, 0.0, 1.0], "y": [0.2, 1.0, 0.2]},
    resolution_function=[_A, _B],
)


def _own_fit(scale: float):
    """The processor's own fit, as ``_process_instrument_config`` returns it:
    widths ``scale`` times the lender's."""
    peakshape = {"x": np.array([-2.0, 0.0, 2.0]), "y": np.array([0.1, 1.0, 0.1])}
    a, b = _A * scale, _B * scale
    return (
        PeakShape(x=[-2.0, 0.0, 2.0], y=[0.1, 1.0, 0.1]),
        [a, b],
        peakshape,
        partial(r_tof, a=a, b=b),
    )


@pytest.fixture
def converter(monkeypatch):
    """A TOF processor over stubs that log what reached them in ``calls``.

    Set ``lender`` (a Lender, None, or an exception the lookup raises),
    ``blank`` (the blank test's answer), ``own`` (the own fit, or an
    exception it raises) and ``no_peaks`` (whether detection found nothing).
    """
    state = SimpleNamespace(
        lender=LENDER, blank=False, own=_own_fit(1.0), no_peaks=False, calls=[]
    )
    calls = state.calls

    def _fetch_lender(props, access_token):
        calls.append(("lender lookup", props.filename, access_token))
        if isinstance(state.lender, Exception):
            raise state.lender
        return state.lender

    def _blank(self):
        calls.append("blank test")
        return state.blank

    def _fit(props):
        calls.append("own fit")
        if isinstance(state.own, Exception):
            raise state.own
        return state.own

    def _config(props, peakshape, resolution_function, access_token, borrowed_from):
        calls.append(("config", peakshape, resolution_function, borrowed_from))
        return "file-function"

    monkeypatch.setattr(base_processor, "fetch_lender", _fetch_lender)
    monkeypatch.setattr(base_processor, "create_instrument_config_db_record", _config)
    monkeypatch.setattr(
        base_processor,
        "create_sample_file_db_record",
        lambda props, function_id, **_: calls.append(("record", function_id)),
    )
    monkeypatch.setattr(
        base_processor,
        "write_empty_peak_timeseries",
        lambda filename: calls.append("empty store"),
    )
    monkeypatch.setattr(H5Processor, "_is_blank_measurement", property(_blank))

    processor = H5Processor(
        socket_client=None, file_queue=Queue(), shutdown_event=Event()
    )
    processor.file_to_process = f"{FILENAME}.h5"
    monkeypatch.setattr(processor, "_create_filestore_directory", lambda *_: None)
    monkeypatch.setattr(processor, "_emit_progress_notification", lambda _: None)
    monkeypatch.setattr(
        processor,
        "_get_file_context",
        lambda: SimpleNamespace(access_token="uploader-token", device_id=None),
    )
    monkeypatch.setattr(processor, "_process_instrument_config", _fit)
    monkeypatch.setattr(
        processor,
        "_compute_peaks",
        lambda filename, functions: calls.append(("peaks", functions)),
    )

    def _no_peaks(filename):
        calls.append("peaks found?")
        return state.no_peaks

    monkeypatch.setattr(processor, "_detected_no_peaks", _no_peaks)
    state.process = lambda: processor._process_file(
        SimpleNamespace(filename=FILENAME), processor.file_to_process
    )
    state.processor = processor
    return state


def _step(calls, name):
    """The one call named ``name``."""
    (found,) = [
        call for call in calls if (call[0] if isinstance(call, tuple) else call) == name
    ]
    return found


def _detected_with(calls):
    peakshape, resolution_function = _step(calls, "peaks")[1]
    return peakshape["x"].tolist(), resolution_function.keywords


class TestWithALender:
    def test_an_own_fit_that_fails_takes_the_lenders(self, converter):
        converter.own = InsufficientPeaksError("2 peaks")

        converter.process()

        calls = converter.calls
        assert _detected_with(calls) == ([-1.0, 0.0, 1.0], {"a": _A, "b": _B})
        _, peakshape, resolution_function, borrowed_from = _step(calls, "config")
        assert peakshape == PeakShape(**LENDER.peakshape)
        assert resolution_function == [_A, _B]
        assert borrowed_from == {
            "sample_file_id": "lender-file",
            "filename": LENDER.filename,
            "instrument_function_id": "lender-function",
            "gap_s": -480.0,
            "reason": "own_fit_failed",
            "width_ratio": None,
        }
        assert ("record", "file-function") in calls
        assert "empty store" not in calls

    def test_an_own_width_1_5_times_off_takes_the_lenders(self, converter):
        converter.own = _own_fit(1.5)

        converter.process()

        calls = converter.calls
        assert _detected_with(calls) == ([-1.0, 0.0, 1.0], {"a": _A, "b": _B})
        borrowed_from = _step(calls, "config")[3]
        assert borrowed_from["reason"] == "width_differs"
        assert borrowed_from["width_ratio"] == pytest.approx(1.5)
        assert _step(calls, "config")[2] == [_A, _B]

    def test_an_own_width_1_1_times_off_keeps_its_own(self, converter):
        converter.own = _own_fit(1.1)

        converter.process()

        calls = converter.calls
        assert _detected_with(calls) == (
            [-2.0, 0.0, 2.0],
            {"a": _A * 1.1, "b": _B * 1.1},
        )
        assert _step(calls, "config")[1:] == (
            converter.own[0],
            converter.own[1],
            None,
        )
        assert ("record", "file-function") in calls

    def test_a_file_the_blank_test_calls_blank_is_detected(self, converter):
        """Signal-to-noise below 10 no longer makes a file with a lender a
        blank: the blank test is not asked, and its peaks are detected."""
        converter.blank = True

        converter.process()

        calls = converter.calls
        assert "blank test" not in calls
        assert _step(calls, "peaks")
        assert ("record", "file-function") in calls

    def test_a_detection_that_finds_nothing_makes_a_blank(self, converter):
        """The one way a file with a lender is a blank: stored as one, with
        no instrument function row."""
        converter.own = InsufficientPeaksError("0 peaks")
        converter.no_peaks = True

        converter.process()

        calls = converter.calls
        assert _step(calls, "peaks")
        assert calls[-2:] == ["empty store", ("record", None)]
        assert not [c for c in calls if isinstance(c, tuple) and c[0] == "config"]

    def test_the_lender_is_asked_with_the_files_props_and_the_uploaders_token(
        self, converter
    ):
        converter.process()

        assert converter.calls[0] == ("lender lookup", FILENAME, "uploader-token")


class TestWithoutALender:
    """Everything as before files could borrow."""

    @pytest.fixture(autouse=True)
    def _alone(self, converter):
        converter.lender = None

    def test_the_own_fit_is_used_and_stored_as_its_own(self, converter):
        converter.own = _own_fit(1.5)

        converter.process()

        calls = converter.calls
        assert "blank test" in calls
        assert _detected_with(calls)[1] == {"a": _A * 1.5, "b": _B * 1.5}
        assert _step(calls, "config")[3] is None
        assert "peaks found?" not in calls
        assert ("record", "file-function") in calls

    def test_a_blank_by_the_blank_test_is_a_blank(self, converter):
        converter.blank = True

        converter.process()

        assert converter.calls[1:] == ["blank test", "empty store", ("record", None)]

    def test_an_own_fit_that_fails_makes_a_blank(self, converter):
        converter.own = InsufficientPeaksError("2 peaks")

        converter.process()

        assert converter.calls[-3:] == ["own fit", "empty store", ("record", None)]

    def test_a_lookup_that_fails_is_reported_and_read_as_no_lender(self, converter):
        converter.lender = RuntimeError("Failed to look for a lender: HTTP 500")
        converter.blank = True

        with captured_logs() as records:
            converter.process()

        assert converter.calls[1:] == ["blank test", "empty store", ("record", None)]
        (warning,) = [r for r in records if r["level"].name == "WARNING"]
        assert FILENAME in warning["message"]


def test_an_orbitrap_file_never_asks_for_a_lender(monkeypatch):
    asked = []
    monkeypatch.setattr(
        base_processor, "fetch_lender", lambda *args: asked.append(args) or LENDER
    )
    processor = RawProcessor(
        socket_client=None, file_queue=Queue(), shutdown_event=Event()
    )
    processor._get_file_context = lambda: SimpleNamespace(access_token="token")

    assert processor._find_lender(SimpleNamespace(filename="ORBI-1_x")) is None
    assert asked == []


class TestTheLookupRequest:
    """``api.fetch_lender``: what the converter asks the backend."""

    @staticmethod
    def _props():
        return SimpleNamespace(
            filename=FILENAME,
            polarity="+",
            timestamp="2026-11-03T14:00:00",
            utc_offset=7200.0,
            length=120.0,
        )

    def _answer(self, status, body=None):
        response = MagicMock(spec=requests.Response)
        response.status_code = status
        response.json.return_value = body
        return response

    def test_it_sends_the_instrument_polarity_utc_start_and_length(self):
        answer = self._answer(200, {"data": LENDER.to_dict()})
        with patch.object(api.requests, "request", return_value=answer) as request:
            lender = api.fetch_lender(self._props(), "token")

        assert lender == LENDER
        (method, url), kwargs = request.call_args
        assert (method, url.split("/api/")[1]) == ("GET", "instrument_configs/lender")
        assert kwargs["params"] == {
            "instrument": "TOF-1",
            "polarity": "+",
            "datetime_utc": "2026-11-03T12:00:00+00:00",
            "length": 120.0,
        }
        assert kwargs["headers"]["Authorization"] == "Bearer token"

    def test_no_lender_is_none(self):
        with patch.object(
            api.requests, "request", return_value=self._answer(200, {"data": None})
        ):
            assert api.fetch_lender(self._props(), "token") is None

    def test_a_refusal_raises(self):
        with patch.object(api.requests, "request", return_value=self._answer(403)):
            with pytest.raises(Exception, match="HTTP 403"):
                api.fetch_lender(self._props(), "token")


def test_the_row_posted_for_a_borrowed_function_names_its_lender():
    """``api.create_instrument_config_db_record`` sends ``borrowed_from`` when
    there is one, and leaves it out for a fit of the file's own."""
    props = SimpleNamespace(
        filename=FILENAME,
        timestamp="2026-11-03T14:00:00",
        utc_offset=7200.0,
        method_file="",
    )
    response = MagicMock(spec=requests.Response)
    response.status_code = 201
    response.json.return_value = {"data": {"instrument_function_id": "new"}}
    borrowed_from = {"sample_file_id": "lender-file", "reason": "own_fit_failed"}
    peakshape = PeakShape(x=[0.0], y=[1.0])
    with patch.object(api.requests, "request", return_value=response) as request:
        api.create_instrument_config_db_record(
            props, peakshape, [_A, _B], "token", borrowed_from=borrowed_from
        )
        api.create_instrument_config_db_record(props, peakshape, [_A, _B], "token")

    borrowed, own = (call.kwargs["json"] for call in request.call_args_list)
    assert borrowed["borrowed_from"] == borrowed_from
    assert "borrowed_from" not in own
    assert borrowed["datetime_utc"] == "2026-11-03T12:00:00+00:00"


@pytest.mark.parametrize(("peaks", "none_found"), [(0, True), (3, False)])
def test_no_peaks_is_read_off_the_store_detection_wrote(
    tmp_path, monkeypatch, peaks, none_found
):
    import mascope_file.name as m_name

    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    xr.Dataset(
        {"sum_peak_areas": ("mz", np.ones(peaks))},
        coords={"mz": np.arange(peaks, dtype=float) + 60.0},
    ).to_zarr(m_name.filename_to_zarr_path(FILENAME, "peak_timeseries"), mode="w")
    processor = H5Processor(
        socket_client=None, file_queue=Queue(), shutdown_event=Event()
    )

    assert processor._detected_no_peaks(FILENAME) is none_found
