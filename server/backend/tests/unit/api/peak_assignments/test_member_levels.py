"""Unit tests for the one place that decides a batch member's level
(``member_levels``), what a judging writes of it (``batch_rejudge``) and how it
goes off and back with the member's reading (``batch_peaks``)."""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments.batch_curation import restore_member
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    mark_member,
    member_state,
    restore_marked,
    role_code,
)
from mascope_backend.api.new.peak_assignments.batch_rejudge import (
    still_given,
    write_level,
)
from mascope_backend.api.new.peak_assignments.batch_untargeted import Annotation
from mascope_backend.api.new.peak_assignments.fold_view import member_row
from mascope_backend.api.new.peak_assignments.identification_level import LEVELS
from mascope_backend.api.new.peak_assignments.member_levels import (
    BY_CODES,
    BY_FOLD,
    BY_PASS,
    LEVEL_CODES,
    LINE_EVIDENCE,
    level_fields_of,
    member_level,
)


FORMULA = "C6H12O6"
STORED = {
    "level": LEVEL_CODES["4a"],
    "level_by": BY_CODES[BY_PASS],
    "level_evidence": "one rival out by mass",
    "level_lift": "a library spectrum",
}


def _member(**fields):
    base = dict(
        batch_peak_id="bp-1",
        sample_item_id="s-1",
        sample_peak_id="p-1",
        peak_assignment_id=None,
        candidate=0,
        target_compound_id=None,
        tier=3,
        fit_score=0.9,
        role=role_code("M0"),
        owner_batch_peak_id=None,
        p_correct=None,
        batch_written=None,
        mz_delta_ppm=0.0,
        intensity=10.0,
        level=None,
        level_by=None,
        level_evidence=None,
        level_lift=None,
    )
    return SimpleNamespace(**{**base, **fields})


def _run_row(level="5a", formula=FORMULA):
    return SimpleNamespace(
        assigned_formula=formula,
        level=level,
        level_block={"level": level, "evidence": "run's why", "lift": "run's lift"},
    )


def _row(level="4b", role="M0", formula=FORMULA):
    return {
        "assigned_formula": formula,
        "ionization_mechanism_id": "m",
        "role": role,
        "tier": "assigned",
        "provenance": {
            "identification_level": {
                "level": level,
                "evidence": "why",
                "lift": "what",
                "rivals": [{"formula": "C7"}],
            }
        },
    }


GIVEN = {"bp-1": Annotation(FORMULA, "C6H13O6+", "m", "M0", None)}


def _anchor(**fields):
    base = dict(
        batch_peak_id="bp-1",
        mz=181.07,
        candidates=[{"formula": FORMULA, "ionization_mechanism_id": "m"}],
        consensus_formula=FORMULA,
        consensus_ion_formula="C6H13O6+",
        ionization_mechanism_id="m",
        engine_tier=None,
        engine_level=None,
        provenance={},
    )
    return SimpleNamespace(**{**base, **fields})


def test_every_level_of_the_scale_has_a_code_of_its_own():
    # The scale's codes and its two buckets, each its own code for good.
    assert set(LEVEL_CODES) == set(LEVELS) | {"reagent", "NA"}
    assert len(set(LEVEL_CODES.values())) == len(LEVEL_CODES)


def test_a_code_once_written_keeps_its_level():
    # Peaky's codes and buckets came after: none renumbered an old one.
    assert [LEVEL_CODES[level] for level in ("4a", "4b", "5a", "5b")] == [8, 9, 10, 11]
    assert [LEVEL_CODES[level] for level in ("2c", "4c", "reagent", "NA")] == [
        12,
        13,
        14,
        15,
    ]


class TestWhoseLevel:
    def test_the_samples_own_run_comes_first(self):
        """Even where the member row holds one, and where the run's reads
        another formula: the run reads the peak."""
        stated = member_level(_member(**STORED), FORMULA, _run_row(formula="C7"))
        assert (stated.source, stated.level, stated.formula) == ("run", "5a", "C7")
        assert (stated.evidence, stated.lift) == ("run's why", "run's lift")

    def test_a_run_that_states_none_is_not_filled_in_by_the_batch(self):
        stated = member_level(_member(**STORED), FORMULA, _run_row(level=None))
        assert (stated.source, stated.level, stated.evidence) == ("run", None, None)

    def test_with_no_run_it_is_the_member_rows_and_says_the_pass_stated_it(self):
        mark = {"stage": "search", "version": 3}
        stated = member_level(_member(**STORED, batch_written=mark), FORMULA)
        assert (stated.source, stated.level, stated.lift) == (
            "batch",
            "4a",
            "a library spectrum",
        )
        assert stated.evidence.startswith("one rival out by mass; ")
        assert "a pass of the batch, not by a run of the sample" in stated.evidence
        assert "the batch's search decision, version 3" in stated.evidence

    def test_one_the_fold_stated_says_the_fold_and_names_no_decision(self):
        fields = {**STORED, "level_by": BY_CODES[BY_FOLD]}
        evidence = member_level(_member(**fields), FORMULA).evidence
        assert "as it folded this sample's peaks" in evidence
        assert "pass of the batch" not in evidence

    def test_none_where_neither_states_one(self):
        stated = member_level(_member(), FORMULA)
        assert (stated.level, stated.evidence, stated.lift) == (None, None, None)


