"""
Tests: the sample filter, version 1, as it is read.

The filter is the one JSON object the finder, the SDK and a batch's recipe
share (``api/new/samples/search/filter_schema.py``). Read here without a
database: what it accepts, what it refuses, and how it normalises a value so
that two spellings of one filter are the same JSON.
"""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from mascope_backend.api.new.samples.search.filter_schema import (
    MZ_FACET_STEP,
    NOT_YET,
    SampleFilter,
)


def _read(**clauses) -> SampleFilter:
    return SampleFilter.model_validate({"v": 1, **clauses})


def test_the_version_alone_selects_everything():
    sample_filter = _read()

    assert sample_filter.canonical() == {"v": 1}


@pytest.mark.parametrize("document", [{}, {"v": 2}, {"v": 0}, {"v": "1x"}])
def test_a_filter_of_no_version_or_another_is_refused(document):
    with pytest.raises(ValidationError):
        SampleFilter.model_validate(document)


@pytest.mark.parametrize(
    "clause",
    [
        {"instruments": ["a"]},
        {"or": [{"polarity": ["+"]}]},
        {"datetime_utc": {"from": "2026-01-01T00:00:00Z", "last": "30d"}},
        {"mz_range": {"covers": [1, 2], "within": [0, 3]}},
        {"ms2": {"has": True, "count": 2}},
        {"ms2": {"precursor": {"mz": 137.1, "tolerance": 0.01, "charge": 1}}},
    ],
)
def test_a_clause_or_key_it_does_not_know_is_refused(clause):
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        _read(**clause)


@pytest.mark.parametrize(
    "metadata",
    [[{"field": "environment", "op": "any_of", "value": ["forest"]}], [], None],
)
def test_the_metadata_clause_is_refused_with_its_own_message(metadata):
    with pytest.raises(ValidationError) as raised:
        _read(metadata=metadata)

    assert NOT_YET["metadata"] in str(raised.value)
    assert "Extra inputs" not in str(raised.value)


@pytest.mark.parametrize(
    "clause", ["instrument", "chemistry", "polarity", "instrument_type", "method"]
)
def test_an_empty_list_is_refused_not_read_as_nothing(clause):
    with pytest.raises(ValidationError):
        _read(**{clause: []})


@pytest.mark.parametrize(
    "clause",
    ["instrument", "chemistry", "polarity", "instrument_type", "method", "ms2"],
)
def test_a_null_clause_selects_everything(clause):
    assert _read(**{clause: None}).canonical() == {"v": 1}


def test_instrument_names_are_folded_and_kept_once():
    sample_filter = _read(instrument=["Other\t", " ORBI-1 ", "orbi-1"])

    assert sample_filter.instrument == ["orbi-1", "other"]


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_instrument_name_is_refused(blank):
    with pytest.raises(ValidationError, match="blank"):
        _read(instrument=["orbi-1", blank])


def test_chemistry_keys_are_put_in_order_and_kept_once():
    sample_filter = _read(chemistry=["mechC", "mechB,mechA", "mechA,mechB"])

    assert sample_filter.chemistry == ["mechA,mechB", "mechC"]


def test_spaces_around_a_mechanism_id_are_dropped():
    sample_filter = _read(chemistry=["mechB, mechA", " mechC "])

    assert sample_filter.chemistry == ["mechA,mechB", "mechC"]


def test_the_chemistry_of_no_mechanisms_is_a_key():
    assert _read(chemistry=[""]).chemistry == [""]


def test_method_names_are_keyed_as_the_method_key_keys_them():
    sample_filter = _read(
        method=[
            r"C:\Xcalibur\methods\Group A\Negative 50-750.meth",
            "negative 50-750.METH",
            "/srv/methods/other.meth",
            "CurrentAcquisition.ini",
        ]
    )

    assert sample_filter.method == ["", "negative 50-750.meth", "other.meth"]


@pytest.mark.parametrize(
    ("clause", "values", "expected"),
    [
        ("polarity", ["-", "+", "-"], ["+", "-"]),
        ("instrument_type", ["tof", "tof", "orbi"], ["orbi", "tof"]),
    ],
)
def test_a_repeated_value_counts_once_in_order(clause, values, expected):
    assert getattr(_read(**{clause: values}), clause) == expected


