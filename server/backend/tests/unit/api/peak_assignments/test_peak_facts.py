"""A committed row's facts record (``peak_facts``), and the one fallback.

What was measured on a row is recorded under a key of its own with no rule
or cap (MAS-1650); a row recorded before reads the same facts off its tier
reasons and its cross-channel record, in :func:`peak_facts.fact_of` alone.
"""

from __future__ import annotations

from mascope_backend.api.new.peak_assignments.peak_facts import (
    ABSENT_LINE,
    FORMULA_STRUCTURES,
    PEAK_FACTS,
    RIVALS,
    SEPARATED_THROUGH,
    UNREAD_LINE,
    UNRESOLVED_PEAK,
    fact_of,
    formula_structures,
    open_facts,
    record_fact,
    record_formula_structures,
    start_facts,
)
from mascope_tools.composition.formula_structures import ENUM_RULES


ABSENT = {
    "rule": ABSENT_LINE,
    "detail": "its 81Br line is not in the spectrum",
    "caps": True,
    "line": "81Br",
    "absent": 1,
}


def test_a_row_with_its_record_reads_the_facts_there():
    row = {"provenance": {PEAK_FACTS: {ABSENT_LINE: {"detail": "x"}}}}
    assert fact_of(row, ABSENT_LINE) == ({"detail": "x"}, PEAK_FACTS)
    # A fact the record does not hold is not there, whatever else the row has.
    row["provenance"]["tier_reasons"] = [{**ABSENT, "rule": UNREAD_LINE}]
    assert fact_of(row, UNREAD_LINE) == (None, PEAK_FACTS)


def test_an_older_row_reads_its_facts_off_its_tier_reasons():
    row = {"provenance": {"tier_reasons": [{"rule": "lone_peak"}, ABSENT]}}
    fact, read_from = fact_of(row, ABSENT_LINE)
    assert read_from == "tier_reasons"
    # The reason less its rule and its cap: the fact it was the place of.
    assert fact == {
        "detail": "its 81Br line is not in the spectrum",
        "line": "81Br",
        "absent": 1,
    }
    assert fact_of(row, UNRESOLVED_PEAK) == (None, "tier_reasons")


def test_an_older_row_reads_its_separated_partners_off_its_cross_channel_record():
    row = {"provenance": {"cross_channel": {SEPARATED_THROUGH: ["[M+NH4]+"]}}}
    assert fact_of(row, SEPARATED_THROUGH) == (["[M+NH4]+"], "cross_channel")
    assert fact_of({"provenance": {}}, SEPARATED_THROUGH) == (None, "cross_channel")


def test_an_older_row_has_no_rivals_fact():
    # Its rivals' tests are in its level record, which no fact is read from.
    assert fact_of({"provenance": {"tier_reasons": [ABSENT]}}, RIVALS) == (
        None,
        PEAK_FACTS,
    )
    assert fact_of({}, ABSENT_LINE) == (None, "tier_reasons")


def test_a_fact_is_recorded_and_dropped():
    row: dict = {}
    record_fact(row, ABSENT_LINE, {"detail": "x"})
    assert row["provenance"][PEAK_FACTS] == {ABSENT_LINE: {"detail": "x"}}
    record_fact(row, ABSENT_LINE, None)
    assert row["provenance"][PEAK_FACTS] == {}
    assert open_facts(row) is row["provenance"][PEAK_FACTS]


def test_a_fresh_record_drops_what_an_earlier_round_found():
    row = {"provenance": {PEAK_FACTS: {UNRESOLVED_PEAK: {"detail": "x"}}}}
    assert start_facts(row) == {}
    assert row["provenance"][PEAK_FACTS] == {}


def test_a_formulas_structures_are_its_count_and_the_sentence_that_says_it():
    assert formula_structures("H2SO4") == {
        "count": 1,
        "peroxide": False,
        "rules": ENUM_RULES,
        "detail": "1 structure (enumeration)",
    }
    assert formula_structures("H2O2") == {
        "count": 1,
        "peroxide": True,
        "rules": ENUM_RULES,
        "detail": "1 structure (enumeration, a peroxide: none without O-O)",
    }
    assert formula_structures("CH4O3S")["count"] == 41
    # Not enumerated: the count is None, and the sentence says why.
    assert formula_structures("C3H8O4") == {
        "count": None,
        "peroxide": False,
        "rules": ENUM_RULES,
        "detail": "not enumerated: 7 non-terminal atoms, more than 6",
    }
    assert formula_structures(None)["count"] is None


def test_a_row_records_its_neutrals_structures_beside_its_other_facts():
    row = {
        "assigned_formula": "HNO2",
        "provenance": {PEAK_FACTS: {ABSENT_LINE: {"detail": "x"}}},
    }
    record_formula_structures(row)
    assert row["provenance"][PEAK_FACTS] == {
        ABSENT_LINE: {"detail": "x"},
        FORMULA_STRUCTURES: formula_structures("HNO2"),
    }
    assert row["provenance"][PEAK_FACTS][FORMULA_STRUCTURES]["count"] == 2
