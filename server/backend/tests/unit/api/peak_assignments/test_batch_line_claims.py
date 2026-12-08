"""Unit tests for what a batch claim writes on a claimed member's isotope
lines (``batch_line_claims.claim_lines``): the run's lines go with the claim,
a line a person assigned by hand is kept and detached (MAS-1335)."""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments.batch_line_claims import (
    ROW_BEFORE_KEY,
    claim_lines,
    kept_by_claim,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import role_code, tier_code
from mascope_backend.api.new.peak_assignments.hand_claims import ACTION_CLAIM_LINE


RUN = "run-1"
ION = "C3H13N6O3+"


def _row(peak_assignment_id, *, owner="m0", manual=None, run=RUN):
    provenance = {"evidence": 0.8}
    if manual is not None:
        provenance["manual"] = manual
    return SimpleNamespace(
        peak_assignment_id=peak_assignment_id,
        peak_assignment_run_id=run,
        owner_peak_assignment_id=owner,
        role="iso_child",
        assigned_formula="C3H12N6O3",
        ion_formula="[13C]C2H13N6O3+",
        tier="assigned",
        level=None,
        source="manual" if manual else "untargeted",
        sample_peak_mz=182.10773,
        provenance=provenance,
    )


def _member(peak_assignment_id):
    return SimpleNamespace(
        peak_assignment_id=peak_assignment_id,
        sample_item_id="s0",
        candidate=0,
        target_compound_id=None,
        tier=tier_code("assigned"),
        fit_score=0.9,
        role=role_code("iso_child"),
        owner_batch_peak_id="bp-m0",
        p_correct=0.8,
        batch_written=None,
    )


def _claim(rows, own_row):
    members = [_member(key) for key in rows]
    anchors = [SimpleNamespace(candidates=[]) for _ in rows]
    done = claim_lines(
        list(zip(members, anchors)),
        own_row,
        rows,
        {RUN},
        stage="known_species",
        ion_formula=ION,
        row_values=lambda row: {"role": "reagent", "provenance": {"claimed": True}},
    )
    return done, dict(zip(rows, members))


OWN = SimpleNamespace(peak_assignment_id="m0")
HAND = {"action": "set_assignment", "user_id": 1, "at": "2026-11-27T00:00:00+00:00"}


def test_a_hand_line_is_kept_and_detached_and_the_runs_line_goes_with_the_claim():
    rows = {"hand": _row("hand", manual=HAND), "own": _row("own")}
    (rewritten, kept), members = _claim(rows, OWN)
    assert (rewritten, kept) == (1, 1)

    hand, member = rows["hand"], members["hand"]
    assert hand.owner_peak_assignment_id is None
    assert (hand.role, hand.assigned_formula, hand.tier) == (
        "iso_child",
        "C3H12N6O3",
        "assigned",
    )
    assert hand.provenance["manual"]["action"] == "set_assignment"
    assert hand.provenance["manual"]["detached_from"] == "m0"
    assert ROW_BEFORE_KEY not in hand.provenance
    # Its member reads what a fold of the detached row writes: its own line,
    # no owner, unmarked.
    assert member.owner_batch_peak_id is None
    assert member.role == role_code("iso_child")
    assert member.tier == tier_code("assigned")
    assert member.batch_written is None

    own, member = rows["own"], members["own"]
    assert own.role == "reagent"
    assert own.provenance[ROW_BEFORE_KEY]["role"] == "iso_child"
    assert member.role == role_code("reagent")
    assert member.owner_batch_peak_id == "bp-m0"
    assert member.batch_written["stage"] == "known_species"


def test_a_line_a_hand_m0_claimed_is_not_a_hand_line_and_goes_with_the_claim():
    """A line a hand M0 claimed is ``manual`` too, but belongs to the M0's
    click (MAS-1318): it is rewritten as the run's lines are."""
    claimed = {"action": ACTION_CLAIM_LINE, "claimed_by": "m0"}
    rows = {"line": _row("line", manual=claimed)}
    (rewritten, kept), members = _claim(rows, OWN)
    assert (rewritten, kept) == (1, 0)
    assert rows["line"].role == "reagent"
    assert members["line"].role == role_code("reagent")


@pytest.mark.parametrize(
    "owner, run, own_row",
    [("other", RUN, OWN), ("m0", "imported", OWN), ("m0", RUN, None)],
    ids=["under-another-row", "an-imports-row", "no-claimed-row"],
)
def test_a_hand_line_not_under_the_claimed_row_is_kept_as_it_is(owner, run, own_row):
    """Kept and counted, but not detached: the claim overrides no M0 of it."""
    rows = {"hand": _row("hand", owner=owner, manual=HAND, run=run)}
    (rewritten, kept), members = _claim(rows, own_row)
    assert (rewritten, kept) == (0, 1)
    assert rows["hand"].owner_peak_assignment_id == owner
    assert "detached_from" not in rows["hand"].provenance["manual"]
    assert members["hand"].owner_batch_peak_id == "bp-m0"
    assert members["hand"].role == role_code("iso_child")


def test_the_message_names_the_hand_lines_kept():
    assert kept_by_claim({"imported": 1}) == ""
    assert kept_by_claim({"hand_line": 1}) == (
        " 1 isotope peak assigned by hand kept as assigned, detached from the "
        "ion claimed."
    )
    assert " 2 isotope peaks " in kept_by_claim({"hand_line": 2})
