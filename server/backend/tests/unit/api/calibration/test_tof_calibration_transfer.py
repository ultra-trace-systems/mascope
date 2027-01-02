"""
Calibration transfer for TOF files whose mode has no calibrants (MAS-187).

The pure parts: which records lend a calibration, which neighbours are taken,
how their parameters are moved between the files' cut axes and interpolated,
and the record. The crop offset is read from a file on disk. A fit below the
quality bar only by extrapolating lends too, and the record carries its issue
(MAS-1196).
"""

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import h5py
import numpy as np
import pytest
import xarray as xr

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_transfer as transfer,
)
from mascope_tofwerk.calibration import tof_to_mass


T0 = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)

#: A node fit's record, as a source carries it.
FIT = {
    "mode": 0,
    "par": [10850.0, -31300.0],
    "status": "ok",
    "verified": True,
    "quality": {"n_points": 5},
}


#: An issue of each kind the quality bar raises, by its code.
def issue(code):
    return {"code": code, "message": f"The fit fails on {code}."}


#: A node fit stored below the bar only because it extrapolates.
EXTRAPOLATED_FIT = {
    **FIT,
    "status": "poor",
    "quality": {"n_points": 4, "span": [61.99, 187.99]},
    "quality_issues": [
        {
            "code": "extrapolated",
            "message": "Calibrated on 62\u2013188 Th; peaks to 500 Th are extrapolated.",
        }
    ],
    "quality_gate": "warn",
}


def source(
    sample_file_id,
    minutes,
    par=(10850.0, -31300.0),
    mode=0,
    issues=(),
    span=None,
    fixed_p3=None,
):
    return transfer.Source(
        sample_file_id=sample_file_id,
        filename=f"file-{sample_file_id}",
        centre=T0 + timedelta(minutes=minutes),
        mode=mode,
        par=list(par),
        issues=tuple(issues),
        span=span,
        fixed_p3=fixed_p3,
    )


def extrapolating(sample_file_id, minutes, span=(61.99, 187.99), **kwargs):
    return source(
        sample_file_id, minutes, issues=("extrapolated",), span=span, **kwargs
    )


# --- Which records lend a calibration ---


def test_a_node_fit_that_cleared_the_bar_is_a_source():
    assert transfer.is_transfer_source(FIT)
    assert transfer.is_transfer_source(
        {**FIT, "mode": 2, "par": [10850.0, -31300.0, 0.4999]}
    )
    # A curve of node version 3, which version 4 no longer fits, lends until
    # a refit replaces it
    assert transfer.is_transfer_source(
        {
            **FIT,
            "mode": 2,
            "par": [10850.0, -31300.0, 0.4999],
            "quality": {"n_points": 5, "model": {"mode": 2}, "node_version": 3},
        }
    )


def test_a_fit_below_the_bar_only_by_extrapolating_is_a_source():
    assert transfer.is_transfer_source(EXTRAPOLATED_FIT)
    # Flagged twice for it, at both ends say, it is still that one issue
    assert transfer.is_transfer_source(
        {
            **EXTRAPOLATED_FIT,
            "quality_issues": EXTRAPOLATED_FIT["quality_issues"] * 2,
        }
    )
    # An operator's acceptance under the enforce gate makes it verified
    assert transfer.is_transfer_source(
        {**EXTRAPOLATED_FIT, "quality_gate": "enforce", "accepted_by": 3}
    )


@pytest.mark.parametrize(
    "issues",
    [
        [issue("extrapolated"), issue("residual")],
        [issue("residual"), issue("extrapolated")],
        [issue("ions")],
        [issue("lines")],
        [issue("unsealed")],
        [],
        None,
        [{"message": "no code"}],
        [issue("extrapolated"), "extrapolated"],
        "extrapolated",
        7,
    ],
    ids=[
        "extrapolated and residual",
        "residual and extrapolated",
        "ions",
        "lines",
        "unsealed",
        "no issues",
        "issues null",
        "an issue without a code",
        "an issue not a dict",
        "issues not a list",
        "issues a number",
    ],
)
def test_a_fit_below_the_bar_for_anything_else_is_not_a_source(issues):
    record = {**EXTRAPOLATED_FIT, "quality_issues": issues}
    if issues is None:
        del record["quality_issues"]
    assert not transfer.is_transfer_source(record)


