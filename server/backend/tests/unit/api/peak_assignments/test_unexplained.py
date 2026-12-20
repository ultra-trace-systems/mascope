"""Why a peak has no formula: one reason from a closed list on every
unassigned row a pass writes (``unexplained``, MAS-1651)."""

from types import SimpleNamespace

import pandas as pd
import pytest

from mascope_backend.api.new.peak_assignments import unexplained
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    _consensus_of,
    _member_facts,
)
from mascope_backend.api.new.peak_assignments.batch_search_records import found_nothing
from mascope_backend.api.new.peak_assignments.batch_stage_records import line_owner_of
from mascope_backend.api.new.peak_assignments.batch_unexplained import standing_record
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.engine import (
    build_unassigned_assignments,
)
from mascope_backend.api.new.peak_assignments.pipeline import (
    RUN,
    RunContext,
    SearchProposal,
    explain_unassigned,
    keep_search_rows,
    ledger_rows,
    taken_readings,
)
from mascope_backend.api.new.peak_assignments.row_archive import demote
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_UNASSIGNED,
)
from mascope_backend.api.new.peak_assignments.run_config import _stored_run_config
from mascope_backend.api.new.peak_assignments.unexplained import (
    BATCH_ORDER,
    BELOW_HEIGHT_LIMIT,
    CLEARED_BY_HAND,
    EVERY_CANDIDATE_REFUSED,
    NO_FORMULA_IN_WINDOW,
    PAST_PEAK_LIMIT,
    READING_TAKEN_AWAY,
    REASON_CODES,
    REFUSED_CANDIDATES,
    SEARCH_OFF,
    TAKEN_BY_ELECTION,
    TAKEN_BY_ENVELOPE_CLAIM,
    TAKEN_BY_JUDGING,
    UNEXPLAINED,
    batch_record,
    explain_peaks,
    reason_code,
    reason_of,
    reason_of_code,
)
from mascope_backend.db import PeakAssignment
from mascope_tools.composition.search_outcomes import (
    REFUSED_CANDIDATES as FINDER_REFUSED,
)
from mascope_tools.composition.search_outcomes import SEARCH_OUTCOME


REFUSED = [
    {
        "formula": "C2H8",
        "ion": "C2H9+",
        "mechanism": "[M+H]+",
        "mz_error_ppm": 0.4,
        "score": None,
        "refused_by": "senior",
    }
]


def _peaks(*rows) -> pd.DataFrame:
    """Peaks as ``(id, intensity, signal-to-noise)``, a unit apart in m/z."""
    return pd.DataFrame(
        {
            "sample_peak_id": [row[0] for row in rows],
            "mz": [100.0 + index for index in range(len(rows))],
            "intensity": [row[1] for row in rows],
            "signal_to_noise": [row[2] for row in rows],
        }
    )


def _reasons(records: dict) -> dict:
    return {peak: entry["reason"] for peak, entry in records.items()}


