"""Which of a row's alternatives are marked as a radical beside a molecule."""

import copy

import pytest

from mascope_backend.api.new.peak_assignments.radical_marks import (
    RADICAL_BESIDE_MOLECULE,
    with_radicals_marked,
)


RADICAL = {"assigned_formula": "C6H13O5", "fit_score": 0.9, "same_ion": True}
MOLECULE = {"assigned_formula": "C7H16O5", "fit_score": 0.7}


def test_only_the_radical_is_marked_and_the_list_given_is_left_as_it_is():
    stored = [RADICAL, MOLECULE]
    before = copy.deepcopy(stored)

    marked = with_radicals_marked(stored, "C6H12O6")

    assert marked == [{**RADICAL, RADICAL_BESIDE_MOLECULE: True}, MOLECULE]
    assert stored == before


@pytest.mark.parametrize("winner", ["C6H11O6", None, ""])
def test_a_radical_winner_or_none_marks_nothing(winner):
    assert with_radicals_marked([RADICAL, MOLECULE], winner) == [RADICAL, MOLECULE]


def test_an_entry_of_any_other_shape_is_passed_through():
    # An import's entries are whatever its client sent.
    entries = ["C6H13O5", None, 7, {"assigned_formula": 42}, {"ion_formula": "C3H7+"}]

    assert with_radicals_marked(entries, "C6H12O6") == entries
    assert with_radicals_marked(None, "C6H12O6") is None