@pytest.mark.parametrize(
    "record",
    [
        {**EXTRAPOLATED_FIT, "verified": False},
        {**EXTRAPOLATED_FIT, "status": "failed"},
        {**EXTRAPOLATED_FIT, "status": "transferred"},
        {**EXTRAPOLATED_FIT, "status": "unfitted"},
        {**EXTRAPOLATED_FIT, "status": None},
        {key: value for key, value in EXTRAPOLATED_FIT.items() if key != "quality"},
        {**EXTRAPOLATED_FIT, "par": [10850.0, float("inf")]},
    ],
    ids=[
        "unverified",
        "failed",
        "transferred",
        "converter",
        "no status",
        "no quality",
        "inf",
    ],
)
def test_an_extrapolated_record_lends_only_as_a_verified_poor_fit(record):
    assert not transfer.is_transfer_source(record)


@pytest.mark.parametrize(
    "record",
    [
        None,
        {**FIT, "status": "poor"},
        {**FIT, "verified": False},
        {**FIT, "status": "transferred"},
        {**FIT, "status": "unfitted"},
        {key: value for key, value in FIT.items() if key != "quality"},
        {**FIT, "mode": 1},
        {**FIT, "mode": True},
        {**FIT, "par": [10850.0]},
        {**FIT, "mode": 2},
        {**FIT, "par": [10850.0, float("nan")]},
        {**FIT, "par": "10850"},
    ],
    ids=[
        "none",
        "poor",
        "unverified",
        "transferred",
        "converter",
        "no quality",
        "mode 1",
        "mode true",
        "too few",
        "mode 2, two parameters",
        "nan",
        "not a list",
    ],
)
def test_any_other_record_is_not_a_source(record):
    assert not transfer.is_transfer_source(record)


# --- Which neighbours ---


def test_the_nearest_on_each_side_within_the_window():
    candidates = [
        source("a", -40),  # outside
        source("b", -20),
        source("c", -5),
        source("d", 10),
        source("e", 25),
        source("f", 31),  # outside
    ]
    before, after = transfer.nearest_sources(T0, candidates, 1800.0)
    assert (before.sample_file_id, after.sample_file_id) == ("c", "d")


def test_only_one_side_within_the_window():
    before, after = transfer.nearest_sources(
        T0, [source("a", -31), source("b", 12)], 1800.0
    )
    assert before is None
    assert after.sample_file_id == "b"
    before, after = transfer.nearest_sources(T0, [source("a", -30)], 1800.0)
    assert before.sample_file_id == "a"
    assert after is None


def test_none_within_the_window():
    assert transfer.nearest_sources(
        T0, [source("a", -31), source("b", 31)], 1800.0
    ) == (None, None)


def test_a_source_at_the_files_own_centre_counts_as_before():
    before, after = transfer.nearest_sources(T0, [source("a", 0)], 1800.0)
    assert before.sample_file_id == "a"
    assert after is None


def test_equally_near_sources_are_told_apart_by_id():
    candidates = [source("z", -5), source("a", -5), source("y", 5), source("b", 5)]
    for order in (candidates, candidates[::-1]):
        before, after = transfer.nearest_sources(T0, order, 1800.0)
        assert (before.sample_file_id, after.sample_file_id) == ("a", "b")


def test_a_files_centre_is_half_its_length_after_its_start():
    assert transfer.centre_time(T0, 600.0) == T0 + timedelta(minutes=5)
    assert transfer.centre_time(T0, None) == T0
    assert transfer.centre_time(T0, float("nan")) == T0
    assert transfer.centre_time(T0, -5.0) == T0


