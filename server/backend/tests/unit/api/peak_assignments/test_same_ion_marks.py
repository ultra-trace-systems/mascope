"""Which of a row's alternatives the detail read marks as its own ion."""

import copy

import pytest

from mascope_backend.api.new.peak_assignments.same_ion_marks import (
    SAME_ION,
    with_same_ion_marked,
)


OWN = {"assigned_formula": "C10H18O3", "ion_formula": "C10H18BrO3-"}
RIVAL = {"assigned_formula": "C11H22O2", "ion_formula": "C11H21O2-", SAME_ION: True}


def test_the_rows_ion_is_marked_another_ion_is_not_and_the_list_is_left_as_it_is():
    stored = [RIVAL, OWN]
    before = copy.deepcopy(stored)

    marked = with_same_ion_marked(stored, "C10H18BrO3-")

    assert marked == [
        {key: value for key, value in RIVAL.items() if key != SAME_ION},
        {**OWN, SAME_ION: True},
    ]
    assert stored == before


def test_the_ion_is_compared_as_a_composition_and_a_charge():
    # A curated row spells its counts out; a search row does not.
    spelled = {"assigned_formula": "C10H18O3", "ion_formula": "C10H18Br1O3-"}
    cation = {"assigned_formula": "C10H18O3", "ion_formula": "C10H18BrO3+"}

    marked = with_same_ion_marked([spelled, cation], "C10H18BrO3-")

    assert [entry.get(SAME_ION) for entry in marked] == [True, None]


def test_an_entry_already_right_is_served_as_stored():
    flagged = {**OWN, SAME_ION: True}
    plain = {"assigned_formula": "C11H22O2", "ion_formula": "C11H21O2-"}

    marked = with_same_ion_marked([flagged, plain], "C10H18BrO3-")

    assert marked[0] is flagged
    assert marked[1] is plain


@pytest.mark.parametrize("ion_formula", [None, ""])
def test_a_row_naming_no_ion_passes_its_entries_through(ion_formula):
    stored = [RIVAL, OWN]

    assert with_same_ion_marked(stored, ion_formula) is stored


def test_an_entry_naming_no_ion_or_of_any_other_shape_keeps_its_flag():
    # An import's entries are whatever its client sent.
    entries = [
        "C6H13O5",
        None,
        7,
        {"assigned_formula": "C6H10O5", SAME_ION: True},
        {"assigned_formula": "C6H10O5", "ion_formula": 42, SAME_ION: True},
    ]

    assert with_same_ion_marked(entries, "C10H18BrO3-") == entries
    assert with_same_ion_marked(None, "C10H18BrO3-") is None
    assert with_same_ion_marked([], "C10H18BrO3-") == []
