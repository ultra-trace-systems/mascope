"""Unit tests for the mark of two batch peaks with one consensus reading
(``batch_shared_readings``, MAS-1732).

Pure: readings are built by hand, no database. The recompute that writes the
marks, the ledger and the export are the integration suite's
(``test_batch_shared_readings_api.py``).
"""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments import (
    batch_known_species,
    batch_shared_readings,
)
from mascope_backend.api.new.peak_assignments.batch_shared_readings import (
    HELD_TWIN,
    KIND_RESOLVED,
    KIND_SAME_LINE,
    KIND_UNKNOWN_WIDTH,
    SHARED_READING_KEY,
    Reading,
    half_fwhm_ppm,
    principal_of,
    shared_reading_columns,
    shared_reading_marks,
    shared_reading_of,
    with_shared_reading,
)


PARTITION = ("batch", "pos", "sum_peak_heights")


def _reading(bp_id, centre, *, n=3, width=3.0, samples=("x", "y", "z"), **extra):
    return Reading(
        batch_peak_id=bp_id,
        partition=extra.pop("partition", PARTITION),
        formula=extra.pop("formula", "C6H12O6"),
        mechanism=extra.pop("mechanism", "mech-h"),
        ion_formula=extra.pop("ion_formula", "C6H13O6+"),
        n_members=n,
        centre=centre,
        half_fwhm_ppm=width,
        samples=frozenset(samples),
        **extra,
    )


def _ppm(mz, ppm):
    return mz * (1 + ppm / 1e6)


def test_the_second_of_a_pair_under_half_the_fwhm_is_the_same_line():
    marks = shared_reading_marks(
        [
            _reading("a", 200.0, n=3),
            _reading("b", _ppm(200.0, 2.0), n=2, samples=("x", "y")),
        ]
    )

    assert set(marks) == {"b"}
    mark = marks["b"]
    assert mark["principal"] == "a"
    assert mark["principal_mz"] == pytest.approx(200.0)
    assert mark["gap_ppm"] == pytest.approx(2.0, abs=1e-3)
    assert mark["gap_half_fwhm"] == pytest.approx(2.0 / 3.0, abs=1e-3)
    assert mark["kind"] == KIND_SAME_LINE
    assert mark["shared_samples"] == 2


def test_a_gap_of_exactly_half_the_fwhm_is_still_the_same_line():
    centre = _ppm(200.0, 3.0)
    width = abs(centre - 200.0) / 200.0 * 1e6
    marks = shared_reading_marks(
        [_reading("a", 200.0, width=width), _reading("b", centre, n=1, width=width)]
    )

    assert marks["b"]["kind"] == KIND_SAME_LINE


def test_a_pair_wider_than_half_the_fwhm_is_resolved():
    marks = shared_reading_marks(
        [_reading("a", 200.0), _reading("b", _ppm(200.0, 7.0), n=1, samples=())]
    )

    assert marks["b"]["kind"] == KIND_RESOLVED
    assert marks["b"]["gap_half_fwhm"] == pytest.approx(7.0 / 3.0, abs=1e-3)
    assert marks["b"]["shared_samples"] == 0


def test_a_pair_with_no_width_known_is_of_unknown_width():
    marks = shared_reading_marks(
        [
            _reading("a", 200.0, width=None),
            _reading("b", _ppm(200.0, 1.0), n=1, width=None),
        ]
    )

    assert marks["b"]["kind"] == KIND_UNKNOWN_WIDTH
    assert marks["b"]["gap_half_fwhm"] is None


def test_the_principals_width_answers_where_the_marked_one_has_none():
    marks = shared_reading_marks(
        [_reading("a", 200.0), _reading("b", _ppm(200.0, 7.0), n=1, width=None)]
    )

    assert marks["b"]["kind"] == KIND_RESOLVED


def test_the_principal_has_the_most_members_then_the_first_id():
    most = [_reading("b", 200.0, n=2), _reading("a", 200.0, n=1)]
    tied = [_reading("b", 200.0, n=2), _reading("a", 200.0, n=2)]

    assert principal_of(most).batch_peak_id == "b"
    assert principal_of(tied).batch_peak_id == "a"
    assert set(shared_reading_marks(most)) == {"a"}
    assert set(shared_reading_marks(tied)) == {"b"}


def test_three_batch_peaks_of_one_reading_each_point_to_the_principal():
    marks = shared_reading_marks(
        [
            _reading("a", 200.0, n=1),
            _reading("b", _ppm(200.0, 1.0), n=5),
            _reading("c", _ppm(200.0, 9.0), n=2),
        ]
    )

    assert {bp: mark["principal"] for bp, mark in marks.items()} == {
        "a": "b",
        "c": "b",
    }
    assert marks["c"]["gap_ppm"] == pytest.approx(8.0, abs=1e-2)


