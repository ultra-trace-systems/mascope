"""The chemistry context a run graded its formulas in, read off its record.

A reader of a run's rows at request time (the inspector's alternatives, a
derived row's evidence, a member's current reading, a derived row's verdict)
grades a formula as the run did (MAS-1313): in the ratio windows of the
context the run recorded, where its record says it graded in them, sparing
the neutrals the record names as a reference list's. ``C10H4O2`` is the
example the brief measured: 0.42 in an ambient-air run, 1.0 outside one.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from mascope_backend.api.new.peak_assignments.config import (
    IN_APP_ENGINE,
    PeakAssignmentConfig,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    RecordedGrading,
    listed_on,
    recorded_grading,
    row_grading,
)
from mascope_backend.api.new.peak_assignments.profiles import resolve_profile
from mascope_tools.composition import profiles as presets
from mascope_tools.composition.formula_shape import GradedRun, graded_run
from mascope_tools.composition.heuristic_filter import formula_plausibility


#: Out of ambient air's DBE/C window: graded down inside an ambient-air run.
OUT_OF_WINDOW = "C10H4O2"
IN_THE_RUN = 0.4244


def snapshot(context: str = "ambient-air") -> dict:
    """A nitrate run's resolved profile under ``context``, as stored."""
    resolved = resolve_profile(
        PeakAssignmentConfig(context=context),
        ["[M+NO3]-", "[M-H]-"],
        instrument_type="tof",
        polarity="-",
    )
    assert resolved.context.name == context
    return json.loads(json.dumps(resolved.snapshot()))


def run_config(context: str = "ambient-air", *, table: int | None = 1) -> dict:
    """A run's stored config: its resolved profile, and the formula-shape
    table's version in its tiering record where ``table`` is set."""
    tiering = {"version": 23}
    if table is not None:
        tiering["formula_shape_version"] = table
    return {"resolved_profile": snapshot(context), "tiering": tiering}


def plausibility_in(grading: RecordedGrading, formula: str = OUT_OF_WINDOW) -> float:
    with grading.graded():
        return round(float(formula_plausibility(formula)), 4)


class TestRecordedGrading:
    def test_a_run_that_graded_in_its_windows_is_read_in_them(self):
        assert plausibility_in(recorded_grading(run_config())) == IN_THE_RUN

    def test_a_run_whose_context_sets_no_window_reads_on_the_universal_bands(self):
        assert plausibility_in(recorded_grading(run_config("none"))) == 1.0

    @pytest.mark.parametrize(
        "config",
        [
            None,
            {},
            # Before the formula-shape table a run graded nothing in its
            # windows, whatever context it recorded.
            {"resolved_profile": snapshot(), "tiering": {"version": 16}},
            {"resolved_profile": snapshot()},
            # The table's version without a resolution: nothing to grade in.
            {"tiering": {"formula_shape_version": 1}},
        ],
        ids=["no run", "empty", "before the table", "no tiering", "no profile"],
    )
    def test_a_run_that_recorded_no_grading_reads_on_the_universal_bands(self, config):
        grading = recorded_grading(config)
        assert grading.snapshot is None
        assert plausibility_in(grading) == 1.0
        with grading.graded():
            assert graded_run() == GradedRun()

    def test_the_neutrals_the_record_names_as_listed_are_spared(self):
        grading = recorded_grading(run_config(), listed=["C10H4O2"])
        assert plausibility_in(grading) == 1.0
        # Only those: another out-of-window neutral is still graded.
        assert plausibility_in(grading, "C12H4O2") < 1.0

    def test_the_block_ends_with_the_reader(self):
        with recorded_grading(run_config()).graded():
            pass
        assert graded_run() is None


class TestListedOn:
    def test_a_row_a_list_named_marks_its_own_formula(self):
        assert listed_on(
            "C10H4O2", {"reference_identities": [{"name": "x"}]}, []
        ) == frozenset({"C10H4O2"})

    def test_an_alternative_a_list_named_marks_its_formula(self):
        alternatives = [
            {"assigned_formula": "C5H10O2", "reference_identities": [{"name": "y"}]},
            {"assigned_formula": "C6H6"},
            "not an entry",
        ]
        assert listed_on("C7H8", {}, alternatives) == frozenset({"C5H10O2"})

    def test_spellings_of_one_neutral_are_one_identity(self):
        [identity] = listed_on("O2C10H4", {"reference_identities": ["x"]}, None)
        with recorded_grading(run_config(), listed=[identity]).graded():
            assert formula_plausibility("C10H4O2") == 1.0

    def test_nothing_marked_marks_nothing(self):
        assert listed_on("C10H4O2", {"reference_identities": []}, None) == frozenset()
        assert listed_on(None, None, None) == frozenset()


def _session(found):
    result = SimpleNamespace(first=lambda: found)
    return SimpleNamespace(execute=AsyncMock(return_value=result))


def _found(*, engine=IN_APP_ENGINE, names=None, alternatives=None, **config):
    stored = run_config(**config)
    return SimpleNamespace(
        engine=engine,
        tiering=stored["tiering"],
        profile=stored["resolved_profile"],
        assigned_formula="C10H4O2",
        names=names,
        alternatives=alternatives,
    )


class TestRowGrading:
    @pytest.mark.asyncio
    async def test_a_member_is_graded_as_the_run_it_was_folded_from(self):
        grading = await row_grading(_session(_found()), "pa-1")
        assert plausibility_in(grading) == IN_THE_RUN

    @pytest.mark.asyncio
    async def test_the_rows_listed_neutral_is_spared(self):
        grading = await row_grading(_session(_found(names=[{"name": "x"}])), "pa-1")
        assert grading.listed == frozenset({"C10H4O2"})
        assert plausibility_in(grading) == 1.0

    @pytest.mark.asyncio
    async def test_an_alternatives_listed_neutral_is_spared(self):
        alternatives = [
            {"assigned_formula": "C12H4O2", "reference_identities": [{"name": "y"}]}
        ]
        grading = await row_grading(_session(_found(alternatives=alternatives)), "pa-1")
        assert plausibility_in(grading, "C12H4O2") == 1.0
        assert plausibility_in(grading) == IN_THE_RUN

    @pytest.mark.asyncio
    async def test_a_run_from_before_the_table_reads_on_the_universal_bands(self):
        grading = await row_grading(_session(_found(table=None)), "pa-1")
        assert plausibility_in(grading) == 1.0

    @pytest.mark.asyncio
    async def test_an_imported_run_reads_on_the_universal_bands(self):
        grading = await row_grading(_session(_found(engine="peaky")), "pa-1")
        assert grading == RecordedGrading()

    @pytest.mark.asyncio
    async def test_a_row_that_is_gone_reads_on_the_universal_bands(self):
        assert await row_grading(_session(None), "pa-1") == RecordedGrading()

    @pytest.mark.asyncio
    async def test_no_row_asks_nothing(self):
        session = _session(_found())
        assert await row_grading(session, None) == RecordedGrading()
        session.execute.assert_not_awaited()


def test_the_example_context_is_the_one_the_brief_measured():
    assert presets.get_chemistry_context("ambient-air").ratio_windows()
    assert round(formula_plausibility(OUT_OF_WINDOW), 4) == 1.0