class TestWhatIsStored:
    def test_the_level_and_its_two_lines_alone(self):
        assert level_fields_of(_row(), BY_FOLD) == {
            "level": LEVEL_CODES["4b"],
            "level_by": BY_CODES[BY_FOLD],
            "level_evidence": "why",
            "level_lift": "what",
        }

    def test_an_isotope_line_keeps_the_level_and_leaves_the_lines_to_its_m0(self):
        fields = level_fields_of(_row(role="iso_child"), BY_PASS)
        assert (fields["level_evidence"], fields["level_lift"]) == (None, None)
        line = _member(role=role_code("iso_child"), **fields)
        assert member_level(line, FORMULA).evidence.startswith(LINE_EVIDENCE)

    @pytest.mark.parametrize("provenance", [None, {}, {"identification_level": {}}])
    def test_nothing_where_the_row_states_none(self, provenance):
        row = {"role": "M0", "provenance": provenance}
        assert set(level_fields_of(row, BY_FOLD).values()) == {None}


class TestTheJudgingWrites:
    def test_any_member_no_run_stands_behind_whoever_wrote_it(self):
        member = _member()
        assert write_level(member, _row(), GIVEN)
        assert member.level == LEVEL_CODES["4b"]
        assert member.level_by == BY_CODES[BY_PASS]
        # Judged the same again, nothing is written.
        assert not write_level(member, _row(), GIVEN)

    def test_never_one_a_runs_row_stands_behind(self):
        member = _member(peak_assignment_id="pa-1")
        assert not write_level(member, _row(), GIVEN)
        assert member.level is None

    def test_only_off_a_row_that_reads_what_the_member_carries(self):
        member = _member()
        assert not write_level(member, _row(formula="C7"), GIVEN)
        assert not write_level(member, None, GIVEN)
        assert member.level is None

    def test_only_of_a_reading_the_member_still_carries(self):
        """``still_given`` at the members read again: one re-pointed since, to
        an entry the judged registries hold or one added since, is left out."""
        member = _member(candidate=0)
        entries = [{**e, "ion_formula": "C6H13O6+"} for e in _anchor().candidates]
        registries = {"bp-1": [*entries, {**entries[0], "formula": "C7"}]}
        assert still_given(GIVEN, [member], registries) == GIVEN
        for since in (1, 2, None):
            member.candidate = since
            assert still_given(GIVEN, [member], registries) == {}

    def test_an_isotope_line_only_while_its_owner_carries_the_reading(self):
        line = _member(
            batch_peak_id="bp-2",
            role=role_code("iso_child"),
            owner_batch_peak_id="bp-1",
        )
        assert not write_level(line, _row(role="iso_child"), {})
        assert write_level(line, _row(role="iso_child"), GIVEN)

    def test_a_row_that_states_none_leaves_it(self):
        member = _member(**STORED)
        assert not write_level(member, {**_row(), "provenance": {}}, GIVEN)
        assert member.level == STORED["level"]


class TestItGoesWithTheReading:
    def test_a_stage_takes_it_off_and_its_withdrawal_puts_it_back(self):
        member = _member(**STORED)
        mark_member(member, "known_species")
        assert {key: getattr(member, key) for key in STORED} == dict.fromkeys(STORED)
        assert restore_marked(member, "known_species")
        assert {key: getattr(member, key) for key in STORED} == STORED

    def test_a_withdrawal_takes_off_one_stated_of_the_stages_reading(self):
        member = _member()
        mark_member(member, "known_species")
        write_level(member, _row(), GIVEN)
        assert restore_marked(member, "known_species")
        assert member.level is None and member.level_evidence is None

    def test_a_pin_takes_it_off_and_its_release_puts_it_back(self):
        member = _member(**STORED)
        state = member_state(member)
        mark_member(member, None)
        assert member.level is None
        restore_member(member, state)
        assert {key: getattr(member, key) for key in STORED} == STORED

    def test_a_member_with_none_archives_none(self):
        assert not set(STORED) & set(member_state(_member()))


_PEAK_LEVEL = {
    "formula": FORMULA,
    "ion_formula": "C6H13O6+",
    "ionization_mechanism_id": "m",
    "level": "5b",
    "evidence": "peak's why",
    "lift": "peak's lift",
}


class TestTheDerivedRow:
    def test_the_batchs_level_of_the_member_comes_before_its_batch_peaks(self):
        anchor = _anchor(provenance={"identification_level": _PEAK_LEVEL})
        row = member_row(_member(**STORED), anchor)
        shown = row["batch_level"]
        assert (shown["level"], shown["about"], shown["batch_level"]) == (
            "4a",
            "member",
            "5b",
        )
        assert shown["lift"] == "a library spectrum"
        # It is the batch's, so it is never the row's own.
        assert (row["level"], row["level_evidence"], row["level_lift"]) == (
            None,
            None,
            None,
        )

    def test_a_dissenting_member_shows_its_own(self):
        anchor = _anchor(consensus_formula="C7")
        shown = member_row(_member(**STORED), anchor)["batch_level"]
        assert (shown["level"], shown["batch_level"]) == ("4a", None)

    def test_a_run_behind_the_member_states_the_rows_own(self):
        row = member_row(_member(**STORED), _anchor(), _run_row())
        assert (row["level"], row["level_evidence"]) == ("5a", "run's why")
        assert row["batch_level"] is None

    def test_not_where_the_run_reads_another_formula_than_the_member(self):
        row = member_row(_member(), _anchor(), _run_row(formula="C7"))
        assert row["level"] is None and row["batch_level"] is None

    def test_an_isotope_line_carries_none_and_shows_its_m0s(self):
        line = _member(role=role_code("iso_child"), level=8, level_by=2)
        assert member_row(line, _anchor())["batch_level"] is None