@pytest.mark.parametrize(
    ("clause", "value"),
    [("polarity", ["+-"]), ("polarity", ["pos"]), ("instrument_type", ["qtof"])],
)
def test_a_value_outside_its_vocabulary_is_refused(clause, value):
    with pytest.raises(ValidationError):
        _read(**{clause: value})


@pytest.mark.parametrize(
    ("clause", "one", "other", "expected"),
    [
        ("chemistry", ["a", None], [None, "a", None], ["a", None]),
        ("polarity", ["-", None], [None, "-", None], ["-", None]),
        ("chemistry", [None], [None, None], [None]),
        ("polarity", [None], [None, None], [None]),
    ],
)
def test_a_null_chemistry_or_polarity_is_kept_once_and_last(
    clause, one, other, expected
):
    """The null selects the samples with none, the facet's null bucket."""
    dumped = _read(**{clause: one}).canonical()

    assert dumped == _read(**{clause: other}).canonical()
    assert dumped == {"v": 1, clause: expected}
    assert SampleFilter.model_validate(dumped).canonical() == dumped


def test_the_chemistry_of_no_mechanisms_is_not_the_null():
    assert _read(chemistry=["", None]).chemistry == ["", None]


@pytest.mark.parametrize("clause", ["instrument", "instrument_type", "method"])
def test_a_null_in_another_list_is_refused(clause):
    value = "orbi" if clause == "instrument_type" else "x"
    with pytest.raises(ValidationError):
        _read(**{clause: [value, None]})


def test_a_time_with_no_offset_is_read_as_utc():
    sample_filter = _read(datetime_utc={"from": "2026-06-01T00:00:00", "to": None})

    assert sample_filter.datetime_utc.from_ == datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert sample_filter.canonical()["datetime_utc"] == {"from": "2026-06-01T00:00:00Z"}


def test_a_time_with_an_offset_keeps_its_instant():
    sample_filter = _read(datetime_utc={"to": "2026-06-01T03:00:00+03:00"})

    assert sample_filter.datetime_utc.to == datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert sample_filter.datetime_utc.from_ is None
    assert sample_filter.canonical()["datetime_utc"] == {"to": "2026-06-01T00:00:00Z"}


@pytest.mark.parametrize(
    "time_range",
    [{"from": "0001-01-01T00:00:00+03:00"}, {"to": "9999-12-31T23:00:00-03:00"}],
)
def test_a_time_that_leaves_the_calendar_in_utc_is_refused(time_range):
    with pytest.raises(ValidationError, match="outside the years 1 to 9999"):
        _read(datetime_utc=time_range)


@pytest.mark.parametrize(
    ("time_range", "in_utc"),
    [
        (
            {"from": "0001-01-01T00:00:00-03:00"},
            datetime(1, 1, 1, 3, tzinfo=timezone.utc),
        ),
        (
            {"from": "9999-12-31T23:00:00+03:00"},
            datetime(9999, 12, 31, 20, tzinfo=timezone.utc),
        ),
    ],
)
def test_a_time_at_an_end_of_the_calendar_that_stays_in_it_is_read(time_range, in_utc):
    assert _read(datetime_utc=time_range).datetime_utc.from_ == in_utc


@pytest.mark.parametrize("open_range", [{}, {"from": None, "to": None}])
def test_a_time_range_open_at_both_ends_is_left_out(open_range):
    sample_filter = _read(datetime_utc=open_range)

    assert sample_filter.datetime_utc is None
    assert sample_filter.canonical() == {"v": 1}


@pytest.mark.parametrize("gap", [timedelta(0), timedelta(hours=-1)])
def test_a_range_that_ends_at_or_before_its_start_is_refused(gap):
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    with pytest.raises(ValidationError, match="half-open"):
        _read(
            datetime_utc={
                "from": start.isoformat(),
                "to": (start + gap).isoformat(),
            }
        )


@pytest.mark.parametrize("relative", ["now-30d", "last 30 days", "P30D"])
def test_a_relative_time_is_refused(relative):
    with pytest.raises(ValidationError):
        _read(datetime_utc={"from": relative})


@pytest.mark.parametrize("form", ["covers", "overlaps", "rounded"])
def test_each_m_z_form_reads(form):
    mz_range = _read(mz_range={form: [100, 600]}).mz_range

    assert mz_range.form == (form, (100.0, 600.0))


