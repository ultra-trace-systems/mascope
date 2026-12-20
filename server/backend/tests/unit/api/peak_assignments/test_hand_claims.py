"""What a hand M0 claims of its lines, and the source a demoted one comes back
with (``hand_claims``)."""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments.hand_claims import (
    ACTION_CLAIM_LINE,
    _is_free,
    _run_would_take,
    is_claimed_line,
    restored_source,
    rows_answered,
    still_archived,
    undone_edits,
)
from mascope_backend.api.new.peak_assignments.hand_lines import decides_own_peak
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.tiering import LineGate
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance


CLAIMED = {"manual": {"action": ACTION_CLAIM_LINE, "at": "2026-11-27T00:00:00"}}


@pytest.mark.parametrize("source", ["database", "untargeted"])
def test_an_engine_source_comes_back_as_it_was(source):
    assert restored_source(source, None) == source


def test_a_line_a_hand_m0_claimed_comes_back_manual():
    assert restored_source("manual", CLAIMED) == "manual"


@pytest.mark.parametrize(
    "provenance",
    [
        None,
        {},
        {"manual": {"action": "set_assignment"}},
        {"manual": "claim_isotope_peak"},
        ["manual"],
    ],
)
def test_any_other_manual_row_comes_back_sourceless(provenance):
    """An archive is JSON an import could have written anything into."""
    assert restored_source("manual", provenance) is None
    assert not is_claimed_line(provenance)


def test_an_unknown_source_comes_back_sourceless_even_on_a_claimed_line():
    assert restored_source("imported", CLAIMED) is None


#: A fitted curve whose lower end opens to 0.44 of the share at an expected
#: S/N of 10 to 50, as step 5.3 measured on Orbitrap files.
CURVE = EnvelopeTolerance(snr_edges=(3.0, 10.0, 50.0), lower=(0.4, 0.44, 0.7))


def _gate(*, tof: bool) -> LineGate:
    return LineGate(
        mz_tolerance_ppm=3.0,
        abundance_floor=0.01,
        detect_snr=10.0,
        detect_from="default",
        rel_detect_no_snr=0.05,
        tof=tof,
    )


def _line(abundance_error: float) -> dict:
    return {
        "mz_error_ppm": 0.5,
        "abundance_error": abundance_error,
        "expected_snr": 20.0,
        "observed_share": 1.0 + abundance_error,
        "predicted_share": 1.0,
    }


def test_an_orbitrap_line_below_the_fixed_window_is_not_claimed_on_a_curve():
    """An Orbitrap run reads a line by its scan presence and holds it to the
    fixed window, whatever the curve allows a peak list's share."""
    assert "would not take" in _run_would_take(_line(-0.5), _gate(tof=False), CURVE)


def test_a_tof_line_below_the_fixed_window_is_claimed_within_the_curve():
    assert _run_would_take(_line(-0.5), _gate(tof=True), CURVE) == ""


@pytest.mark.parametrize("tof", [False, True])
def test_a_line_within_the_fixed_window_is_claimed_on_either(tof):
    assert _run_would_take(_line(-0.3), _gate(tof=tof), CURVE) == ""


@pytest.mark.parametrize("tof", [False, True])
def test_a_line_under_the_curve_is_not_claimed_on_either(tof):
    assert "would not take" in _run_would_take(_line(-0.6), _gate(tof=tof), CURVE)


#: Three peaks about a line at m/z 200: 1 ppm below, 4 ppm above, 8 ppm above.
BELOW, ABOVE, OUTSIDE = 199.9998, 200.0008, 200.0016


@pytest.mark.parametrize(
    "peak_id, tolerance_ppm, nearest",
    [
        ("above", 5.0, "below"),
        # The reading's own peak is the nearest: nothing to add.
        ("below", 5.0, None),
        # Outside the window, whose nearest peak is still another one.
        ("outside", 5.0, "below"),
        # A run matches no peak here, so it takes none in this one's place.
        ("above", 0.5, None),
        ("below", 0.5, None),
    ],
)
def test_a_line_reading_names_the_runs_match_where_it_is_another_peak(
    peak_id, tolerance_ppm, nearest
):
    spectrum = SpectrumLines(
        ["above", "outside", "below"], [ABOVE, OUTSIDE, BELOW], [60.0, 70.0, 10.0]
    )
    reading = spectrum.line_reading(peak_id, 200.0, 0.06, 1000.0, tolerance_ppm)
    assert reading.get("nearest_peak_id") == nearest


#: The instant of the edit asking, and of another one.
AT, EARLIER = "2026-12-02T10:00:00+00:00", "2026-12-01T10:00:00+00:00"


def _row(role="unassigned", source="manual", **manual):
    return SimpleNamespace(
        role=role, source=source, provenance={"manual": manual} if manual else None
    )


@pytest.mark.parametrize(
    "row, free",
    [
        # Nobody decided it.
        (_row(source="untargeted"), True),
        (_row(source=None), True),
        # This edit demoted it, under either name a demotion was written.
        (_row(action="demote_isotopologue", at=AT), True),
        (_row(action="demote_satellite", at=AT), True),
        # An earlier edit did, or a person left it so.
        (_row(action="demote_isotopologue", at=EARLIER), False),
        (_row(action="set_assignment", at=AT), False),
        (_row(), False),
        # Another row holds it.
        (_row(role="iso_child", action="demote_isotopologue", at=AT), False),
        (_row(role="M0", source="untargeted"), False),
    ],
)
def test_a_row_is_free_for_the_edit_that_demoted_it_and_no_other(row, free):
    assert _is_free(row, AT) is free


ENTRY = {"peak_assignment_id": "line", "at": AT}