class TestOneReasonPerPeak:
    def test_a_pass_that_ran_no_search_says_its_search_was_off(self):
        records = explain_peaks(
            _peaks(("p", 1e6, 50.0)), searched=False, height_limit=0
        )
        assert _reasons(records) == {"p": SEARCH_OFF}

    def test_a_peak_under_the_height_limit_was_not_searched_for_it(self):
        records = explain_peaks(
            _peaks(("faint", 10.0, 2.0), ("zero", 0.0, 0.0)),
            searched=True,
            height_limit=100.0,
        )
        assert _reasons(records) == {
            "faint": BELOW_HEIGHT_LIMIT,
            "zero": BELOW_HEIGHT_LIMIT,
        }

    def test_an_eligible_peak_the_search_did_not_take_is_past_the_peak_limit(self):
        records = explain_peaks(
            _peaks(("p", 500.0, 8.0)),
            searched=True,
            height_limit=100.0,
            eligible=frozenset({"p"}),
        )
        assert _reasons(records) == {"p": PAST_PEAK_LIMIT}

    def test_a_searched_peak_with_no_formula_in_the_window_says_so(self):
        records = explain_peaks(
            _peaks(("p", 500.0, 8.0)),
            searched=True,
            height_limit=100.0,
            eligible=frozenset({"p"}),
            outcomes={"p": {SEARCH_OUTCOME: NO_FORMULA_IN_WINDOW}},
        )
        assert records == {"p": {"reason": NO_FORMULA_IN_WINDOW}}

    def test_a_bright_peak_whose_candidates_were_refused_keeps_the_closest(self):
        outcome = {
            SEARCH_OUTCOME: EVERY_CANDIDATE_REFUSED,
            unexplained.REFUSED: 4,
            REFUSED_CANDIDATES: REFUSED,
        }
        records = explain_peaks(
            _peaks(
                ("bright", 500.0, 40.0), ("faint", 500.0, 2.0), ("blind", 500.0, None)
            ),
            searched=True,
            height_limit=100.0,
            outcomes={"bright": outcome, "faint": outcome, "blind": outcome},
            bright_snr=5.0,
        )
        assert records["bright"] == {
            "reason": EVERY_CANDIDATE_REFUSED,
            "refused": 4,
            "refused_candidates": REFUSED,
        }
        # A faint peak, or one its file reads no noise for, keeps the reason
        # and the count, never the candidates.
        assert records["faint"] == {"reason": EVERY_CANDIDATE_REFUSED, "refused": 4}
        assert records["blind"] == {"reason": EVERY_CANDIDATE_REFUSED, "refused": 4}

    def test_a_peak_at_the_signal_to_noise_limit_keeps_them(self):
        outcome = {
            SEARCH_OUTCOME: EVERY_CANDIDATE_REFUSED,
            REFUSED_CANDIDATES: REFUSED,
        }
        limit = unexplained.REFUSED_KEPT_FROM_SNR
        records = explain_peaks(
            _peaks(("at", 500.0, limit), ("under", 500.0, limit - 0.01)),
            searched=True,
            height_limit=100.0,
            outcomes={"at": outcome, "under": outcome},
        )
        assert records["at"][REFUSED_CANDIDATES] == REFUSED
        assert REFUSED_CANDIDATES not in records["under"]

    def test_a_reading_taken_away_names_the_step_over_what_the_search_said(self):
        records = explain_peaks(
            _peaks(("p", 500.0, 40.0)),
            searched=True,
            height_limit=100.0,
            outcomes={"p": {SEARCH_OUTCOME: NO_FORMULA_IN_WINDOW}},
            taken={"p": TAKEN_BY_ENVELOPE_CLAIM},
        )
        assert records == {
            "p": {"reason": READING_TAKEN_AWAY, "rule": TAKEN_BY_ENVELOPE_CLAIM}
        }

    def test_an_owned_peak_whose_reading_left_with_no_step_named_was_taken(self):
        records = explain_peaks(
            _peaks(("p", 500.0, 40.0)), searched=True, height_limit=100.0
        )
        assert records == {"p": {"reason": READING_TAKEN_AWAY}}

    def test_a_person_s_edit_that_demotes_a_line_clears_it_by_hand(self):
        child = PeakAssignment(
            peak_assignment_id="c",
            sample_peak_id="p",
            role=ROLE_ISO_CHILD,
            assigned_formula="C6H12O6",
            provenance={},
        )

        demote(child, 7, "C6H12O6", "m", "2026-12-16T00:00:00Z")

        assert child.role == ROLE_UNASSIGNED
        assert reason_of({"provenance": child.provenance}) == CLEARED_BY_HAND

    def test_the_list_is_closed(self):
        with pytest.raises(ValueError):
            unexplained.record("nothing fitted")


def _ctx(peaks: pd.DataFrame, **fields) -> RunContext:
    ctx = RunContext(
        path=RUN,
        sample=SimpleNamespace(sample_item_id="s"),
        config=PeakAssignmentConfig(peak_intensity_threshold=100.0),
        run_id="r",
    )
    ctx.peaks_df = peaks
    ctx.fragments = SimpleNamespace(peak_ids=set(), fragments=[])
    for name, value in fields.items():
        setattr(ctx, name, value)
    return ctx


def _row(row_id: str, peak: str, role: str = ROLE_M0, formula="C6H12O6") -> dict:
    return {
        "peak_assignment_id": row_id,
        "sample_peak_id": peak,
        "role": role,
        "assigned_formula": formula,
        "provenance": {},
    }