def test_the_m_z_form_none_reads_and_dumps_as_itself():
    sample_filter = _read(mz_range={"none": True})

    assert sample_filter.mz_range.form == ("none", None)
    assert sample_filter.canonical() == {"v": 1, "mz_range": {"none": True}}


def test_a_rounded_range_may_be_one_step():
    assert _read(mz_range={"rounded": [0, 0]}).mz_range.form == (
        "rounded",
        (0.0, 0.0),
    )


def test_the_facet_step_is_ten():
    """Part of version 1: a stored rounded clause means what the step says."""
    assert MZ_FACET_STEP == 10.0


@pytest.mark.parametrize(
    "mz_range",
    [{"rounded": [55, 750]}, {"rounded": [50, 745]}, {"rounded": [50.3, 750]}],
)
def test_a_rounded_end_off_the_step_is_refused_naming_the_step(mz_range):
    with pytest.raises(ValidationError, match="multiple of 10"):
        _read(mz_range=mz_range)


def test_a_rounded_range_out_of_order_is_refused():
    with pytest.raises(ValidationError, match="high is below low"):
        _read(mz_range={"rounded": [750, 50]})


def test_one_m_z_is_a_range():
    assert _read(mz_range={"covers": [137.1, 137.1]}).mz_range.form == (
        "covers",
        (137.1, 137.1),
    )


@pytest.mark.parametrize(
    "mz_range",
    [
        {},
        {"covers": [100, 600], "overlaps": [100, 600]},
        {"covers": [600, 100]},
        {"overlaps": [-1, 100]},
        {"covers": [100, "inf"]},
        {"covers": [100]},
        {"covers": [100, 200, 300]},
        {"none": False},
        {"none": None},
        {"none": "yes"},
        {"none": 1},
        {"none": True, "rounded": [50, 750]},
        {"rounded": [50, 750], "covers": [50, 750]},
        {"rounded": [-10, 750]},
    ],
)
def test_an_m_z_range_of_another_shape_is_refused(mz_range):
    with pytest.raises(ValidationError):
        _read(mz_range=mz_range)


@pytest.mark.parametrize("has", [True, False])
def test_each_ms2_has_reads_and_dumps_as_itself(has):
    sample_filter = _read(ms2={"has": has})

    assert sample_filter.ms2.has is has
    assert sample_filter.ms2.precursor is None
    assert sample_filter.canonical() == {"v": 1, "ms2": {"has": has}}


def test_an_ms2_precursor_reads_with_its_tolerance_alone():
    sample_filter = _read(ms2={"precursor": {"mz": 137.096, "tolerance": 0.005}})

    precursor = sample_filter.ms2.precursor
    assert (precursor.mz, precursor.tolerance) == (137.096, 0.005)
    assert precursor.activation_kind is None
    assert precursor.nce is None
    assert sample_filter.ms2.has is None
    assert sample_filter.canonical() == {
        "v": 1,
        "ms2": {"precursor": {"mz": 137.096, "tolerance": 0.005}},
    }


def test_an_ms2_precursor_reads_with_an_activation_and_an_nce_range():
    sample_filter = _read(
        ms2={
            "precursor": {
                "mz": 137,
                "tolerance": 0,
                "activation_kind": "cid@hcd",
                "nce": [25, 25],
            }
        }
    )

    assert sample_filter.canonical() == {
        "v": 1,
        "ms2": {
            "precursor": {
                "mz": 137.0,
                "tolerance": 0.0,
                "activation_kind": "cid@hcd",
                "nce": [25.0, 25.0],
            }
        },
    }
    assert SampleFilter.model_validate(sample_filter.canonical()) == sample_filter


def test_an_activation_kind_is_kept_as_written():
    """Compared as the inventory stores it: nothing is folded."""
    sample_filter = _read(
        ms2={"precursor": {"mz": 137, "tolerance": 0.01, "activation_kind": " HCD"}}
    )

    assert sample_filter.ms2.precursor.activation_kind == " HCD"