@pytest.mark.parametrize(
    "manual, stands",
    [
        ({"action": "demote_isotopologue", "at": AT}, True),
        ({"action": "demote_satellite", "at": AT}, True),
        # The new formula claimed it at the demotion's own instant.
        ({"action": ACTION_CLAIM_LINE, "claimed_by": "m0", "at": AT}, True),
        # Decided since: demoted or claimed by another edit, claimed for
        # another M0, or set by a person.
        ({"action": "demote_isotopologue", "at": EARLIER}, False),
        ({"action": ACTION_CLAIM_LINE, "claimed_by": "m0", "at": EARLIER}, False),
        ({"action": ACTION_CLAIM_LINE, "claimed_by": "other", "at": AT}, False),
        ({"action": "set_assignment", "at": AT}, False),
        ({"action": "set_assignment", "claimed_by": "m0", "at": AT}, False),
        ({}, False),
    ],
)
def test_an_archived_peak_stands_while_the_edit_that_archived_it_is_its_last(
    manual, stands
):
    row = SimpleNamespace(provenance={"manual": manual} if manual else None)
    assert undone_edits(row, ENTRY, "m0", [ENTRY]) == (
        frozenset({AT}) if stands else frozenset()
    )


LATER, LAST = "2026-12-03T10:00:00+00:00", "2026-12-04T10:00:00+00:00"


def _step(when, row="line", **manual):
    """The entry a later edit of the M0 archived the row with: as it stood."""
    return {"peak_assignment_id": row, "at": when, "provenance": {"manual": manual}}


DEMOTED_LATER = {"action": "demote_isotopologue", "at": LATER}
CLAIMED_AT = {"action": ACTION_CLAIM_LINE, "claimed_by": "m0", "at": AT}
CLAIMED_LATER = {"action": ACTION_CLAIM_LINE, "claimed_by": "m0", "at": LATER}


@pytest.mark.parametrize(
    "manual, steps, undone",
    [
        # The next formula claimed it at AT, and the one after demoted it.
        (DEMOTED_LATER, [_step(LATER, **CLAIMED_AT)], {AT, LATER}),
        # ... or demoted and claimed it for itself.
        (CLAIMED_LATER, [_step(LATER, **CLAIMED_AT)], {AT, LATER}),
        # Three edits, two of them claims.
        (
            {"action": "demote_isotopologue", "at": LAST},
            [_step(LAST, **CLAIMED_LATER), _step(LATER, **CLAIMED_AT)],
            {AT, LATER, LAST},
        ),
        # The later edit holds no entry of the row: another M0's demotion, or
        # a claim of a row nobody had decided.
        (DEMOTED_LATER, [], set()),
        (CLAIMED_LATER, [], set()),
        (DEMOTED_LATER, [_step(LATER, row="other", **CLAIMED_AT)], set()),
        # A person set it between the two edits, or another M0 claimed it.
        (
            DEMOTED_LATER,
            [_step(LATER, action="set_assignment", claimed_by="m0", at=AT)],
            set(),
        ),
        (
            DEMOTED_LATER,
            [_step(LATER, action=ACTION_CLAIM_LINE, claimed_by="other", at=AT)],
            set(),
        ),
        # The later state was claimed for another M0.
        (
            {**CLAIMED_LATER, "claimed_by": "other"},
            [_step(LATER, **CLAIMED_AT)],
            set(),
        ),
        # An entry that names its own instant again ends the walk.
        (DEMOTED_LATER, [_step(LATER, **DEMOTED_LATER)], set()),
    ],
)
def test_an_archived_peak_stands_through_the_m0s_own_later_edits(manual, steps, undone):
    row = SimpleNamespace(provenance={"manual": manual})
    assert undone_edits(row, ENTRY, "m0", [*steps, ENTRY]) == frozenset(undone)


def test_the_states_an_undo_took_back_leave_the_archive():
    kept, other_row, undone = _step(AT), _step(LATER, row="other"), _step(LATER)
    archive = [undone, other_row, kept]
    assert still_archived(archive, {("line", LATER)}) == [other_row, kept]


def _peak(mz: float) -> SimpleNamespace:
    return SimpleNamespace(sample_peak_mz=mz)


def test_a_demoted_peak_claimed_back_is_answered_once_as_claimed():
    kept_down, claimed_back, detached = _peak(1.0), _peak(2.0), _peak(3.0)
    claimed = _peak(4.0)
    rows, mzs = rows_answered(
        [kept_down, claimed_back], (claimed_back, claimed), [detached]
    )
    assert rows == [kept_down, detached, claimed_back, claimed]
    assert mzs == (1.0,)


def test_a_demoted_peak_the_undo_restored_is_answered_once_as_restored():
    restored, kept_down = _peak(1.0), _peak(2.0)
    rows, mzs = rows_answered([restored, kept_down], (), [restored])
    assert rows == [kept_down, restored]
    assert mzs == (2.0,)


@pytest.mark.parametrize(
    ("source", "provenance", "decided"),
    [
        ("manual", {"manual": {"action": "set_assignment"}}, True),
        ("manual", {"manual": {"action": "promote_alternative"}}, True),
        ("manual", {"manual": {"action": "demote_isotopologue"}}, True),
        ("manual", None, True),
        ("manual", {}, True),
        ("manual", CLAIMED, False),
        ("untargeted", None, False),
        ("database", {"manual": {"action": "set_assignment"}}, False),
    ],
)
def test_a_person_decided_a_peak_unless_a_hand_m0_claimed_it(
    source, provenance, decided
):
    """The batch passes' reading of a ``manual`` row (MAS-1390): a peak a
    person set or demoted holds, an isotope peak a hand M0 claimed does not."""
    assert decides_own_peak(source, provenance) is decided