class TestTheStepThatTookAReading:
    def test_a_released_line_names_the_envelope_claim_and_a_lost_row_the_judging(
        self,
    ):
        judging = SimpleNamespace(
            rows=[_row("m", "pm"), _row("i", "pi", ROLE_ISO_CHILD), _row("x", "px")],
            claims={"m": SimpleNamespace(released=("i",))},
        )
        ctx = _ctx(_peaks(), judging=judging)

        taken = taken_readings(ctx, kept={"pm"})

        assert taken == {"pi": TAKEN_BY_ENVELOPE_CLAIM, "px": TAKEN_BY_JUDGING}

    def test_a_proposed_reading_no_elected_row_holds_was_taken_at_the_election(self):
        judging = SimpleNamespace(rows=[_row("m", "pm")], claims={})
        ctx = _ctx(_peaks(), judging=judging, proposed_peak_ids={"pm", "pa"})

        taken = taken_readings(ctx, kept={"pm"}, proposed={"ps"})

        assert taken == {"pa": TAKEN_BY_ELECTION, "ps": TAKEN_BY_ELECTION}


class TestTheLedger:
    """Every peak without a formula carries exactly one reason, and no row
    with a formula, a source role or an isotope role carries one."""

    def _ledger(self):
        peaks = _peaks(
            ("committed", 1e5, 90.0),
            ("line", 2e4, 30.0),
            ("reagent", 1e6, 300.0),
            ("refused", 5e4, 40.0),
            ("empty", 3e4, 20.0),
            ("unsearched", 4e2, 3.0),
            ("faint", 50.0, 1.0),
            ("released", 9e3, 12.0),
            ("lost", 6e4, 45.0),
        )
        frame = peaks.reset_index(drop=True)
        matches = pd.DataFrame(
            [
                {"mz": 100.0, "formula": "C6H12O6", "isotope_label": "M0"},
                {"mz": 101.0, "formula": "C6H12O6", "isotope_label": "13C"},
                {
                    "mz": 103.0,
                    "formula": "---",
                    "other_candidates": "C2H8, CH6",
                    SEARCH_OUTCOME: EVERY_CANDIDATE_REFUSED,
                    FINDER_REFUSED: REFUSED,
                },
                {"mz": 104.0, "formula": "---", SEARCH_OUTCOME: NO_FORMULA_IN_WINDOW},
                # A reading the search proposed that no row of the judging
                # holds: it lost the election.
                {"mz": 108.0, "formula": "C3H4O", "isotope_label": "M0"},
            ]
        )
        search = SearchProposal(
            remainder=peaks[
                peaks["sample_peak_id"].isin(["committed", "refused", "empty", "lost"])
            ],
            frame=frame,
            columns=["mz", "intensity"],
            mechanism_id_by_notation={"[M+H]+": "h"},
            scope={},
            excluded={"reagent"},
            ran=True,
            matches=matches,
        )
        committed = [
            _row("m", "committed"),
            _row("i", "line", ROLE_ISO_CHILD),
        ]
        judging = SimpleNamespace(
            rows=[*committed, _row("r", "released", ROLE_ISO_CHILD)],
            claims={"m": SimpleNamespace(released=("r",))},
        )
        ctx = _ctx(
            peaks,
            search=search,
            judging=judging,
            judged=SimpleNamespace(rows=committed),
            reagent_rows=[_row("g", "reagent", "reagent", "NO3")],
            reagent_peak_ids={"reagent"},
        )
        return ctx, ledger_rows(ctx)

    def test_every_unexplained_peak_carries_one_reason(self):
        ctx, (_every, _committed, unassigned) = self._ledger()

        assert {row["sample_peak_id"]: reason_of(row) for row in unassigned} == {
            "refused": EVERY_CANDIDATE_REFUSED,
            "empty": NO_FORMULA_IN_WINDOW,
            "unsearched": PAST_PEAK_LIMIT,
            "faint": BELOW_HEIGHT_LIMIT,
            "released": READING_TAKEN_AWAY,
            "lost": READING_TAKEN_AWAY,
        }
        by_peak = {row["sample_peak_id"]: row for row in unassigned}
        assert by_peak["refused"]["provenance"][UNEXPLAINED] == {
            "reason": EVERY_CANDIDATE_REFUSED,
            "refused": 2,
            "refused_candidates": REFUSED,
        }
        assert by_peak["released"]["provenance"][UNEXPLAINED] == {
            "reason": READING_TAKEN_AWAY,
            "rule": TAKEN_BY_ENVELOPE_CLAIM,
        }
        assert by_peak["lost"]["provenance"][UNEXPLAINED] == {
            "reason": READING_TAKEN_AWAY,
            "rule": TAKEN_BY_ELECTION,
        }
        assert ctx.unexplained["reasons"] == {
            PAST_PEAK_LIMIT: 1,
            BELOW_HEIGHT_LIMIT: 1,
            NO_FORMULA_IN_WINDOW: 1,
            EVERY_CANDIDATE_REFUSED: 1,
            READING_TAKEN_AWAY: 2,
        }
        assert ctx.unexplained["with_refused_candidates"] == 1
        assert ctx.unexplained["channels"] == ["[M+H]+"]

    def test_no_row_with_a_formula_or_a_role_carries_one(self):
        _ctx_, (every, _committed, _unassigned) = self._ledger()

        explained = [row for row in every if row["role"] != ROLE_UNASSIGNED]
        assert {row["sample_peak_id"] for row in explained} == {
            "committed",
            "line",
            "reagent",
        }
        assert all(reason_of(row) is None for row in explained)

    def test_the_run_records_what_its_ledger_said(self):
        ctx, _ = self._ledger()

        stored = _stored_run_config(PeakAssignmentConfig(), unexplained=ctx.unexplained)

        assert stored[UNEXPLAINED]["reasons"][EVERY_CANDIDATE_REFUSED] == 1
        assert UNEXPLAINED not in _stored_run_config(PeakAssignmentConfig())

    def test_a_search_with_no_channel_open_was_off(self):
        peaks = _peaks(("p", 1e6, 50.0))
        search = SearchProposal(
            remainder=peaks.iloc[0:0],
            frame=peaks,
            columns=["mz"],
            mechanism_id_by_notation={},
            scope={},
        )
        ctx = _ctx(peaks, search=search, judged=SimpleNamespace(rows=[]))

        records = explain_unassigned(ctx, peaks, set())

        assert _reasons(records) == {"p": SEARCH_OFF}

    def test_a_target_is_never_past_the_peak_limit(self):
        peaks = _peaks(("quiet", 1e6, 50.0))
        search = SearchProposal(
            remainder=peaks,
            frame=peaks,
            columns=["mz"],
            mechanism_id_by_notation={"[M+H]+": "h"},
            scope={},
            ran=True,
            matches=pd.DataFrame([{"mz": 999.0, "formula": "C2H2"}]),
        )
        ctx = _ctx(peaks, search=search, judged=SimpleNamespace(rows=[]))

        records = explain_unassigned(ctx, peaks, set())

        assert _reasons(records) != {"quiet": PAST_PEAK_LIMIT}

    def test_a_run_without_the_search_says_its_search_was_off(self):
        peaks = _peaks(("p", 1e6, 50.0))
        ctx = _ctx(peaks, judged=SimpleNamespace(rows=[]))

        records = explain_unassigned(ctx, peaks, set())

        assert _reasons(records) == {"p": SEARCH_OFF}