def test_a_length_of_a_day_or_more_is_read_as_unknown():
    """Stored lengths far beyond any acquisition exist; one no timedelta
    holds must not raise."""
    assert transfer.centre_time(T0, 86399.0) == T0 + timedelta(seconds=86399.0 / 2)
    assert transfer.centre_time(T0, 86400.0) == T0
    assert transfer.centre_time(T0, 1e15) == T0


# --- The parameters ---


def test_one_source_moves_by_the_two_cuts():
    """Each file's index starts after its own cut, so the same raw sample has
    index i in the source and i + k_source - k_file in the file: on it, the
    transfer gives every sample the m/z the source gives it."""
    fit = source("a", -5, par=(10850.0, -31300.0))
    record = transfer.transferred_record(T0, fit, None, {"": 12790, "a": 12802}, 1800.0)
    assert record["mode"] == 0
    assert record["par"] == [10850.0, -31300.0 + 12802 - 12790]
    raw = np.arange(20000.0, 300000.0, 5000.0)
    np.testing.assert_allclose(
        tof_to_mass(raw - 12790, record["mode"], record["par"]),
        tof_to_mass(raw - 12802, 0, fit.par),
        rtol=1e-12,
    )


def test_two_sources_are_interpolated_in_time():
    before = source("a", -6, par=(10850.0, -31300.0))
    after = source("b", 4, par=(10851.0, -31310.0))
    offsets = {"": 12800, "a": 12802, "b": 12805}
    record = transfer.transferred_record(T0, before, after, offsets, 1800.0)
    # 6 minutes after the one, 4 before the other: 0.6 of the way, so the
    # nearer one weighs 0.6.
    p1 = 0.4 * 10850.0 + 0.6 * 10851.0
    p2 = 0.4 * (-31300.0 + 12802) + 0.6 * (-31310.0 + 12805) - 12800
    np.testing.assert_allclose(record["par"], [p1, p2], rtol=1e-12)
    assert record["transfer"]["sources"] == [
        {
            "sample_file_id": "a",
            "gap_s": -360.0,
            "weight": pytest.approx(0.4),
            "issues": [],
            "span": None,
        },
        {
            "sample_file_id": "b",
            "gap_s": 240.0,
            "weight": pytest.approx(0.6),
            "issues": [],
            "span": None,
        },
    ]
    assert record["transfer"]["gap_s"] == 240.0


def test_a_mode_0_and_a_mode_2_source_are_interpolated_in_mode_2():
    before = source("a", -5, par=(10850.0, -31300.0), mode=0)
    after = source("b", 5, par=(10860.0, -31290.0, 0.4998), mode=2)
    offsets = {"": 0, "a": 0, "b": 0}
    record = transfer.transferred_record(T0, before, after, offsets, 1800.0)
    assert record["mode"] == 2
    np.testing.assert_allclose(
        record["par"], [10855.0, -31295.0, (0.5 + 0.4998) / 2], rtol=1e-12
    )


def test_two_sources_on_the_instruments_fixed_curve_lend_it_as_it_is():
    """The instrument's exponent is what the file is calibrated with, to the
    last digit: not the weighted sum of its sources', which is off in the last
    place at these gaps. Each source says what it held."""
    p3, seconds_before, seconds_after = 0.50002, 803, 1318
    nearer = seconds_before / (seconds_before + seconds_after)
    assert (1.0 - nearer) * p3 + nearer * p3 != p3
    before, after = (
        source(name, gap / 60, par=(10850.0, -31300.0, p3), mode=2, fixed_p3=p3)
        for name, gap in (("a", -seconds_before), ("b", seconds_after))
    )

    record = transfer.transferred_record(
        T0, before, after, {"": 0, "a": 0, "b": 0}, 1800.0
    )

    assert record["mode"] == 2
    assert record["par"][2] == p3
    np.testing.assert_allclose(record["par"][:2], [10850.0, -31300.0], rtol=1e-12)
    assert [entry["fixed_p3"] for entry in record["transfer"]["sources"]] == [p3, p3]


