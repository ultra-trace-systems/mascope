"""
Tests: the scope document (``api/models/scope.py``) and the figure route's
body (``api/models/figures.py``) accept what ``docs/dev/time_scopes.md``
section 4.1 describes and refuse the rest, so a client's schema is final
from the first route that takes a scope.
"""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from mascope_backend.api.models.figures import FIGURE_KINDS, FigureBody
from mascope_backend.api.models.scope import NOT_SERVED, Scope


def _scope(range_: dict, **fields) -> dict:
    return {"v": 1, "range": range_, **fields}


BATCH = {"kind": "batch", "batch": "b1"}


def test_a_batch_scope_defaults_to_every_chemistry_in_the_instrument_zone():
    scope = Scope.model_validate(_scope(BATCH))

    assert scope.range.kind == "batch"
    assert scope.instruments == [] and scope.modes == []
    assert scope.polarity is None
    assert scope.tz == "instrument"


def test_a_window_reads_a_time_without_an_offset_as_utc():
    scope = Scope.model_validate(
        _scope(
            {
                "kind": "window",
                "batch": "b1",
                "t0": "2026-06-03T06:00:00",
                "t1": "2026-06-03T09:00:00+03:00",
            }
        )
    )

    assert scope.range.t0 == datetime(2026, 6, 3, 6, tzinfo=timezone.utc)
    assert scope.range.t1 == datetime(2026, 6, 3, 6, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "range_",
    [
        {"kind": "batch"},
        {"kind": "batch", "batch": ""},
        {"kind": "window", "t0": "2026-06-03", "t1": "2026-06-04"},
        {"kind": "window", "batch": "b1", "t0": "2026-06-04", "t1": "2026-06-03"},
        {"kind": "window", "batch": "b1", "t0": "2026-06-03"},
        {"kind": "range", "start": "2026-06-08", "end": "2026-06-01"},
        {"kind": "now"},
        {"kind": "now", "last": "PT30M", "samples": 5},
        {"kind": "now", "last": "PT0S"},
        {"kind": "now", "samples": 0},
        {"kind": "batch", "batch": "b1", "t0": "2026-06-03"},
        {"kind": "month", "batch": "b1"},
    ],
)
def test_a_range_that_says_too_little_or_too_much_is_refused(range_):
    with pytest.raises(ValidationError):
        Scope.model_validate(_scope(range_))


def test_a_window_may_be_one_instant():
    scope = Scope.model_validate(
        _scope(
            {"kind": "window", "batch": "b1", "t0": "2026-06-03", "t1": "2026-06-03"}
        )
    )

    assert scope.range.t0 == scope.range.t1


@pytest.mark.parametrize(
    "range_",
    [
        {"kind": "range", "start": "2026-06-01", "end": "2026-06-08"},
        {"kind": "now", "last": "PT30M"},
        {"kind": "now", "last": 1800},
        {"kind": "now", "samples": 10},
    ],
)
def test_the_kinds_no_route_serves_yet_are_still_valid_scopes(range_):
    scope = Scope.model_validate(_scope(range_))

    assert scope.range.kind in NOT_SERVED
    if range_.get("last") is not None:
        assert scope.range.last == timedelta(minutes=30)


@pytest.mark.parametrize(
    "fields",
    [
        {"v": 2},
        {"instruments": ["i1", "i2"]},
        {"polarity": "positive"},
        {"tz": "Mars/Olympus"},
        # A zone area is a directory of zones, and a long name no file
        {"tz": "Europe"},
        {"tz": "x" * 300},
        {"colour": "red"},
    ],
)
def test_a_scope_the_document_does_not_describe_is_refused(fields):
    with pytest.raises(ValidationError):
        Scope.model_validate({**_scope(BATCH), **fields})


def test_a_scope_names_each_mode_once_and_takes_an_iana_zone():
    scope = Scope.model_validate(
        _scope(BATCH, modes=["m1", "m2", "m1"], tz="Europe/Helsinki", polarity="-")
    )

    assert scope.modes == ["m1", "m2"]
    assert scope.tz == "Europe/Helsinki"


# --- the figure route's body -----------------------------------------------------


@pytest.mark.parametrize("kind", FIGURE_KINDS)
def test_a_figure_body_takes_its_kinds_parameters(kind):
    body = FigureBody.model_validate(
        {"kind": kind, "scope": _scope(BATCH), "params": {"species": "top:3"}}
    )

    assert body.params == {"species": "top:3"}


@pytest.mark.parametrize(
    ("kind", "params", "said"),
    [
        ("species_series", {"start": "2026-06-03"}, "scope.range.t0"),
        ("species_series", {"end": "2026-06-03"}, "scope.range.t1"),
        ("diurnal", {"tz": "UTC"}, "scope.tz"),
        ("period_boxes", {"layout": "overlay"}, "takes no parameter 'layout'"),
    ],
)
def test_a_figure_body_refuses_a_parameter_its_kind_does_not_take(kind, params, said):
    with pytest.raises(ValidationError, match=said.replace(".", r"\.")):
        FigureBody.model_validate(
            {"kind": kind, "scope": _scope(BATCH), "params": params}
        )


@pytest.mark.parametrize("kind", ["coverage", "spectrogram", "nothing"])
def test_a_figure_body_refuses_a_kind_the_route_does_not_draw(kind):
    with pytest.raises(ValidationError):
        FigureBody.model_validate({"kind": kind, "scope": _scope(BATCH)})