def test_an_unassigned_row_keeps_its_record_and_one_without_keeps_none():
    peaks = _peaks(("a", 1.0, 1.0), ("b", 1.0, 1.0))

    rows = build_unassigned_assignments(
        peaks, "s", "r", records={"a": {"reason": SEARCH_OFF}}
    )

    assert [row["provenance"] for row in rows] == [
        {UNEXPLAINED: {"reason": SEARCH_OFF}},
        None,
    ]


class TestTheBatchPeak:
    """A batch peak's record: from the batch search's own result where it
    searched the peak, else from its samples (``unexplained.batch_record``)."""

    @staticmethod
    def _members(*reasons):
        return [{UNEXPLAINED: reason} for reason in reasons]

    def test_from_its_samples_the_reason_that_says_what_was_tried(self):
        members = self._members(SEARCH_OFF, SEARCH_OFF, NO_FORMULA_IN_WINDOW, None)

        assert batch_record(members, None) == {
            "reason": NO_FORMULA_IN_WINDOW,
            "from": "samples",
            "samples": {SEARCH_OFF: 2, NO_FORMULA_IN_WINDOW: 1},
        }

    @pytest.mark.parametrize("held", BATCH_ORDER)
    def test_each_reason_is_taken_before_every_one_after_it(self, held):
        later = BATCH_ORDER[BATCH_ORDER.index(held) :]
        assert batch_record(self._members(*later), None)["reason"] == held

    def test_the_batch_search_s_own_result_comes_first(self):
        searched = {
            "key": "k",
            UNEXPLAINED: {
                "reason": EVERY_CANDIDATE_REFUSED,
                "refused": 2,
                "refused_candidates": REFUSED,
            },
        }

        record = batch_record(self._members(SEARCH_OFF), searched)

        assert record == {
            "reason": EVERY_CANDIDATE_REFUSED,
            "refused": 2,
            "refused_candidates": REFUSED,
            "from": "batch_search",
            "samples": {SEARCH_OFF: 1},
        }

    def test_nothing_recorded_says_nothing(self):
        assert batch_record(self._members(None, None), {"key": "k"}) is None

    def test_a_reason_s_code_names_it_back_and_never_moves(self):
        assert REASON_CODES == {
            SEARCH_OFF: 1,
            BELOW_HEIGHT_LIMIT: 2,
            PAST_PEAK_LIMIT: 3,
            NO_FORMULA_IN_WINDOW: 4,
            EVERY_CANDIDATE_REFUSED: 5,
            READING_TAKEN_AWAY: 6,
            CLEARED_BY_HAND: 7,
        }
        for reason, code in REASON_CODES.items():
            assert (
                reason_code({"provenance": {UNEXPLAINED: {"reason": reason}}}) == code
            )
            assert reason_of_code(code) == reason
        assert reason_code({"provenance": None}) is None
        assert reason_of_code(None) is None

    def test_the_fold_keeps_the_row_s_reason_on_its_member(self):
        facts = _member_facts(
            {"p_correct": 0.4, UNEXPLAINED: {"reason": READING_TAKEN_AWAY}}
        )
        assert facts == {"p_correct": 0.4, "unexplained": 6}
        assert _member_facts({})["unexplained"] is None

    def test_an_anchor_that_reads_nothing_states_one_and_one_with_a_formula_none(
        self,
    ):
        members = [
            {
                "sample_item_id": "s",
                "assigned_formula": None,
                "tier": "unassigned",
                "role": "unassigned",
                "fit_score": None,
                "intensity": 1.0,
                UNEXPLAINED: SEARCH_OFF,
            }
        ]
        anchor = SimpleNamespace(batch_peak_id="b", provenance={})

        consensus = _consensus_of(anchor, members, None, None, None)

        assert consensus.provenance[UNEXPLAINED]["reason"] == SEARCH_OFF
        # Two samples read a formula, a third searched nothing there.
        assigned = [
            {
                **members[0],
                "sample_item_id": sample,
                "assigned_formula": "C6H12O6",
                "tier": "assigned",
                "role": "M0",
                "fit_score": 0.9,
                UNEXPLAINED: None,
            }
            for sample in ("s1", "s2")
        ]
        consensus = _consensus_of(anchor, [*assigned, *members], None, None, None)
        assert consensus.consensus_formula == "C6H12O6"
        assert UNEXPLAINED not in consensus.provenance

    def test_an_anchor_its_source_claims_states_none(self):
        def member(sample, role, reason=None):
            return {
                "sample_item_id": sample,
                "assigned_formula": None,
                "ion_formula": "Br3-" if role == "reagent" else None,
                "tier": "unassigned",
                "role": role,
                "fit_score": None,
                "intensity": 1.0,
                UNEXPLAINED: reason,
            }

        members = [
            member("s1", "reagent"),
            member("s2", "reagent"),
            member("s3", "unassigned", SEARCH_OFF),
        ]
        anchor = SimpleNamespace(batch_peak_id="b", provenance={})

        consensus = _consensus_of(anchor, members, None, None, None)

        assert consensus.consensus_role == "reagent"
        assert UNEXPLAINED not in consensus.provenance

    def test_a_line_stamped_as_another_anchor_s_states_none_while_it_stands(self):
        members = [
            {
                "sample_item_id": sample,
                "assigned_formula": None,
                "tier": "unassigned",
                "role": "unassigned",
                "fit_score": None,
                "intensity": 1.0,
                UNEXPLAINED: NO_FORMULA_IN_WINDOW,
            }
            for sample in ("s1", "s2", "s3")
        ]
        stamp = {"batch_peak_id": "parent", "label": "34S", "stamps": {}}
        anchor = SimpleNamespace(
            batch_peak_id="line", provenance={"stamped_isotopologue_of": stamp}
        )

        consensus = _consensus_of(anchor, members, None, None, None)

        # The ledger folds it under its parent, as that ion's isotope line.
        assert consensus.isotopologue_of is None
        assert line_owner_of(consensus) == "parent"
        assert UNEXPLAINED not in consensus.provenance
        # A stamp its parent's move marked stale folds it under nothing.
        anchor.provenance = {"stamped_isotopologue_of": {**stamp, "stale": True}}
        consensus = _consensus_of(anchor, members, None, None, None)
        assert line_owner_of(consensus) is None
        assert consensus.provenance[UNEXPLAINED]["reason"] == NO_FORMULA_IN_WINDOW

    def test_the_batch_search_records_why_it_found_nothing(self):
        member = SimpleNamespace(
            batch_peak_id="a1",
            sample_item_id="s1",
            sample_peak_id="p1",
            peak_assignment_id=None,
            intensity=10.0,
        )
        why = {"reason": NO_FORMULA_IN_WINDOW}

        records = found_nothing(
            "k",
            {"s1": [member]},
            read=set(),
            vouched=lambda sample: True,
            persistent={},
            admitted_by_sample={},
            batch_peak_run_id=None,
            explained={"s1": {"p1": why}},
        )

        assert records["a1"][UNEXPLAINED] == why
        assert (
            UNEXPLAINED
            not in found_nothing(
                "k",
                {"s1": [member]},
                read=set(),
                vouched=lambda sample: True,
                persistent={},
                admitted_by_sample={},
                batch_peak_run_id=None,
            )["a1"]
        )