@pytest.mark.parametrize(
    ("before", "after", "p3"),
    [
        pytest.param((2, 0.50003), (0, None), (0.50003 + 0.5) / 2, id="one without"),
        pytest.param(
            (2, 0.50003), (2, 0.50001), (0.50003 + 0.50001) / 2, id="two values"
        ),
    ],
)
def test_sources_on_two_curves_are_interpolated_between_them(before, after, p3):
    """Between a value set and the instrument's files refitted: the one
    neighbour is on the new curve, the other not yet."""
    sources = [
        source(
            name,
            gap,
            par=(10850.0, -31300.0, *([value] if value else [])),
            mode=mode,
            fixed_p3=value,
        )
        for name, gap, (mode, value) in (("a", -5, before), ("b", 5, after))
    ]

    record = transfer.transferred_record(T0, *sources, {"": 0, "a": 0, "b": 0}, 1800.0)

    assert record["mode"] == 2
    assert record["par"][2] == pytest.approx(p3, rel=1e-12)
    for entry, (_, value) in zip(record["transfer"]["sources"], (before, after)):
        assert entry.get("fixed_p3") == value
        assert ("fixed_p3" in entry) is (value is not None)


def test_a_mode_0_source_read_in_mode_2_is_the_same_axis():
    """p3 = 0.5 makes mode 2 mode 0, which is what the promotion rests on."""
    index = np.arange(20000.0, 300000.0, 5000.0)
    np.testing.assert_allclose(
        tof_to_mass(index, 2, [10850.0, -31300.0, 0.5]),
        tof_to_mass(index, 0, [10850.0, -31300.0]),
        rtol=1e-12,
    )


def test_the_record_says_it_is_transferred_and_from_what():
    record = transfer.transferred_record(
        T0, source("a", -10), None, {"": 5, "a": 7}, 900.0
    )
    assert record["status"] == "transferred"
    assert record["verified"] is True
    assert record["transfer"] == {
        "sources": [
            {
                "sample_file_id": "a",
                "gap_s": -600.0,
                "weight": 1.0,
                "issues": [],
                "span": None,
            }
        ],
        "gap_s": 600.0,
        "window_s": 900.0,
        "raw_index_offset": 5,
    }
    assert transfer.is_transferred_record(record)
    assert not transfer.is_transfer_source(record)


def test_a_transfer_from_sources_that_cleared_the_bar_is_as_before():
    """Key for key what MAS-187 wrote, but each source now also says what it
    was flagged for, nothing, and its span: no issue, status or verdict."""
    before = source("a", -6, span=(46.0, 188.0))
    after = source("b", 4, par=(10851.0, -31310.0), span=(46.0, 188.0))
    record = transfer.transferred_record(
        T0, before, after, {"": 0, "a": 0, "b": 0}, 1800.0
    )
    assert sorted(record) == ["mode", "par", "status", "transfer", "verified"]
    assert sorted(record["transfer"]) == [
        "gap_s",
        "raw_index_offset",
        "sources",
        "window_s",
    ]
    assert [
        (entry["issues"], entry["span"]) for entry in record["transfer"]["sources"]
    ] == [([], [46.0, 188.0]), ([], [46.0, 188.0])]
    assert (record["status"], record["verified"]) == ("transferred", True)


def test_a_transfer_between_two_extrapolated_sources_carries_the_issue():
    record = transfer.transferred_record(
        T0,
        extrapolating("a", -6),
        extrapolating("b", 4, span=(79.0, 241.0)),
        {"": 0, "a": 0, "b": 0},
        1800.0,
    )
    assert (record["status"], record["verified"]) == ("transferred", True)
    assert [
        (entry["sample_file_id"], entry["issues"], entry["span"])
        for entry in record["transfer"]["sources"]
    ] == [
        ("a", ["extrapolated"], [61.99, 187.99]),
        ("b", ["extrapolated"], [79.0, 241.0]),
    ]
    assert record["quality_issues"] == [
        {
            "code": "extrapolated",
            "message": (
                "Both its sources, the fitted files 6 min before it and 4 min "
                "after it, extrapolate: they were calibrated on 62\u2013188 Th "
                "and 79\u2013241 Th, and this file's m/z axis outside those "
                "spans is not checked."
            ),
            "sources": ["a", "b"],
        }
    ]


