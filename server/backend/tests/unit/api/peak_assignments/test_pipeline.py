"""The stage list every assignment path runs (``pipeline.py``, MAS-976).

Each path's own entry is tested beside its path (``test_orchestrator``,
``test_decoy``, ...): that it runs the stage list from its start to the end.
These are the list's own rules, whichever path runs it.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

from mascope_backend.api.new.peak_assignments import pipeline, stage_a_pass, stage_elect
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.kept_measurement import KeptMeasurement
from mascope_backend.api.new.peak_assignments.peak_facts import (
    FORMULA_STRUCTURES,
    PEAK_FACTS,
)
from mascope_backend.api.new.peak_assignments.pipeline import (
    PATHS,
    ROUND,
    STAGES,
    Stage,
)
from mascope_backend.api.new.peak_assignments.tiering import (
    LINE_ABSENT,
    PREDICTED_ENVELOPE,
    UNTESTABLE_RANGE,
    LineGate,
)
from mascope_tools.composition.fine_structure_memo import FineStructureMemo, open_memo
from mascope_tools.composition.formula_structures import ENUM_RULES


def test_the_stages_run_in_the_order_the_plan_names():
    assert [stage.value for stage in STAGES] == [
        "resolve",
        "claim",
        "propose",
        "score",
        "elect",
        "refit",
        "judge",
        "cap",
        "level",
        "ms2",
        "persist",
    ]
    assert ROUND == (Stage.REFIT, Stage.JUDGE, Stage.CAP)
    assert set(pipeline.STAGE_FUNCTIONS) == set(STAGES)


@pytest.mark.parametrize("path", PATHS, ids=lambda path: path.name)
def test_a_path_runs_every_stage_after_its_start(path):
    stages = path.stages()
    assert stages[0] is path.start
    assert stages == STAGES[STAGES.index(path.start) :]
    assert set(ROUND) <= set(stages)


def test_every_path_has_a_name_of_its_own():
    assert len({path.name for path in PATHS}) == len(PATHS)


def _context(path) -> pipeline.RunContext:
    return pipeline.RunContext(
        path=path,
        sample=SimpleNamespace(sample_item_id="si-1"),
        config=PeakAssignmentConfig(),
        run_id="r-1",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("rounds", [1, 3])
async def test_a_round_runs_again_until_the_cap_settles_the_judging(rounds):
    # The cap stage leaves the judging unsettled while its round found a line
    # a neighbour's envelope claims: the round runs again from the refit, and
    # the stages after it run once it settles.
    capped = []

    async def nothing(ctx):
        return None

    async def cap(ctx):
        capped.append(len(capped) + 1)
        if len(capped) == rounds:
            ctx.judged = object()

    stages = {stage: nothing for stage in STAGES}
    stages[Stage.CAP] = cap
    ctx = _context(pipeline.RUN)
    with (
        patch.dict(pipeline.STAGE_FUNCTIONS, stages),
        patch.object(pipeline, "sample_label_purity", AsyncMock(return_value=None)),
    ):
        await pipeline.run_stages(ctx)

    head = list(STAGES[: STAGES.index(Stage.REFIT)])
    tail = list(STAGES[STAGES.index(Stage.CAP) + 1 :])
    assert ctx.ran == head + list(ROUND) * rounds + tail


async def _fine_structure_memos(kept=None) -> list:
    """The fine structure memo open to each stage of one run."""
    opened = []

    async def record(ctx):
        # Reads through the memo open here, or opens one of its own.
        with open_memo() as memo:
            opened.append(memo)
        if len(opened) > STAGES.index(Stage.CAP):
            ctx.judged = object()

    ctx = _context(pipeline.RUN)
    ctx.kept = kept
    with (
        patch.dict(pipeline.STAGE_FUNCTIONS, {stage: record for stage in STAGES}),
        patch.object(pipeline, "sample_label_purity", AsyncMock(return_value=None)),
    ):
        await pipeline.run_stages(ctx)
    assert len(opened) == len(STAGES)
    return opened


@pytest.mark.asyncio
async def test_a_runs_stages_share_one_memo_of_fine_structures():
    # A run with no pass around it opens its own, and drops it at its end.
    first, *rest = await _fine_structure_memos()
    assert all(memo is first for memo in rest)
    assert (await _fine_structure_memos())[0] is not first
    # A judging of a batch's pass reads through the pass's.
    kept = KeptMeasurement()
    assert (await _fine_structure_memos(kept))[0] is kept.fine_structures
    # So does a run inside the pass that is handed no store.
    with open_memo(FineStructureMemo()) as outer:
        assert (await _fine_structure_memos())[0] is outer


@pytest.mark.asyncio
async def test_a_path_starts_at_its_own_stage():
    # A path that starts later runs nothing before its start.
    ran = []

    async def record(ctx):
        ran.append(ctx.ran[-1] if ctx.ran else None)

    async def cap(ctx):
        ctx.judged = object()

    stages = {stage: record for stage in STAGES}
    stages[Stage.CAP] = cap
    late = pipeline.AssignmentPath(
        "late",
        Stage.SCORE,
        pipeline.Proposal.KNOWN_AND_SEARCH,
        pipeline.Measurement.FITTED,
    )
    ctx = _context(late)
    with (
        patch.dict(pipeline.STAGE_FUNCTIONS, stages),
        patch.object(pipeline, "sample_label_purity", AsyncMock(return_value=None)),
    ):
        await pipeline.run_stages(ctx)

    assert ctx.ran == list(STAGES[STAGES.index(Stage.SCORE) :])


@pytest.mark.asyncio
async def test_a_searched_row_names_its_twin_s_reading_before_the_list_reading_it_took():
    # A row the search committed on a list hit's peak, and read again from its
    # chlorine twin, names both readings at the head of its alternatives: the
    # one the twin replaced leads, then the list reading it displaced.
    row = {
        "sample_peak_id": "p-1",
        "sample_peak_mz": 201.5,
        "role": "M0",
        "assigned_formula": "C8H9ClO2",
        "alternatives": [{"assigned_formula": "C9H12O3"}],
    }
    listed = {
        "assigned_formula": "C10H16O",
        "ion_formula": "C10H16ONO3",
        "source": "database",
        "provenance": {},
    }
    weighing = {"evidence": 0.6, "fit_score": 0.7, "rival_evidence": 0.8, "prior": 0.1}
    election = SimpleNamespace(
        released={"p-1"},
        displaced={"p-1": (listed, weighing)},
        summary={"measured": 1, "with_rivals": 0, "taken_by_rivals": 1},
    )
    ctx = _context(pipeline.RUN)
    ctx.sample = SimpleNamespace(sample_item_id="si-1", sample_item_name="s-1")
    ctx.resolved_profile = SimpleNamespace(minor_channels=())
    ctx.search = pipeline.SearchProposal(
        remainder=pd.DataFrame({"mz": [201.5]}),
        frame=pd.DataFrame(),
        columns=[],
        mechanism_id_by_notation={},
        scope={},
        ran=True,
        matches=pd.DataFrame(),
        election=election,
        twin_records={
            201.5: {
                "halogen": "Cl",
                "replaced": {"formula": "C7H8O4", "ion": "C7H8O4NO3"},
            }
        },
    )
    with (
        patch.object(
            stage_elect, "untargeted_matches_to_peak_assignments", return_value=[row]
        ),
        patch.object(stage_a_pass, "_record_same_ion_readings", return_value=0),
        patch.object(pipeline.batch_lines, "stamp_series", return_value=0),
        patch.object(
            pipeline.batch_lines, "batch_series_by_peak", AsyncMock(return_value={})
        ),
    ):
        await pipeline.elect(ctx)

    assert [entry["assigned_formula"] for entry in row["alternatives"]] == [
        "C7H8O4",
        "C10H16O",
        "C9H12O3",
    ]
    assert row["alternatives"][0]["halogen_twin_replaced"] is True
    assert row["provenance"]["halogen_twin"]["halogen"] == "Cl"
    assert row["provenance"]["list_reading"]["assigned_formula"] == "C10H16O"


class TestTheSpectrumReachesTheRangeTheSampleMeasured:
    """The spectrum's rules read a line up to the sample's recorded m/z range
    (``sample_inputs.measured_mz_range``), not to its last listed peak.

    C6H12O6Br- at m/z 258.98 has its 81Br line 2 Da up, at 97% of its own,
    and its 13C+81Br line at 6.4%. The peak list ends at the 13C line, before
    both.
    """

    M0 = 258.98227
    C13 = 259.98563

    def _asked(self, sample) -> dict:
        row = {
            "peak_assignment_id": "pa-br",
            "role": "M0",
            "tier": "assigned",
            "assigned_formula": "C6H12O6",
            "ion_formula": "C6H12O6Br-",
            "sample_peak_id": "p-m0",
            "sample_peak_mz": self.M0,
            "sample_peak_intensity": 1000.0,
            "mz_error_ppm": 0.0,
            "provenance": {},
        }
        ctx = pipeline.RunContext(
            path=pipeline.PERSONS_CHOICE,
            sample=sample,
            config=PeakAssignmentConfig(),
            run_id="r-1",
            peaks_df=pd.DataFrame(
                {
                    "sample_peak_id": ["p-m0", "p-13c"],
                    "mz": [self.M0, self.C13],
                    "intensity": [1000.0, 65.0],
                    "signal_to_noise": [100.0, 6.5],
                }
            ),
            line_gate=LineGate.at(
                mz_tolerance_ppm=5.0,
                abundance_floor=0.01,
                envelope_tolerance=None,
                instrument_type="orbi",
            ),
            fragments=SimpleNamespace(rows=[row]),
        )
        pipeline._cap_by_the_spectrum(ctx)
        return row

    @staticmethod
    def _line(row: dict, label: str) -> dict:
        lines = row["provenance"][PREDICTED_ENVELOPE]["lines"]
        return next(line for line in lines if line["line"] == label)

    def test_a_line_past_the_last_peak_the_sample_measured_is_absent(self):
        row = self._asked(SimpleNamespace(mz_min=50.0, mz_max=750.0))

        assert self._line(row, "81Br")["state"] == LINE_ABSENT
        assert row["tier"] == "candidate"

    def test_a_sample_that_records_no_range_is_read_to_its_last_peak(self):
        row = self._asked(SimpleNamespace(mz_min=None, mz_max=None))

        assert self._line(row, "81Br")["untestable"] == UNTESTABLE_RANGE
        assert row["tier"] == "assigned"


class TestAPersonsChoiceCountsItsStructures:
    """The spectrum's rules record on each monoisotopic row how many
    structures its neutral permits (``peak_facts.FORMULA_STRUCTURES``,
    MAS-1707), as the tiering pass does on a run's rows: a fact of the formula
    alone, so recorded whether or not the pass holds the sample's peaks."""

    def _asked(self, rows: list[dict], peaks_df: pd.DataFrame | None) -> None:
        ctx = pipeline.RunContext(
            path=pipeline.PERSONS_CHOICE,
            sample=SimpleNamespace(mz_min=None, mz_max=None),
            config=PeakAssignmentConfig(),
            run_id="r-1",
            peaks_df=peaks_df,
            line_gate=LineGate.at(
                mz_tolerance_ppm=5.0,
                abundance_floor=0.01,
                envelope_tolerance=None,
                instrument_type="orbi",
            ),
            fragments=SimpleNamespace(rows=rows),
        )
        pipeline._cap_by_the_spectrum(ctx)

    @staticmethod
    def _row(row_id: str, formula: str | None, role: str = "M0") -> dict:
        return {
            "peak_assignment_id": row_id,
            "role": role,
            "tier": "assigned",
            "assigned_formula": formula,
            "ion_formula": "HSO4-",
            "sample_peak_id": f"p-{row_id}",
            "sample_peak_mz": 96.95955,
            "sample_peak_intensity": 1000.0,
            "mz_error_ppm": 0.0,
            "provenance": {},
        }

    @staticmethod
    def _structures(row: dict) -> dict | None:
        facts = row["provenance"].get(PEAK_FACTS) or {}
        return facts.get(FORMULA_STRUCTURES)

    @pytest.mark.parametrize(
        "peaks_df",
        [
            None,
            pd.DataFrame(
                {
                    "sample_peak_id": ["p-pa-1"],
                    "mz": [96.95955],
                    "intensity": [1000.0],
                    "signal_to_noise": [100.0],
                }
            ),
        ],
        ids=["no peaks", "peaks"],
    )
    def test_each_monoisotopic_row_records_its_count(self, peaks_df):
        own = self._row("pa-1", "H2SO4")
        line = self._row("pa-2", "H2SO4", role="iso_child")
        self._asked([own, line], peaks_df)

        assert self._structures(own) == {
            "count": 1,
            "peroxide": False,
            "rules": ENUM_RULES,
            "detail": "1 structure (enumeration)",
        }
        assert self._structures(line) is None

    def test_a_row_with_no_neutral_records_none(self):
        empty = self._row("pa-1", None)
        self._asked([empty], None)

        assert self._structures(empty) is None
