"""Unit tests for the Sample view derived from the batch ledger (pure parts).

No DB: the identifiers this view mints, the shape a member row takes on its way
out, the detail built from an anchor's registry and consensus, and the snapshot
a verdict against a derived row records. See ``fold_view.py``.
"""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments.config import (
    FOLD_ENGINE,
    RESERVED_ENGINE_NAMES,
)
from mascope_backend.api.new.peak_assignments.fold_view import (
    DERIVED_READ_ONLY_CODE,
    DerivedAssignmentReadOnlyException,
    fold_assignment_id,
    fold_id_target,
    fold_run_id,
    is_fold_id,
    member_detail,
    member_row,
    member_target_id,
    verification_target,
)


# --- identifiers --------------------------------------------------------------


def test_derived_ids_round_trip_and_are_told_apart_from_stored_ones():
    assert fold_run_id("si-1") == "fold-si-1"
    assert fold_assignment_id("bp-9") == "fold-bp-9"
    assert is_fold_id(fold_run_id("si-1"))
    assert is_fold_id(fold_assignment_id("bp-9"))
    assert fold_id_target(fold_run_id("si-1")) == "si-1"
    assert fold_id_target(fold_assignment_id("bp-9")) == "bp-9"
    # Stored ids are letters and digits; none of these is ours.
    assert not is_fold_id("a1b2c3d4e5f6g7h8")
    assert not is_fold_id("")
    assert not is_fold_id(None)


def test_the_derived_engine_name_is_reserved_against_imports():
    assert FOLD_ENGINE in RESERVED_ENGINE_NAMES


def test_a_write_against_a_derived_row_is_a_coded_409():
    exc = DerivedAssignmentReadOnlyException("fold-bp-1", "Sample A", "curated")
    assert exc.status_code == 409
    assert exc.error_code == DERIVED_READ_ONLY_CODE
    assert "cannot be curated" in exc.detail
    assert "Assign the sample" in exc.detail


# --- the row -------------------------------------------------------------------

_REGISTRY = [
    {"formula": "C6H12O6", "ion_formula": "C6H13O6+", "ionization_mechanism_id": "m-h"},
    {
        "formula": "C5H12N2O4",
        "ion_formula": "C5H13N2O4+",
        "ionization_mechanism_id": "m-h",
    },
]