def test_two_extrapolated_sources_on_one_span_name_it_once():
    record = transfer.transferred_record(
        T0,
        extrapolating("a", -6),
        extrapolating("b", 4),
        {"": 0, "a": 0, "b": 0},
        1800.0,
    )
    (carried,) = record["quality_issues"]
    assert carried["message"].endswith(
        "extrapolate: they were calibrated on 62\u2013188 Th, and this file's "
        "m/z axis outside that span is not checked."
    )


@pytest.mark.parametrize("extrapolated", ["before", "after"])
def test_one_extrapolated_source_of_two_is_named(extrapolated):
    before = extrapolating("a", -6) if extrapolated == "before" else source("a", -6)
    after = extrapolating("b", 4) if extrapolated == "after" else source("b", 4)
    record = transfer.transferred_record(
        T0, before, after, {"": 0, "a": 0, "b": 0}, 1800.0
    )
    named, when = (
        ("a", "6 min before it")
        if extrapolated == "before"
        else (
            "b",
            "4 min after it",
        )
    )
    assert record["quality_issues"] == [
        {
            "code": "extrapolated",
            "message": (
                f"One of its sources, the fitted file {when}, extrapolates: it "
                "was calibrated on 62\u2013188 Th, and this file's m/z axis "
                "outside that span is not checked."
            ),
            "sources": [named],
        }
    ]
    assert [entry["issues"] for entry in record["transfer"]["sources"]] == (
        [["extrapolated"], []] if extrapolated == "before" else [[], ["extrapolated"]]
    )


def test_a_transfer_from_one_extrapolated_source_carries_the_issue():
    record = transfer.transferred_record(
        T0, None, extrapolating("b", 0.2), {"": 0, "b": 0}, 1800.0
    )
    assert record["quality_issues"][0]["message"] == (
        "Its source, the fitted file less than a minute after it, extrapolates: "
        "it was calibrated on 62\u2013188 Th, and this file's m/z axis outside "
        "that span is not checked."
    )


def test_an_extrapolated_source_without_a_span_says_so():
    record = transfer.transferred_record(
        T0, extrapolating("a", -12, span=None), None, {"": 0, "a": 0}, 1800.0
    )
    assert (
        "calibrated on a span its record does not keep"
        in (record["quality_issues"][0]["message"])
    )


def test_a_source_reads_its_issues_and_span_off_its_record():
    centre = T0 - timedelta(minutes=3)
    lent = transfer.source_from_record("a", "file-a", centre, EXTRAPOLATED_FIT)
    assert lent == transfer.Source(
        sample_file_id="a",
        filename="file-a",
        centre=centre,
        mode=0,
        par=[10850.0, -31300.0],
        issues=("extrapolated",),
        span=(61.99, 187.99),
    )
    assert lent.extrapolated
    clean = transfer.source_from_record("b", "file-b", centre, FIT)
    assert (clean.issues, clean.span, clean.extrapolated) == ((), None, False)


def test_a_source_reads_the_exponent_its_fit_held_off_its_record():
    def lent(**model):
        record = {
            **FIT,
            "mode": 2,
            "par": [10850.0, -31300.0, 0.50003],
            "quality": {"n_points": 5, "model": {"mode": 2, **model}},
        }
        return transfer.source_from_record("a", "file-a", T0, record).fixed_p3

    assert lent(fixed_p3=0.50003) == 0.50003
    # A p3 the file's own calibrants gave is no fixed one
    assert lent() is None
    assert transfer.source_from_record("a", "file-a", T0, FIT).fixed_p3 is None