@pytest.mark.parametrize(
    "ms2",
    [
        {},
        {"has": None},
        {"has": True, "precursor": {"mz": 137.1, "tolerance": 0.01}},
        {"has": False, "precursor": {"mz": 137.1, "tolerance": 0.01}},
        {"has": "maybe"},
        {"precursor": None},
        {"precursor": {"mz": 137.1}},
        {"precursor": {"mz": 137.1, "tolerance": None}},
        {"precursor": {"mz": 137.1, "tolerance": -0.001}},
        {"precursor": {"mz": 137.1, "tolerance": "inf"}},
        {"precursor": {"mz": 137.1, "tolerance": "nan"}},
        {"precursor": {"tolerance": 0.01}},
        {"precursor": {"mz": 0, "tolerance": 0.01}},
        {"precursor": {"mz": -137.1, "tolerance": 0.01}},
        {"precursor": {"mz": "inf", "tolerance": 0.01}},
        {"precursor": {"mz": 137.1, "tolerance": 0.01, "nce": [35, 25]}},
        {"precursor": {"mz": 137.1, "tolerance": 0.01, "nce": [25]}},
        {"precursor": {"mz": 137.1, "tolerance": 0.01, "nce": [25, "inf"]}},
        {"precursor": {"mz": 137.1, "tolerance": 0.01, "activation_kind": 7}},
        {"precursor": [137.1, 0.01]},
        {"present": True},
    ],
)
def test_an_ms2_clause_of_another_shape_is_refused(ms2):
    with pytest.raises(ValidationError):
        _read(ms2=ms2)


@pytest.mark.parametrize(
    ("ms2", "message"),
    [
        ({}, "exactly one of 'has' and 'precursor'"),
        (
            {"has": True, "precursor": {"mz": 137.1, "tolerance": 0.01}},
            "exactly one of 'has' and 'precursor'",
        ),
        (
            {"precursor": {"mz": 137.1, "tolerance": 0.01, "nce": [35, 25]}},
            "high is below low",
        ),
        ({"precursor": {"mz": 137.1}}, "tolerance"),
    ],
)
def test_an_ms2_clause_of_another_shape_says_why(ms2, message):
    with pytest.raises(ValidationError, match=message):
        _read(ms2=ms2)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (
            {"datetime_utc": {"from": "2026-06-01T03:00:00+03:00"}},
            {"datetime_utc": {"from": "2026-06-01T00:00:00Z"}},
        ),
        (
            {"datetime_utc": {"to": "2026-05-31T19:00:00.000-05:00"}},
            {"datetime_utc": {"to": "2026-06-01T00:00:00"}},
        ),
        ({"datetime_utc": {}}, {}),
        ({"datetime_utc": {"from": None, "to": None}}, {}),
        ({"instrument": ["Orbi-2", "orbi-1"]}, {"instrument": ["ORBI-1", "orbi-2"]}),
        ({"chemistry": ["m3", "m2, m1"]}, {"chemistry": ["m1,m2", "m3"]}),
        ({"polarity": ["-", "+"]}, {"polarity": ["+", "-"]}),
        ({"instrument_type": ["tof", "orbi"]}, {"instrument_type": ["orbi", "tof"]}),
        ({"method": ["b.meth", "A.meth"]}, {"method": ["a.meth", "B.METH"]}),
        ({"ms2": None}, {}),
        (
            {"ms2": {"precursor": {"mz": "137", "tolerance": 1e-2, "nce": None}}},
            {"ms2": {"precursor": {"mz": 137.0, "tolerance": 0.01}}},
        ),
    ],
)
def test_two_spellings_of_one_filter_are_one_json(one, other):
    assert _read(**one).canonical() == _read(**other).canonical()


def test_the_canonical_filter_reads_back_as_itself():
    sample_filter = _read(
        datetime_utc={"from": "2026-06-01T00:00:00Z", "to": "2026-07-01T00:00:00Z"},
        instrument=["ORBI-1"],
        chemistry=["b,a"],
        polarity=["-"],
        mz_range={"overlaps": [50, 750]},
        instrument_type=["orbi"],
        method=["X.meth"],
        ms2={"has": False},
    )

    canonical = sample_filter.canonical()

    assert canonical == {
        "v": 1,
        "datetime_utc": {
            "from": "2026-06-01T00:00:00Z",
            "to": "2026-07-01T00:00:00Z",
        },
        "instrument": ["orbi-1"],
        "chemistry": ["a,b"],
        "polarity": ["-"],
        "mz_range": {"overlaps": [50.0, 750.0]},
        "instrument_type": ["orbi"],
        "method": ["x.meth"],
        "ms2": {"has": False},
    }
    assert SampleFilter.model_validate(canonical) == sample_filter
