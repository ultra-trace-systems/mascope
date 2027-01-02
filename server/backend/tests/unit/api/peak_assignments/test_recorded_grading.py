"""The chemistry context a run graded its formulas in, read off its record.

A reader of a run's rows at request time (the inspector's alternatives, a
derived row's evidence, a member's current reading, a derived row's verdict)
grades a formula as the run did (MAS-1313): in the ratio windows of the
context the run recorded, where its record says it graded in them, sparing
the neutrals the record names as a reference list's. ``C10H4O2`` is the
example the brief measured: 0.42 in an ambient-air run, 1.0 outside one.

Where the run stored the plausibility it weighed for the formula, the reader
takes that number, and where it stored none it grades in the windows and says
it cannot tell whether a list the run read named the neutral (decision
MAS-1792).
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
    stored_readings,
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


def _found(
    *,
    engine=IN_APP_ENGINE,
    names=None,
    alternatives=None,
    plausibility=None,
    by_hand=False,
    source="untargeted",
    **config,
):
    stored = run_config(**config)
    return SimpleNamespace(
        engine=engine,
        tiering=stored["tiering"],
        profile=stored["resolved_profile"],
        assigned_formula="C10H4O2",
        source=source,
        names=names,
        plausibility=plausibility,
        by_hand=by_hand,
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
    async def test_the_reading_the_run_stored_on_the_row_is_read(self):
        grading = await row_grading(_session(_found(plausibility=0.9)), "pa-1")
        assert grading.plausibility(OUT_OF_WINDOW) == 0.9
        assert grading.evidence(0.5, OUT_OF_WINDOW) == 0.45
        assert not grading.listed_unknown(OUT_OF_WINDOW)

    @pytest.mark.asyncio
    async def test_a_reading_on_the_rows_shortlist_is_read(self):
        alternatives = [{"assigned_formula": "C12H4O2", "plausibility": 0.8}]
        grading = await row_grading(_session(_found(alternatives=alternatives)), "pa-1")
        assert grading.plausibility("C12H4O2") == 0.8
        # The row's own formula stored nothing: graded again, and said so.
        assert round(grading.plausibility(OUT_OF_WINDOW), 4) == IN_THE_RUN
        assert grading.listed_unknown(OUT_OF_WINDOW)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "found",
        [{"by_hand": True}, {"source": "manual"}],
        ids=["manual block", "manual source"],
    )
    async def test_a_hand_edits_reading_is_graded_again(self, found):
        grading = await row_grading(_session(_found(plausibility=1.0, **found)), "pa-1")
        assert round(grading.plausibility(OUT_OF_WINDOW), 4) == IN_THE_RUN
        assert grading.listed_unknown(OUT_OF_WINDOW)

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


class TestStoredReadings:
    def test_the_rows_own_reading_is_keyed_by_its_neutral(self):
        assert stored_readings("O2C10H4", {"plausibility": 0.9}) == {"C10H4O2": 0.9}

    def test_each_shortlist_reading_is_kept(self):
        alternatives = [
            {"assigned_formula": "C12H4O2", "plausibility": 0.8, "source": "database"},
            {"assigned_formula": "C6H6"},
            "not an entry",
        ]
        assert stored_readings("C7H8", {}, alternatives) == {"C12H4O2": 0.8}

    def test_the_rows_reading_wins_over_an_entrys_for_the_same_formula(self):
        alternatives = [{"assigned_formula": "C10H4O2", "plausibility": 0.5}]
        readings = stored_readings("C10H4O2", {"plausibility": 0.9}, alternatives)
        assert readings == {"C10H4O2": 0.9}

    def test_what_a_person_wrote_is_left_out(self):
        assert stored_readings("C10H4O2", {"plausibility": 1.0, "manual": {}}) == {}
        assert stored_readings("C10H4O2", {"plausibility": 1.0}, source="manual") == {}
        displaced = [
            {"assigned_formula": "C12H4O2", "plausibility": 1.0, "source": "manual"}
        ]
        assert stored_readings("C7H8", {}, displaced) == {}

    @pytest.mark.parametrize("value", [None, "x", float("nan"), -0.1, 1.5])
    def test_a_reading_that_is_no_plausibility_is_left_out(self, value):
        assert stored_readings("C10H4O2", {"plausibility": value}) == {}


class TestReadThroughTheRecord:
    def test_a_stored_reading_is_read_as_stored(self):
        grading = recorded_grading(run_config(), stored={"C10H4O2": 0.9})
        assert grading.plausibility("O2C10H4") == 0.9
        assert grading.evidence(0.5, "C10H4O2") == 0.45
        assert not grading.listed_unknown("C10H4O2")

    def test_no_stored_reading_grades_in_the_windows_and_says_so(self):
        grading = recorded_grading(run_config(), stored={"C12H4O2": 0.9})
        assert grading.plausibility(OUT_OF_WINDOW) == pytest.approx(
            IN_THE_RUN, abs=1e-4
        )
        assert grading.evidence(1.0, OUT_OF_WINDOW) == IN_THE_RUN
        assert grading.listed_unknown(OUT_OF_WINDOW)

    def test_a_neutral_the_record_marks_as_listed_is_known(self):
        grading = recorded_grading(run_config(), listed=["C10H4O2"])
        assert grading.plausibility(OUT_OF_WINDOW) == 1.0
        assert not grading.listed_unknown(OUT_OF_WINDOW)

    def test_a_run_from_before_the_table_is_graded_again(self):
        # Its stored reading was on the universal bands; grading again gives
        # the same, and there are no windows a list could have spared.
        grading = recorded_grading(run_config(table=None), stored={"C10H4O2": 0.2})
        assert grading.plausibility(OUT_OF_WINDOW) == 1.0
        assert not grading.listed_unknown(OUT_OF_WINDOW)

    def test_a_context_with_no_window_has_nothing_to_not_know(self):
        grading = recorded_grading(run_config("none"))
        assert grading.plausibility(OUT_OF_WINDOW) == 1.0
        assert not grading.listed_unknown(OUT_OF_WINDOW)

    def test_evidence_fails_open_as_evidence_for_does(self):
        grading = recorded_grading(run_config())
        assert grading.evidence(None, OUT_OF_WINDOW) is None
        assert grading.evidence(0.7, None) == 0.7
        assert not grading.listed_unknown(None)