@pytest.mark.asyncio
async def test_the_batch_search_keeps_why_each_representative_has_no_formula():
    peaks = _peaks(("hit", 1e5, 90.0), ("miss", 5e4, 40.0))
    search = SearchProposal(
        remainder=peaks,
        frame=peaks.reset_index(drop=True),
        columns=["mz", "intensity"],
        mechanism_id_by_notation={"[M+H]+": "h"},
        scope={},
        ran=True,
        matches=pd.DataFrame(
            [
                {"mz": 100.0, "formula": "C6H12O6"},
                {"mz": 101.0, "formula": "---", SEARCH_OUTCOME: NO_FORMULA_IN_WINDOW},
            ]
        ),
    )
    ctx = _ctx(
        peaks,
        search=search,
        judging=SimpleNamespace(rows=[_row("m", "hit")], claims={}),
        judged=SimpleNamespace(rows=[_row("m", "hit")]),
    )

    rows, _, _ = await keep_search_rows(ctx)

    assert [row["sample_peak_id"] for row in rows] == ["hit"]
    assert ctx.unexplained_peaks == {"miss": {"reason": NO_FORMULA_IN_WINDOW}}


@pytest.mark.asyncio
async def test_the_known_set_s_peaks_are_kept_as_proposed(monkeypatch):
    from mascope_backend.api.new.peak_assignments import stage_propose

    async def known_set(ctx):
        ctx.stage_a = [_row("a", "p1"), _row("b", "p2", ROLE_ISO_CHILD)]

    monkeypatch.setattr(stage_propose, "_propose_known_set", known_set)
    ctx = _ctx(_peaks())
    ctx.config = PeakAssignmentConfig(run_untargeted=False)

    await stage_propose.propose(ctx)

    assert ctx.proposed_peak_ids == {"p1", "p2"}