def test_a_transfer_needs_a_source():
    with pytest.raises(ValueError):
        transfer.transferred_record(T0, None, None, {"": 0}, 1800.0)


def test_the_note_says_where_the_calibration_came_from():
    two = transfer.transferred_record(
        T0, source("a", -6), source("b", 4), {"": 0, "a": 0, "b": 0}, 1800.0
    )
    one = transfer.transferred_record(
        T0, source("a", -12), None, {"": 0, "a": 0}, 1800.0
    )
    assert transfer.transfer_note(two) == (
        "m/z calibration transferred from two neighbouring fitted files, "
        "interpolated in time, the nearest 4 min away."
    )
    assert transfer.transfer_note(one) == (
        "m/z calibration transferred from a neighbouring fitted file 12 min away."
    )
    assert transfer.transfer_note(FIT) is None


def test_the_note_says_that_a_source_extrapolates():
    record = transfer.transferred_record(
        T0, source("a", -6), extrapolating("b", 4), {"": 0, "a": 0, "b": 0}, 1800.0
    )
    assert transfer.transfer_note(record) == (
        "m/z calibration transferred from two neighbouring fitted files, "
        "interpolated in time, the nearest 4 min away. One of its sources, the "
        "fitted file 4 min after it, extrapolates: it was calibrated on "
        "62\u2013188 Th, and this file's m/z axis outside that span is not "
        "checked."
    )


def test_an_older_transferred_record_reads_as_before():
    """Written by MAS-187: its sources keep no issues and no span."""
    older = {
        "mode": 0,
        "par": [10850.0, -31300.0],
        "status": "transferred",
        "verified": True,
        "transfer": {
            "sources": [{"sample_file_id": "a", "gap_s": -720.0, "weight": 1.0}],
            "gap_s": 720.0,
            "window_s": 1800.0,
            "raw_index_offset": 0,
        },
    }
    assert transfer.transfer_note(older) == (
        "m/z calibration transferred from a neighbouring fitted file 12 min away."
    )


# --- The cut, read from the file ---


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    """A filestore of its own, so no test reads or writes a real one."""
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


FILENAME = "TransferTof_2026.10.20_12h00m00s_ambient"


def write_tof(root, raw_axis: np.ndarray, *, h5: bool = True) -> str:
    """A TOF file whose raw axis is ``raw_axis`` and whose stored sum signal
    is it from 10 Th up, as the converter cuts it."""
    path = os.path.join(
        root,
        m_name.get_instrument_name(FILENAME),
        m_name.timestamp_from_filename(FILENAME).strftime("%Y.%m.%d"),
        FILENAME,
    )
    os.makedirs(path, exist_ok=True)
    if h5:
        with h5py.File(os.path.join(path, "data.h5"), "w") as h5_file:
            h5_file.create_dataset("FullSpectra/MassAxis", data=raw_axis)
    kept = raw_axis[raw_axis >= 10.0]
    xr.Dataset({"sum_signal": ("mz", np.ones(kept.size))}, coords={"mz": kept}).to_zarr(
        os.path.join(path, "sum_signal.zarr"), mode="w", consolidated=True
    )
    with open(os.path.join(path, ".props"), "w") as props:
        props.write('{"instrument_type": "tof"}')
    return FILENAME


def test_the_cut_is_the_raw_samples_below_10_th(filestore):
    raw = np.asarray(tof_to_mass(np.arange(60000.0), 0, [2830.0, -4200.0]))
    filename = write_tof(filestore, raw)
    expected = int((raw < 10.0).sum())
    assert expected > 0
    assert transfer.raw_index_offset(filename) == expected


def test_no_cut_without_the_tofwerk_file(filestore):
    raw = np.asarray(tof_to_mass(np.arange(60000.0), 0, [2830.0, -4200.0]))
    filename = write_tof(filestore, raw, h5=False)
    assert transfer.raw_index_offset(filename) is None