@pytest.mark.parametrize(
    "other",
    [
        {"formula": "C6H12O7"},
        {"mechanism": "mech-na"},
        {"ion_formula": "[13C]C5H13O6+"},
        {"partition": ("batch", "neg", "sum_peak_heights")},
        {"partition": ("batch", "pos", "sum_peak_areas")},
    ],
)
def test_another_formula_mechanism_or_partition_shares_nothing(other):
    assert (
        shared_reading_marks([_reading("a", 200.0), _reading("b", 200.0, **other)])
        == {}
    )


def test_shared_samples_counts_only_the_samples_both_hold():
    marks = shared_reading_marks(
        [
            _reading("a", 200.0, n=3, samples=("x", "y", "z")),
            _reading("b", 200.0, n=2, samples=("z", "w")),
            _reading("c", 200.0, n=1, samples=("v",)),
        ]
    )

    assert marks["b"]["shared_samples"] == 1
    assert marks["c"]["shared_samples"] == 0


def test_a_known_species_held_twin_gets_no_mark_but_can_be_the_principal():
    twin = shared_reading_marks(
        [_reading("a", 200.0), _reading("b", 200.0, n=1, markable=False)]
    )
    principal = shared_reading_marks(
        [_reading("a", 200.0, markable=False), _reading("b", 200.0, n=1)]
    )

    assert twin == {}
    assert principal["b"]["principal"] == "a"


def test_the_peak_a_held_twin_names_is_the_principal_whatever_its_members():
    """``settle_twins`` lets the first that claims win: a claimer with fewer
    members than the twin it holds is still the principal, and unmarked."""
    readings = [
        _reading("a", 200.0, n=4, markable=False, twin_of="b"),
        _reading("b", _ppm(200.0, 3.0), n=3),
        _reading("c", _ppm(200.0, 1.0), n=2),
    ]

    assert principal_of(readings).batch_peak_id == "b"
    marks = shared_reading_marks(readings)
    assert set(marks) == {"c"}
    assert marks["c"]["principal"] == "b"


def test_a_twin_of_outside_the_group_leaves_the_members_rule():
    readings = [
        _reading("a", 200.0, n=4, markable=False, twin_of="elsewhere"),
        _reading("b", 200.0, n=3),
    ]

    assert principal_of(readings).batch_peak_id == "a"


def test_half_the_fwhm_is_the_tolerance_less_the_drift_margin():
    assert half_fwhm_ppm(5.0) == pytest.approx(3.0)
    assert half_fwhm_ppm(2.0) is None
    assert half_fwhm_ppm(None) is None


def test_the_mark_is_read_written_and_flattened():
    mark = {"principal": "a", "gap_ppm": 2.0, "kind": KIND_SAME_LINE}
    provenance = with_shared_reading({"n_winner": 2}, mark)
    anchor = SimpleNamespace(provenance=provenance)

    assert provenance == {"n_winner": 2, SHARED_READING_KEY: mark}
    assert shared_reading_of(anchor) == mark
    assert shared_reading_columns(anchor) == {
        "shared_reading_principal": "a",
        "shared_reading_gap_ppm": 2.0,
        "shared_reading_kind": KIND_SAME_LINE,
    }
    assert with_shared_reading(provenance, None) == {"n_winner": 2}
    bare = SimpleNamespace(provenance={"n_winner": 2})
    assert shared_reading_of(bare) is None
    assert set(shared_reading_columns(bare).values()) == {None}


def _anchor(record):
    provenance = {} if record is None else {"known_species": record}
    return SimpleNamespace(
        batch_peak_id="a",
        mz=200.0,
        sample_batch_id="batch",
        ionization_mode_id="pos",
        intensity_variable="sum_peak_heights",
        consensus_formula="C6H12O6",
        ionization_mechanism_id="mech-h",
        consensus_ion_formula="C6H13O6+",
        n_present=1,
        mz_tol_ppm=5.0,
        provenance=provenance,
    )


def _record(verdict, held=None, twin_of=None):
    return {"verdict": verdict, "reads": {}, "held": held, "twin_of": twin_of}


@pytest.mark.parametrize(
    "record, markable",
    [
        (None, True),
        (_record("present"), True),
        (_record("absent"), True),
        (_record("unpooled"), True),
        (_record("present", held="moved"), True),
        (_record("present", held=HELD_TWIN), False),
    ],
)
def test_only_a_twin_the_known_species_stage_holds_is_left_unmarked(record, markable):
    """Any other record, of any verdict, leaves the batch peak to be marked:
    only a held twin carries its principal already (``twin_of``)."""
    reading = batch_shared_readings._reading(_anchor(record), [("x", 0.0)])

    assert reading.markable is markable


def test_a_held_twin_reads_the_peak_it_is_held_for():
    held = batch_shared_readings._reading(
        _anchor(_record("present", held=HELD_TWIN, twin_of="b")), [("x", 0.0)]
    )
    other = batch_shared_readings._reading(
        _anchor(_record("present", twin_of="b")), [("x", 0.0)]
    )

    assert (held.markable, held.twin_of) == (False, "b")
    assert (other.markable, other.twin_of) == (True, None)


def test_the_held_twin_is_the_one_the_known_species_stage_writes():
    assert HELD_TWIN == batch_known_species.HELD_TWIN