@pytest.mark.asyncio
async def test_a_run_records_what_its_ledger_said_of_its_unexplained_rows(
    monkeypatch,
):
    from unittest.mock import AsyncMock, MagicMock

    from mascope_backend.api.new.peak_assignments import service

    said = {"reasons": {SEARCH_OFF: 2}}

    def rows(ctx):
        ctx.unexplained = said
        return [], [], []

    record = AsyncMock(return_value=None)
    monkeypatch.setattr(service.run_config, "_record_resolved_profile", record)
    monkeypatch.setattr(service, "measurement_model_record", MagicMock())
    monkeypatch.setattr(service, "scoring_snapshot", MagicMock())
    monkeypatch.setattr(service, "ledger_rows", rows)
    monkeypatch.setattr(service, "_finalize_run", AsyncMock())
    monkeypatch.setattr(service, "fold_sample_into_batch_peaks", AsyncMock())
    ctx = MagicMock()
    ctx.search = None
    ctx.decoy_plan = None
    ctx.fragments.summary = {"ladders": []}
    ctx.progress = AsyncMock()
    ctx.sample = SimpleNamespace(
        sample_item_id="s", sample_item_name="sample", sample_batch_id="b"
    )

    await service.keep_run(ctx)

    assert record.await_args.kwargs["unexplained"] is said


