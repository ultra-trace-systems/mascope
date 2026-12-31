"""Unit tests for the ledger export's flat row. No DB."""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments.batch_export import (
    COLUMNS,
    member_export_row,
)


def _anchor(**over):
    base = dict(
        sample_batch_id="sb-1",
        batch_peak_id="bp-1",
        mz=181.0707,
        intensity_variable="sum_peak_heights",
        consensus_formula="C6H12O6",
        consensus_ion_formula="C6H13O6+",
        ionization_mechanism_id="mH",
        consensus_tier="assigned",
        engine_tier=None,
        engine_claim=None,
        engine_level=None,
        engine_evidence=None,
        engine_lift=None,
        consensus_role=None,
        support_fraction=1.0,
        n_present=2,
        is_ambiguous=0,
        max_intensity=5000.0,
        isotopologue_of=None,
        candidates=[
            {
                "formula": "C6H12O6",
                "ion_formula": "C6H13O6+",
                "ionization_mechanism_id": "mH",
                "source": "database",
            }
        ],
        provenance={},
    )
    base.update(over)
    return SimpleNamespace(**base)


def _member(**over):
    base = dict(
        batch_peak_id="bp-1",
        sample_item_id="s1",
        sample_peak_id="p1",
        mz_delta_ppm=0.5,
        intensity=4000.0,
        candidate=0,
        tier=3,
        role=1,
        fit_score=0.95,
        p_correct=0.9,
        owner_batch_peak_id=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_a_row_carries_the_consensus_beside_the_members_own_reading():
    row = member_export_row(_member(), _anchor(), "Sample 1")
    assert list(row) == list(COLUMNS)
    assert row["consensus_formula"] == "C6H12O6"
    assert row["consensus_tier"] == "assigned"
    assert row["curated"] is False
    assert row["sample_item_name"] == "Sample 1"
    assert row["assigned_formula"] == "C6H12O6"
    assert row["source"] == "database"
    assert row["tier"] == "assigned"
    assert row["role"] == "M0"
    assert row["mz"] == pytest.approx(181.0707 * (1 + 0.5e-6))
    assert row["fit_score"] == pytest.approx(0.95)


def test_a_row_carries_the_anchors_engine_verdict_beside_the_consensus():
    anchor = _anchor(engine_tier="candidate", engine_claim="level 3")
    row = member_export_row(_member(), anchor, "Sample 1")
    assert (row["consensus_tier"], row["engine_tier"], row["engine_claim"]) == (
        "assigned",
        "candidate",
        "level 3",
    )
    # An anchor column: every member of the anchor carries it, whatever it reads.
    other = member_export_row(_member(role=2, candidate=None), anchor, "Sample 2")
    assert (other["engine_tier"], other["engine_claim"]) == ("candidate", "level 3")


@pytest.mark.parametrize(
    ("intensity_variable", "instrument_type"),
    [("sum_peak_heights", "orbi"), ("sum_peak_areas", "tof"), (None, None)],
)
def test_a_row_names_its_anchors_partition_and_intensity_unit(
    intensity_variable, instrument_type
):
    """An Orbitrap and a TOF batch peak can share a batch_mz; the row says
    which partition it is, so heights and areas are never summed together."""
    anchor = _anchor(intensity_variable=intensity_variable)
    row = member_export_row(_member(), anchor, "Sample 1")
    assert (row["instrument_type"], row["intensity_variable"]) == (
        instrument_type,
        intensity_variable,
    )


def test_an_anchor_no_import_judged_carries_no_engine_verdict():
    row = member_export_row(_member(), _anchor(), "Sample 1")
    assert (row["engine_tier"], row["engine_claim"]) == (None, None)


def test_an_unassigned_member_reads_as_unassigned():
    row = member_export_row(
        _member(candidate=None, tier=None, role=None, fit_score=None, p_correct=None),
        _anchor(),
        "Sample 1",
    )
    assert row["assigned_formula"] is None
    assert row["source"] is None
    assert row["tier"] == "unassigned"
    assert row["role"] == "unassigned"


def test_a_pinned_anchor_reads_as_curated():
    anchor = _anchor(provenance={"manual": {"formula": "C6H12O6", "candidate": 0}})
    assert member_export_row(_member(), anchor, None)["curated"] is True


def _run_row(formula="C6H12O6", level="4a"):
    """A run row as ``member_levels.RUN_COLUMNS`` reads it."""
    return SimpleNamespace(
        peak_assignment_id="pa-1",
        assigned_formula=formula,
        level=level,
        level_block={"level": level, "evidence": "run's why", "lift": "run's lift"},
    )


def _batch_stated(**over):
    """A member no run row stands behind, with the level the fold stated."""
    return _member(
        level=8,  # 4a
        level_by=1,  # the fold
        level_evidence="batch's why",
        level_lift="batch's lift",
        batch_written=None,
        **over,
    )


def _levels(row):
    return tuple(
        row[k] for k in ("level", "level_evidence", "level_lift", "level_source")
    )


def test_the_level_source_column_follows_the_level_lift():
    at = COLUMNS.index("level_lift")
    assert COLUMNS[at + 1] == "level_source"
    assert COLUMNS[at + 2] == "batch_level"


def test_the_batch_levels_contract_columns_follow_its_lift():
    # Why a 4c reads the ion only, and the kinds and families of a 4a's
    # facts, as the scale's contract names them (MAS-1634).
    at = COLUMNS.index("batch_level_lift")
    assert list(COLUMNS[at + 1 : at + 4]) == [
        "batch_ion_only_why",
        "batch_fact_kind",
        "batch_fact_family",
    ]


def test_a_member_with_no_run_row_carries_the_level_the_batch_stated():
    row = member_export_row(_batch_stated(), _anchor(), "Sample 1")
    level, evidence, lift, source = _levels(row)
    assert (level, lift, source) == ("4a", "batch's lift", "batch")
    # The evidence names what stated it: never read as a run's.
    assert evidence.startswith("batch's why; stated by the batch as it folded")


def test_a_member_folded_from_a_run_row_carries_the_runs_level():
    # The run's row wins over anything on the member.
    row = member_export_row(_batch_stated(), _anchor(), "Sample 1", _run_row())
    assert _levels(row) == ("4a", "run's why", "run's lift", "run")


def test_a_run_row_about_another_formula_gives_no_level():
    row = member_export_row(
        _batch_stated(), _anchor(), "Sample 1", _run_row(formula="C6H12O5")
    )
    assert _levels(row) == (None, None, None, None)


def test_a_run_row_stating_no_level_gives_no_level_source():
    row = member_export_row(_member(), _anchor(), "Sample 1", _run_row(level=None))
    assert _levels(row) == (None, None, None, None)


def test_a_member_with_no_run_row_and_no_level_carries_none():
    row = member_export_row(_member(), _anchor(), "Sample 1")
    assert _levels(row) == (None, None, None, None)


def test_a_batch_stated_level_about_no_formula_is_not_carried():
    anchor = _anchor(candidates=[{"formula": None}])
    row = member_export_row(_batch_stated(), anchor, "Sample 1")
    assert _levels(row) == (None, None, None, None)


def _curved(curve):
    """A run row with the curve its value was read off (``CURVE_COLUMNS``)."""
    row = _run_row()
    row.row_calibrated = None
    row.row_calibration = None
    row.run_calibration = curve
    return row


def test_a_member_read_at_a_provisional_curve_exports_no_probability():
    """MAS-1132: the column stays, empty."""
    assert "p_correct" in COLUMNS
    row = member_export_row(
        _member(), _anchor(), "Sample 1", _curved({"provisional": True})
    )
    assert row["p_correct"] is None


def test_a_member_with_no_run_row_exports_no_probability():
    assert member_export_row(_member(), _anchor(), "Sample 1")["p_correct"] is None


def test_a_member_read_at_a_curve_no_longer_provisional_exports_its_probability():
    row = member_export_row(
        _member(), _anchor(), "Sample 1", _curved({"provisional": False})
    )
    assert row["p_correct"] == 0.9


# --- why a row has no formula (MAS-1656) ------------------------------------------

_REFUSED = [
    {"formula": "C5H10O2", "mz_error_ppm": 1.2, "refused_by": "senior"},
    {"formula": "C6H4O", "mz_error_ppm": -2.314, "refused_by": "required_lines"},
]


def _unread_run_row(block):
    """The run row of a member whose run read no formula, with its record."""
    return SimpleNamespace(
        peak_assignment_id="pa-1",
        assigned_formula=None,
        level=None,
        level_block=None,
        unexplained_block=block,
    )


def _unread_member(**over):
    return _member(candidate=None, tier=None, role=None, fit_score=None, **over)


def _why(row):
    return tuple(
        row[k]
        for k in (
            "unexplained",
            "unexplained_rule",
            "unexplained_refused",
            "refused_candidates",
        )
    )


def test_a_member_row_carries_why_its_run_read_no_formula():
    block = {
        "reason": "every_candidate_refused",
        "refused": 7,
        "refused_candidates": _REFUSED,
    }
    row = member_export_row(
        _unread_member(unexplained=5),
        _anchor(consensus_formula=None, consensus_tier="unassigned"),
        "Sample 1",
        _unread_run_row(block),
    )
    assert _why(row) == (
        "every_candidate_refused",
        None,
        7,
        "C5H10O2 +1.20 ppm senior | C6H4O -2.31 ppm required_lines",
    )
    # Never in the formula columns.
    assert row["assigned_formula"] is None
    assert row["consensus_formula"] is None


def test_a_member_row_names_the_step_that_took_its_reading():
    row = member_export_row(
        _unread_member(unexplained=6),
        _anchor(),
        "Sample 1",
        _unread_run_row({"reason": "reading_taken_away", "rule": "election"}),
    )
    assert _why(row) == ("reading_taken_away", "election", None, None)


def test_a_member_whose_run_row_is_gone_carries_the_reason_it_keeps():
    row = member_export_row(_unread_member(unexplained=3), _anchor(), "Sample 1")
    assert _why(row) == ("past_peak_limit", None, None, None)


def test_a_member_reading_a_formula_carries_no_reason():
    row = member_export_row(
        _member(unexplained=4),
        _anchor(),
        "Sample 1",
        _unread_run_row({"reason": "no_formula_in_window"}),
    )
    assert _why(row) == (None, None, None, None)


def test_a_row_carries_why_its_anchor_reads_nothing():
    anchor = _anchor(
        consensus_formula=None,
        consensus_tier="unassigned",
        provenance={
            "unexplained": {
                "reason": "every_candidate_refused",
                "from": "batch_search",
                "samples": {"no_formula_in_window": 2},
                "refused": 2,
                "refused_candidates": _REFUSED[:1],
            }
        },
    )
    row = member_export_row(_unread_member(unexplained=4), anchor, "Sample 1")
    assert (
        row["batch_unexplained"],
        row["batch_unexplained_from"],
        row["batch_refused_candidates"],
    ) == ("every_candidate_refused", "batch_search", "C5H10O2 +1.20 ppm senior")
    # The member's own reason stands beside it, not under it.
    assert row["unexplained"] == "no_formula_in_window"


def test_an_anchor_that_reads_a_formula_states_no_reason_it_still_keeps():
    """A record left on an anchor that has since read a formula is not its
    reason (``batch_unexplained.standing_record``)."""
    anchor = _anchor(provenance={"unexplained": {"reason": "search_off"}})
    row = member_export_row(_member(), anchor, "Sample 1")
    assert row["batch_unexplained"] is None