def test_no_cut_where_the_stored_axis_is_the_longer(filestore):
    raw = np.asarray(tof_to_mass(np.arange(60000.0), 0, [2830.0, -4200.0]))
    filename = write_tof(filestore, raw)
    with patch.object(transfer.m_compute, "get_sum_signal") as stored:
        stored.return_value = np.ones(raw.size + 1)
        assert transfer.raw_index_offset(filename) is None


# --- The plan ---


class _File:
    sample_file_id = "sf-1"
    filename = "file-sf-1"
    datetime_utc = T0 - timedelta(minutes=2)
    length = 240.0
    instrument = "TransferTof"
    polarity = "-"


@pytest.mark.asyncio
async def test_the_plan_reads_each_files_cut():
    candidates = [source("a", -8), source("b", 6, par=(10852.0, -31302.0))]
    offsets = {"file-sf-1": 100, "file-a": 110, "file-b": 120}
    with (
        patch.object(
            transfer, "candidate_sources", AsyncMock(return_value=candidates)
        ) as found,
        patch.object(transfer, "raw_index_offset", side_effect=offsets.get),
    ):
        plan = await transfer.plan_transfer(_File())
    assert found.call_args.args[1] == 1800.0
    assert plan.reason is None
    expected = transfer.transferred_record(
        T0, candidates[0], candidates[1], {"": 100, "a": 110, "b": 120}, 1800.0
    )
    assert plan.record == expected


@pytest.mark.asyncio
async def test_the_plan_with_no_neighbour_says_so():
    with patch.object(transfer, "candidate_sources", AsyncMock(return_value=[])):
        plan = await transfer.plan_transfer(_File())
    assert plan.record is None
    assert plan.reason == (
        "no fitted file of its instrument and polarity is within 30 minutes "
        "of it to transfer a calibration from"
    )


@pytest.mark.asyncio
async def test_the_plan_refuses_a_file_of_both_polarities():
    class Both(_File):
        polarity = "+-"

    with patch.object(transfer, "candidate_sources", AsyncMock()) as found:
        plan = await transfer.plan_transfer(Both())
    found.assert_not_called()
    assert plan.record is None
    assert "both polarities" in plan.reason


@pytest.mark.asyncio
@pytest.mark.parametrize("unread", ["file-sf-1", "file-a"])
async def test_the_plan_refuses_where_a_cut_cannot_be_read(unread):
    offsets = {"file-sf-1": 100, "file-a": 110}
    with (
        patch.object(
            transfer, "candidate_sources", AsyncMock(return_value=[source("a", -8)])
        ),
        patch.object(
            transfer,
            "raw_index_offset",
            side_effect=lambda name: None if name == unread else offsets[name],
        ),
    ):
        plan = await transfer.plan_transfer(_File())
    assert plan.record is None
    assert "raw TOF axis" in plan.reason
    assert ("the file" in plan.reason) == (unread == "file-sf-1")


@pytest.mark.asyncio
@pytest.mark.parametrize("unread", ["file-sf-1", "file-a"])
@pytest.mark.parametrize(
    "error",
    [OSError("Unable to open file (truncated file)"), KeyError("FullSpectra")],
)
async def test_the_plan_refuses_where_reading_a_cut_raises(unread, error):
    """A truncated or incomplete .h5 of the file or of a neighbour is a
    reason, not an error the pipeline would fail the file on."""
    offsets = {"file-sf-1": 100, "file-a": 110}

    def read(name):
        if name == unread:
            raise error
        return offsets[name]

    with (
        patch.object(
            transfer, "candidate_sources", AsyncMock(return_value=[source("a", -8)])
        ),
        patch.object(transfer, "raw_index_offset", side_effect=read),
    ):
        plan = await transfer.plan_transfer(_File())
    assert plan.record is None
    assert "raw TOF axis" in plan.reason
    assert ("the file" in plan.reason) == (unread == "file-sf-1")