# --- what the views read of the record (MAS-1656) -------------------------------


def test_a_ledger_row_serves_its_record_in_columns_of_its_own():
    candidates = [{"formula": "C5H10O2", "mz_error_ppm": 1.2, "refused_by": "senior"}]
    columns = unexplained.ledger_columns(
        {
            UNEXPLAINED: {
                "reason": EVERY_CANDIDATE_REFUSED,
                "refused": 5,
                REFUSED_CANDIDATES: candidates,
            }
        }
    )
    assert columns == {
        "unexplained": EVERY_CANDIDATE_REFUSED,
        "unexplained_rule": None,
        "unexplained_refused": 5,
        "refused_candidates": candidates,
    }
    assert tuple(columns) == unexplained.LEDGER_COLUMNS


def test_a_ledger_row_serves_the_step_that_took_its_reading():
    columns = unexplained.ledger_columns(
        {UNEXPLAINED: {"reason": READING_TAKEN_AWAY, "rule": TAKEN_BY_ELECTION}}
    )
    assert (columns["unexplained"], columns["unexplained_rule"]) == (
        READING_TAKEN_AWAY,
        TAKEN_BY_ELECTION,
    )


@pytest.mark.parametrize(
    "provenance",
    [
        None,
        {},
        {"evidence": 0.9},
        {UNEXPLAINED: "search_off"},
        {UNEXPLAINED: {"reason": "a reason nobody wrote"}},
    ],
)
def test_a_row_with_no_record_serves_none_and_guesses_nothing(provenance):
    assert unexplained.ledger_columns(provenance) == dict.fromkeys(
        unexplained.LEDGER_COLUMNS
    )


def test_the_refused_candidates_read_as_one_flat_cell_closest_first():
    assert (
        unexplained.refused_text(
            [
                {"formula": "C5H10O2", "mz_error_ppm": 1.2, "refused_by": "senior"},
                {"formula": "C6H4O", "mz_error_ppm": None, "refused_by": "valence"},
                {"formula": None, "refused_by": "senior"},
                "not a record",
            ]
        )
        == "C5H10O2 +1.20 ppm senior | C6H4O valence"
    )
    assert unexplained.refused_text(None) is None
    assert unexplained.refused_text([]) is None


def _stored_anchor(**over):
    base = dict(
        consensus_formula=None,
        consensus_role=None,
        isotopologue_of=None,
        provenance={UNEXPLAINED: {"reason": NO_FORMULA_IN_WINDOW, "from": "samples"}},
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_a_stored_anchor_states_its_record_while_it_reads_nothing():
    assert standing_record(_stored_anchor()) == {
        "reason": NO_FORMULA_IN_WINDOW,
        "from": "samples",
    }


@pytest.mark.parametrize(
    "over",
    [
        {"consensus_formula": "C6H12O6"},
        {"consensus_role": "reagent"},
        {"isotopologue_of": "bp-0"},
        {"provenance": {}},
        {"provenance": None},
        {"provenance": {UNEXPLAINED: {"reason": "not on the list"}}},
    ],
)
def test_a_stored_anchor_that_reads_something_or_kept_none_states_none(over):
    assert standing_record(_stored_anchor(**over)) is None