def _anchor(**overrides):
    base = dict(
        batch_peak_id="bp-1",
        mz=181.0707,
        candidates=list(_REGISTRY),
        alternatives=[{"formula": "C5H12N2O4", "evidence_share": 0.2, "n": 1}],
        provenance={"n_assigned": 3, "agreement": 0.67, "p_correct": 0.95},
        consensus_formula="C6H12O6",
        consensus_ion_formula="C6H13O6+",
        ionization_mechanism_id="m-h",
        consensus_tier="assigned",
        engine_tier=None,
        engine_claim=None,
        engine_level=None,
        consensus_role=None,
        support_fraction=0.67,
        n_present=3,
        is_ambiguous=0,
        best_fit_score=0.95,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _member(**overrides):
    base = dict(
        batch_peak_id="bp-1",
        sample_item_id="si-1",
        sample_peak_id="p1",
        mz_delta_ppm=-0.5524,
        intensity=5000.0,
        tier=3,  # assigned
        fit_score=0.91,
        candidate=0,
        target_compound_id=None,
        role=1,  # M0
        owner_batch_peak_id=None,
        p_correct=0.9,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_a_member_row_carries_what_the_member_has_and_names_its_anchor():
    row = member_row(_member(), _anchor())
    assert row["peak_assignment_id"] == "fold-bp-1"
    assert row["peak_assignment_run_id"] == "fold-si-1"
    assert row["batch_peak_id"] == "bp-1"
    assert (row["sample_item_id"], row["sample_peak_id"]) == ("si-1", "p1")
    # The m/z is recovered from the anchor and the member's offset.
    assert row["sample_peak_mz"] == pytest.approx(181.0707 * (1 - 0.5524e-6))
    assert row["sample_peak_intensity"] == 5000.0
    assert row["assigned_formula"] == "C6H12O6"
    # The ion formula and mechanism are the registry entry the member names.
    assert row["ion_formula"] == "C6H13O6+"
    assert row["ionization_mechanism_id"] == "m-h"
    assert (row["tier"], row["role"], row["fit_score"]) == ("assigned", "M0", 0.91)
    # No run row behind it: no curve answers for the value, so none is served.
    assert row["p_correct"] is None
    assert row["owner_peak_assignment_id"] is None


def test_what_only_a_run_computes_is_absent_rather_than_invented():
    row = member_row(_member(), _anchor())
    for key in (
        "mz_error_ppm",
        "abundance_error",
        "isotope_label",
        "isotope_formula",
        "target_compound_id",
        "target_ion_id",
        "evidence",
        "p_correct_provisional",
        "corroboration_adducts",
        "sample_peak_tof",
    ):
        assert row[key] is None, key


# --- the engine tier ---------------------------------------------------------


def test_an_m0_member_reading_the_consensus_shows_the_anchors_engine_tier():
    row = member_row(_member(), _anchor(engine_tier="candidate"))
    assert (row["tier"], row["engine_tier"]) == ("assigned", "candidate")


def test_no_engine_tier_where_no_import_gave_the_anchor_a_verdict():
    assert member_row(_member(), _anchor())["engine_tier"] is None


@pytest.mark.parametrize(
    "member",
    [
        # An isotope line of the species, not the reading the engine judged.
        pytest.param(dict(role=2, owner_batch_peak_id="bp-0"), id="iso_child"),
        pytest.param(dict(role=3), id="reagent"),
        # A sample that dissents from the batch: its formula is not the
        # consensus the verdict is about.
        pytest.param(dict(candidate=1), id="dissenting formula"),
        # No identity at all.
        pytest.param(dict(candidate=None, role=0, tier=0), id="unassigned"),
    ],
)
def test_no_engine_tier_on_a_member_that_is_not_the_judged_reading(member):
    row = member_row(_member(**member), _anchor(engine_tier="candidate"))
    assert row["engine_tier"] is None


def test_no_engine_tier_where_the_member_reads_the_formula_by_another_mechanism():
    registry = [{**_REGISTRY[0], "ionization_mechanism_id": "m-na"}, _REGISTRY[1]]
    anchor = _anchor(engine_tier="candidate", candidates=registry)
    assert member_row(_member(), anchor)["engine_tier"] is None


def test_no_engine_tier_where_the_anchor_names_no_consensus_formula():
    anchor = _anchor(engine_tier="candidate", consensus_formula=None)
    assert member_row(_member(), anchor)["engine_tier"] is None
    # A member with no identity does not "read" an anchor with none either,
    # though the two missing formulas and mechanisms are equal.
    bare = _anchor(
        engine_tier="candidate", consensus_formula=None, ionization_mechanism_id=None
    )
    assert member_row(_member(candidate=None), bare)["engine_tier"] is None


# --- the engine level ---------------------------------------------------------


def test_an_m0_member_reading_the_consensus_shows_the_anchors_engine_level():
    row = member_row(_member(), _anchor(engine_tier="candidate", engine_level="3"))
    assert (row["engine_tier"], row["engine_level"]) == ("candidate", "3")
    # A level alone, with no tier beside it, reaches the row all the same.
    assert member_row(_member(), _anchor(engine_level="4b"))["engine_level"] == "4b"


def test_no_engine_level_where_no_import_gave_the_anchor_one():
    assert member_row(_member(), _anchor())["engine_level"] is None


@pytest.mark.parametrize(
    "member",
    [
        pytest.param(dict(role=2, owner_batch_peak_id="bp-0"), id="iso_child"),
        pytest.param(dict(role=3), id="reagent"),
        pytest.param(dict(candidate=1), id="dissenting formula"),
        pytest.param(dict(candidate=None, role=0, tier=0), id="unassigned"),
    ],
)
def test_no_engine_level_on_a_member_that_is_not_the_judged_reading(member):
    row = member_row(_member(**member), _anchor(engine_level="3"))
    assert row["engine_level"] is None


def test_no_engine_level_where_the_member_reads_the_formula_by_another_mechanism():
    registry = [{**_REGISTRY[0], "ionization_mechanism_id": "m-na"}, _REGISTRY[1]]
    anchor = _anchor(engine_level="3", candidates=registry)
    assert member_row(_member(), anchor)["engine_level"] is None


def test_the_detail_carries_the_rows_engine_level():
    assert member_detail(_member(), _anchor(engine_level="3"))["engine_level"] == "3"


# --- the batch's level (step 5.8c) ------------------------------------------------

#: The batch peak's own level record, read for its consensus reading.
_BATCH_LEVEL = {
    "formula": "C6H12O6",
    "ion_formula": "C6H13O6+",
    "ionization_mechanism_id": "m-h",
    "level": "4a",
    "evidence": "rivals out by the Br lock; 3 of 4 members read 4a",
    "lift": "a library spectrum",
    "rivals": [{"formula": "C5H12N2O4", "test": "isotopes"}],
}


def _levelled(record=None, **overrides):
    provenance = {"identification_level": dict(record or _BATCH_LEVEL)}
    return _anchor(provenance=provenance, **overrides)


def test_a_member_reading_the_consensus_carries_its_batch_peaks_own_level():
    row = member_row(_member(), _levelled())
    assert row["batch_level"] == {
        "level": "4a",
        "evidence": "rivals out by the Br lock; 3 of 4 members read 4a",
        "lift": "a library spectrum",
        "batch_peak_id": "bp-1",
        "batch_level": "4a",
        "about": "batch_peak",
    }
    # The row states no level of its own: the batch's is beside it.
    assert row.get("level") is None
    # The detail carries the same, from the same row.
    assert member_detail(_member(), _levelled())["batch_level"]["level"] == "4a"


def test_no_batch_level_where_the_batch_peak_states_none():
    assert member_row(_member(), _anchor())["batch_level"] is None


def test_no_batch_level_from_a_record_read_for_another_reading():
    """A record the consensus has moved off is no level of its reading
    (``standing_batch_level_record``)."""
    other = {**_BATCH_LEVEL, "formula": "C5H12N2O4", "ion_formula": "C5H13N2O4+"}
    assert member_row(_member(), _levelled(other))["batch_level"] is None


def test_no_batch_level_from_a_record_kept_stale():
    stale = {**_BATCH_LEVEL, "stale": True}
    assert member_row(_member(), _levelled(stale))["batch_level"] is None


@pytest.mark.parametrize(
    "member",
    [
        pytest.param(dict(role=2, owner_batch_peak_id="bp-0"), id="iso_child"),
        pytest.param(dict(role=3), id="reagent"),
        pytest.param(dict(candidate=1), id="dissenting formula"),
        pytest.param(dict(candidate=None, role=0, tier=0), id="unassigned"),
    ],
)
def test_no_batch_level_on_a_member_that_is_not_the_consensus_reading(member):
    assert member_row(_member(**member), _levelled())["batch_level"] is None


def test_no_batch_level_where_the_member_reads_the_formula_by_another_mechanism():
    registry = [{**_REGISTRY[0], "ionization_mechanism_id": "m-na"}, _REGISTRY[1]]
    assert member_row(_member(), _levelled(candidates=registry))["batch_level"] is None


def test_an_isotopologue_member_names_its_owner_by_the_owners_derived_id():
    row = member_row(
        _member(sample_peak_id="p2", role=2, owner_batch_peak_id="bp-0"),
        _anchor(),
    )
    assert row["role"] == "iso_child"
    assert row["owner_peak_assignment_id"] == fold_assignment_id("bp-0")


def test_a_member_with_no_role_tier_or_intensity_reads_as_unassigned():
    """A member with no tier or role code, and none of the fields a formula
    brings: the defaults the record schema needs, not nulls."""
    row = member_row(
        _member(
            candidate=None, role=None, tier=None, intensity=None, mz_delta_ppm=None
        ),
        _anchor(),
    )
    assert (row["role"], row["tier"]) == ("unassigned", "unassigned")
    assert row["sample_peak_intensity"] == 0.0
    assert row["assigned_formula"] is None
    assert row["ion_formula"] is None and row["ionization_mechanism_id"] is None
    # No offset stored: the member sits at its anchor's m/z.
    assert row["sample_peak_mz"] == 181.0707


def test_a_member_pointing_past_the_registry_carries_no_formula_at_all():
    row = member_row(_member(candidate=7), _anchor())
    assert row["assigned_formula"] is None
    assert row["ion_formula"] is None


# --- the detail ------------------------------------------------------------------


def test_the_detail_offers_the_anchors_other_identities_as_alternatives():
    detail = member_detail(_member(), _anchor())
    assert [a["assigned_formula"] for a in detail["alternatives"]] == ["C5H12N2O4"]
    (alt,) = detail["alternatives"]
    assert alt["ion_formula"] == "C5H13N2O4+"
    assert alt["ionization_mechanism_id"] == "m-h"
    assert alt["source"] == FOLD_ENGINE
    # The consensus share that formula holds rides along where the anchor has one.
    assert (alt["evidence_share"], alt["n_members"]) == (0.2, 1)


def _curve_row(curve, own=None, calibrated=None):
    """A run row as ``member_levels.run_rows_of`` reads it, with its curve."""
    return SimpleNamespace(
        peak_assignment_id="pa-1",
        assigned_formula="C6H12O6",
        level=None,
        level_block=None,
        row_calibrated=calibrated,
        row_calibration=own,
        run_calibration=curve,
    )


_PROVISIONAL = {"instrument": "orbi", "provisional": True}
_SERVED = {"instrument": "orbi", "provisional": False}


def test_the_detail_provenance_is_the_anchors_with_this_members_probability():
    detail = member_detail(_member(p_correct=0.9), _anchor(), _curve_row(_SERVED))
    provenance = detail["provenance"]
    assert provenance["n_assigned"] == 3 and provenance["agreement"] == 0.67
    assert provenance["p_correct"] == 0.9  # the member's, not the anchor's 0.95
    batch = provenance["batch_peak"]
    assert batch["batch_peak_id"] == "bp-1"
    assert batch["consensus_formula"] == "C6H12O6"
    assert batch["n_present"] == 3
    assert batch["is_ambiguous"] is False


def test_a_member_read_at_a_provisional_curve_serves_no_probability():
    """MAS-1132: the row and the detail withhold it, and the anchor's member
    maximum spread into the detail's provenance does not show through."""
    run_row = _curve_row(_PROVISIONAL)
    assert member_row(_member(), _anchor(), run_row)["p_correct"] is None
    detail = member_detail(_member(), _anchor(), run_row)
    assert detail["p_correct"] is None
    assert detail["provenance"]["p_correct"] is None


def test_a_member_read_at_a_curve_no_longer_provisional_serves_its_probability():
    run_row = _curve_row(_SERVED)
    assert member_row(_member(), _anchor(), run_row)["p_correct"] == 0.9
    assert member_detail(_member(), _anchor(), run_row)["p_correct"] == 0.9


def test_a_run_row_with_its_own_block_answers_with_that_block():
    own_served = _curve_row(_PROVISIONAL, own=_SERVED, calibrated=True)
    assert member_row(_member(), _anchor(), own_served)["p_correct"] == 0.9
    own_none = _curve_row(_SERVED, own=None, calibrated=False)
    assert member_row(_member(), _anchor(), own_none)["p_correct"] is None


def test_the_detail_serves_no_probability_a_batch_record_displaced():
    """MAS-1581: the members a batch record displaced keep the p_correct they
    were read at, and no run's curve answers for it on a derived row - even
    where the member's own is served."""
    provenance = {
        "n_assigned": 3,
        "known_species": {
            "formula": "C6H12O6",
            "displaced_members": {"si-2": {"candidate": 1, "p_correct": 0.7}},
        },
        "manual": {"candidate": 0, "displaced_members": [{"p_correct": 0.6}]},
        "corroboration": {"n_adducts": 2, "boost": 0.05},
    }
    detail = member_detail(
        _member(p_correct=0.9), _anchor(provenance=provenance), _curve_row(_SERVED)
    )
    served = detail["provenance"]
    assert served["p_correct"] == 0.9  # the member's own, served
    assert served["known_species"]["displaced_members"]["si-2"] == {
        "candidate": 1,
        "p_correct": None,
    }
    assert served["known_species"]["formula"] == "C6H12O6"
    assert served["manual"]["displaced_members"] == [{"p_correct": None}]
    assert served["corroboration"] == {"n_adducts": 2, "boost": None}
    # The anchor's record itself is not touched.
    assert provenance["known_species"]["displaced_members"]["si-2"]["p_correct"] == 0.7


def test_the_detail_provenance_leaves_out_a_record_kept_stale():
    # A record the consensus keeps marked stale stands for no reading the row
    # could carry (MAS-983).
    provenance = {
        "n_assigned": 3,
        "series": {"formula": "C6H12O6", "unit": "CH2"},
        "co_variation": {"formula": "C5H12N2O4", "stale": True},
    }
    detail = member_detail(_member(), _anchor(provenance=provenance))
    assert detail["provenance"]["series"] == {"formula": "C6H12O6", "unit": "CH2"}
    assert "co_variation" not in detail["provenance"]


def test_an_unassigned_member_lists_every_identity_and_no_provenance_surprises():
    detail = member_detail(
        _member(candidate=None, tier=0),
        _anchor(provenance=None, alternatives=None),
    )
    assert [a["assigned_formula"] for a in detail["alternatives"]] == [
        "C6H12O6",
        "C5H12N2O4",
    ]
    assert detail["alternatives"][0]["evidence_share"] is None
    assert set(detail["provenance"]) == {"batch_peak", "p_correct"}


# --- the verification snapshot ----------------------------------------------------


def test_a_verdict_against_a_derived_row_snapshots_the_member_and_links_no_row():
    target = verification_target(_member(), _anchor())
    assert (target.sample_item_id, target.sample_peak_id) == ("si-1", "p1")
    assert target.assigned_formula == "C6H12O6"
    assert target.ionization_mechanism_id == "m-h"
    assert target.fit_score == 0.91
    # The evidence is carried, not left unset: a verdict without one is filtered
    # out of the confidence calibration's label pool. It is fit x plausibility,
    # and C6H12O6 is plausible at 1.0, so here it is the fit itself.
    assert target.provenance == {"p_correct": 0.9, "evidence": 0.91}
    assert target.peak_assignment_id is None
    assert target.peak_assignment_run_id is None


@pytest.mark.parametrize("candidate", [None, 5])
def test_a_verdict_target_without_a_registry_entry_has_no_mechanism(candidate):
    target = verification_target(_member(candidate=candidate), _anchor())
    assert target.ionization_mechanism_id is None


def test_tier_and_role_codes_round_trip_and_unknown_codes_read_as_unassigned():
    from mascope_backend.api.new.peak_assignments.batch_peaks import (
        ROLE_CODES,
        TIER_CODES,
        role_code,
        role_name,
        tier_code,
        tier_name,
    )

    for tier, code in TIER_CODES.items():
        assert tier_code(tier) == code and tier_name(code) == tier
    for role, code in ROLE_CODES.items():
        assert role_code(role) == code and role_name(code) == role
    assert tier_code(None) is None and role_code(None) is None
    assert tier_name(None) is None and role_name(None) is None
    assert tier_name(99) is None and role_name(99) is None
    row = member_row(_member(tier=99, role=99), _anchor())
    assert (row["tier"], row["role"]) == ("unassigned", "unassigned")


def test_the_source_is_the_registry_entrys_where_one_was_recorded():
    """The member that brought an identity names where it came from; a row
    derived from another member of the same identity reports that source, and
    an entry recorded without one reports none."""
    anchor = _anchor()
    anchor.candidates = [
        {**_REGISTRY[0], "source": "untargeted"},
        dict(_REGISTRY[1]),
    ]
    assert member_row(_member(candidate=0), anchor)["source"] == "untargeted"
    assert member_row(_member(candidate=1), anchor)["source"] is None


def test_the_target_shown_is_the_registry_entrys_and_never_the_rows_own():
    """A member of the batch that matched the identity to a target recorded
    the compound on the registry entry; a derived row of that identity shows
    it (member_target_id feeds the listing) but never claims it as its own
    ``target_compound_id``, since the entry is shared by every member. An entry
    recorded without one names none - an empty id included."""
    anchor = _anchor()
    anchor.candidates = [
        {**_REGISTRY[0], "target_compound_id": "tc-1"},
        {**_REGISTRY[1], "target_compound_id": ""},
    ]
    assert member_target_id(_member(candidate=0), anchor) == "tc-1"
    assert member_target_id(_member(candidate=1), anchor) is None
    assert member_target_id(_member(), _anchor()) is None
    assert member_target_id(_member(candidate=None), anchor) is None
    assert member_row(_member(candidate=0), anchor)["target_compound_id"] is None


def test_the_target_shown_is_the_members_own_over_its_entrys():
    """MAS-992: two members matched two isomers through one ion and share the
    entry, which keeps the first compound. Each shows its own; one that names
    none (folded before members kept one, or rewritten by a stage) shows the
    entry's. The row's own ``target_compound_id`` stays None either way."""
    anchor = _anchor()
    anchor.candidates = [{**_REGISTRY[0], "target_compound_id": "tc-glucose"}]
    fructose = _member(candidate=0, target_compound_id="tc-fructose")
    assert member_target_id(fructose, anchor) == "tc-fructose"
    assert member_target_id(_member(candidate=0), anchor) == "tc-glucose"
    # A member of an entry with no target still shows its own.
    assert member_target_id(fructose, _anchor()) == "tc-fructose"
    assert member_row(fructose, anchor)["target_compound_id"] is None


def test_a_member_the_fold_read_shows_its_own_target_or_none():
    """MAS-1218: a member the fold wrote (``target_read``) reads its own and
    nothing else. Folded again with no target, it shows none, though the
    entry still keeps the compound it brought earlier; a member without the
    flag (folded before it, or re-pointed) still shows the entry's."""
    anchor = _anchor()
    anchor.candidates = [{**_REGISTRY[0], "target_compound_id": "tc-glucose"}]
    refolded = _member(candidate=0, target_compound_id=None, target_read=True)
    assert member_target_id(refolded, anchor) is None
    fructose = _member(candidate=0, target_compound_id="tc-fructose", target_read=True)
    assert member_target_id(fructose, anchor) == "tc-fructose"
    unread = _member(candidate=0, target_compound_id=None, target_read=False)
    assert member_target_id(unread, anchor) == "tc-glucose"


# --- why a member reads nothing (MAS-1656) --------------------------------------


def _unread(**overrides):
    """A member whose run read no formula, its reason kept as a code."""
    return _member(candidate=None, tier=None, role=None, **overrides)


_SEARCHED = {
    "reason": "every_candidate_refused",
    "from": "batch_search",
    "samples": {"every_candidate_refused": 2},
    "refused": 4,
    "refused_candidates": [{"formula": "C9H8O", "refused_by": "senior"}],
}


def test_a_derived_row_carries_the_reason_its_member_keeps():
    row = member_row(_unread(unexplained=4), _anchor(consensus_formula=None))
    assert row["unexplained"] == "no_formula_in_window"
    # The step, the count and the candidates stay on the run's row.
    assert (
        row["unexplained_rule"],
        row["unexplained_refused"],
        row["refused_candidates"],
    ) == (None, None, None)


def test_a_derived_row_reading_a_formula_carries_no_reason():
    assert member_row(_member(unexplained=4), _anchor())["unexplained"] is None


def test_a_member_folded_before_the_record_carries_none():
    assert member_row(_unread(), _anchor(consensus_formula=None))["unexplained"] is None


def test_a_derived_detail_states_its_members_record_not_the_batch_peaks():
    anchor = _anchor(consensus_formula=None, provenance={"unexplained": _SEARCHED})
    detail = member_detail(_unread(unexplained=2), anchor)
    assert detail["provenance"]["unexplained"] == {"reason": "below_height_limit"}
    # A member with no reason of its own states none, not its anchor's.
    assert "unexplained" not in member_detail(_unread(), anchor)["provenance"]
