"""The identification level a sample's run states of each committed row
(MAS-1634).

Each committed monoisotopic row is one pooled pair of one file alone,
levelled by peaky's rules (``level_rules``) from the facts its run recorded
(``level_inputs``): the competitors in its calibrated window and the line
tests over them, its split's decompositions, its amine facts, its fluorine
and CF2 ladder, its structures and its name universe, and the run's
instrument class and calibrated window. These tests store the records as the
facts modules write them and read the level back.
"""

from __future__ import annotations

import copy

import pytest

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.identification_level import (
    ENGINE_LEVELS,
    IDENTIFICATION_LEVEL,
    LEVEL_COLUMN,
    LEVEL_RULES_VERSION,
    LEVELS,
    apply_levels,
    contract_columns,
    engine_stated,
    hand_level,
    inherited_level,
    level_fields,
    level_lines,
    members_level,
)
from mascope_backend.api.new.peak_assignments.level_inputs import (
    amine_calls,
    missing_facts,
    run_facts,
    sample_pair,
)


NOTATIONS = {"im-no3": "[M+NO3]-", "im-h": "[M-H]-", "im-mh": "[M+H]+"}

ORBITRAP = {
    "instrument_class": {
        "reference_mz": 200.0,
        "orbitrap_r200": 50000.0,
        "r200": 120000.0,
        "class": "orbitrap",
        "file_type": "orbi",
        "assessed": True,
    },
    "calibrated_window": {"calibrated_alone": True, "mu_ppm": 0.1, "sigma_ppm": 0.4},
}


def model(**changes) -> dict:
    out = copy.deepcopy(ORBITRAP)
    for key, value in changes.items():
        out[key] = value
    return out


def reading(formula, mechanism, *, committed=False, plausible=True, **more) -> dict:
    out = {"mechanism": mechanism, "formula": formula, "plausible": plausible}
    if committed:
        out["committed"] = True
    out.update(more)
    return out


def facts(**changes) -> dict:
    """A committed nitrate cluster's facts: its ion unique in its window, its
    one decomposition the committed one, no line in band."""
    base = {
        "competitors": {
            "window": {"low_ppm": -1.1, "high_ppm": 1.3},
            "space": "level",
            "competitors": [],
            "competitors_total": 0,
            "not_counted": [],
            "not_counted_total": 0,
            "kept_out": [],
            "kept_out_total": 0,
            "alternatives_measured": False,
            "detail": "",
        },
        "isotope_lines": {
            "file": {"gate": 100.0, "height": 1e5},
            "lines": [],
            "competitors": [],
            "source": {
                "nmin": 1,
                "files": 1,
                "a": [],
                "b": [],
                "matched": {"neutral": [], "adduct": [], "lines": []},
                "competitors_tested": 0,
                "excluded": [],
                "contradicted": False,
            },
            "c13_gate": {"fact": False, "why": "few_files"},
        },
        "split": {
            "ion": "C10H16NO7-",
            "channel": "[M+NO3]-",
            "grid": ["[M+NO3]-", "[M-H]-"],
            "readings": [
                reading("C10H16O4", "[M+NO3]-", committed=True),
                reading("C10H17NO7", "[M-H]-", plausible=False, fails="senior_cap"),
            ],
            "locked": [],
            "space": {"profile": "NO3", "context": "chamber"},
        },
        "formula_structures": {"count": None, "detail": "not enumerated"},
        "name_universe": {
            "evaluable": False,
            "not_evaluated": "the reference data lacks mcm331",
            "n": 1,
            "lift": False,
            "name": None,
            "detail": "not evaluated",
        },
    }
    base.update(changes)
    return base


def row(
    row_id="r1",
    *,
    formula="C10H16O4",
    mechanism="im-no3",
    ion="C10H16NO7-",
    peak_facts=None,
    **provenance,
) -> dict:
    return {
        "peak_assignment_id": row_id,
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
        "source": "untargeted",
        "provenance": {
            "evidence": 0.9,
            "plausibility": 0.9,
            "peak_facts": facts() if peak_facts is None else peak_facts,
            **provenance,
        },
    }


def level_of(one: dict, *, measurement=None, profile="NO3") -> dict:
    apply_levels(
        [one],
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP if measurement is None else measurement,
        profile_name=profile,
    )
    return one["provenance"][IDENTIFICATION_LEVEL]


# --- the run ------------------------------------------------------------------------


def test_a_row_with_its_facts_reads_by_peakys_rules():
    one = row()
    record = level_of(one)
    assert record["level"] == scale.LEVEL_4B
    assert one[LEVEL_COLUMN] == scale.LEVEL_4B
    assert record["rules_version"] == LEVEL_RULES_VERSION
    assert record["scale"] == f"peaky {scale.SCALE_RELEASE}"
    assert record["split"]["pinned"] is True
    assert record["rule_3c_why"] == "not evaluated: the reference data lacks mcm331"


def test_the_run_records_the_rules_version_and_the_count_per_level():
    rows = [row("r1"), row("r2", formula="C9H14O4", ion="C9H14NO7-")]
    summary = apply_levels(
        rows, notation_by_id=NOTATIONS, measurement_model=ORBITRAP, profile_name="NO3"
    )
    assert summary["level_rules_version"] == LEVEL_RULES_VERSION
    assert summary["levels"] == {"4b": 2}
    assert summary["options"]["label_alone_4b"] == "on"
    assert summary["options"]["cluster_partner"] == "on"
    assert "needs_rerun" not in summary


def test_a_tof_sample_alone_is_not_assessed():
    tof = model(
        instrument_class={
            "r200": 9652.0,
            "class": "tof",
            "assessed": False,
            "reason": "tof_file",
        }
    )
    record = level_of(row(), measurement=tof)
    assert record["level"] == scale.NOT_ASSESSED
    assert record["claim"] == scale.CLAIM_NOT_ASSESSED


def test_a_file_with_no_width_model_is_not_assessed():
    none = model(
        instrument_class={
            "r200": None,
            "class": None,
            "assessed": False,
            "reason": "no_width_model",
        }
    )
    assert level_of(row(), measurement=none)["level"] == scale.NOT_ASSESSED


def test_a_sample_that_did_not_calibrate_alone_states_no_level():
    uncalibrated = model(calibrated_window={"calibrated_alone": False})
    one = row(peak_facts={k: v for k, v in facts().items() if k != "competitors"})
    record = level_of(one, measurement=uncalibrated)
    assert record["level"] is None
    assert one[LEVEL_COLUMN] is None
    assert "not calibrated" in record["evidence"]


def test_a_run_whose_rows_lack_a_fact_the_rules_read_is_marked_for_a_rerun():
    one = row(peak_facts={k: v for k, v in facts().items() if k != "split"})
    summary = apply_levels(
        [one], notation_by_id=NOTATIONS, measurement_model=ORBITRAP, profile_name="NO3"
    )
    assert summary["needs_rerun"] is True
    assert summary["missing_facts"] == {"split": 1}
    record = one["provenance"][IDENTIFICATION_LEVEL]
    assert record["level"] is None and record["needs_rerun"] is True


def test_a_run_from_before_the_instrument_class_is_marked_for_a_rerun():
    summary = apply_levels(
        [row()], notation_by_id=NOTATIONS, measurement_model={}, profile_name="NO3"
    )
    assert summary["missing_facts"] == {"measurement_model.instrument_class": 1}


def test_an_isotopologue_shows_its_owners_level():
    owner = row()
    child = {
        "peak_assignment_id": "c1",
        "role": "iso_child",
        "assigned_formula": "C10H16O4",
        "owner_peak_assignment_id": "r1",
        "provenance": {},
    }
    apply_levels(
        [owner, child],
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP,
        profile_name="NO3",
    )
    record = child["provenance"][IDENTIFICATION_LEVEL]
    assert child[LEVEL_COLUMN] == owner[LEVEL_COLUMN] == scale.LEVEL_4B
    assert record["inherited_from"] == "r1"


def test_an_isotopologue_with_no_monoisotopic_row_states_no_level():
    record = inherited_level(None, "gone")
    assert record["level"] is None


# --- the reader: each fact where the fact map names it ------------------------------


def test_a_competitor_left_in_the_window_holds_the_row_at_5a():
    competitors = facts()["competitors"] | {
        "competitors": [
            {
                "ion": "C9H12NO8-",
                "sources": ["window"],
                "readings": [{"formula": "C9H12O5", "mechanism": "[M+NO3]-"}],
            }
        ],
        "competitors_total": 1,
    }
    record = level_of(row(peak_facts=facts(competitors=competitors)))
    assert record["level"] == scale.LEVEL_5A
    assert record["competitors_left"] == ["C9H12O5 [M+NO3]-"]
    assert record["rivals"] == [
        {
            "formula": "C9H12O5 [M+NO3]-",
            "ion_formula": "C9H12NO8-",
            "record": "peak_facts.competitors",
            "test": "open",
        }
    ]


def test_a_competitor_the_line_tests_exclude_is_out():
    competitors = facts()["competitors"] | {
        "competitors": [
            {
                "ion": "C9H12NO8-",
                "sources": ["window"],
                "readings": [{"formula": "C9H12O5", "mechanism": "[M+NO3]-"}],
            }
        ],
        "competitors_total": 1,
    }
    lines = copy.deepcopy(facts()["isotope_lines"])
    lines["source"]["excluded"] = [
        {
            "ion": "C9H12NO8-",
            "list": "competitors",
            "files": 1,
            "a": [{"line": "13C", "what": "absent", "bad": 1, "tested": 1}],
        }
    ]
    record = level_of(
        row(peak_facts=facts(competitors=competitors, isotope_lines=lines))
    )
    assert record["level"] == scale.LEVEL_4B
    assert record["rivals"][0]["test"] == "isotopes"


def test_an_isotope_line_competitor_is_never_excluded_on_one_file():
    competitors = facts()["competitors"] | {
        "competitors": [
            {
                "ion": "13C line of C9H13O4-",
                "sources": ["isotope_line"],
                "readings": [{"formula": "C9H14O4", "mechanism": None}],
                "predicted_share_of_peak": 0.7,
            }
        ],
        "competitors_total": 1,
    }
    lines = copy.deepcopy(facts()["isotope_lines"])
    lines["source"]["excluded"] = [{"ion": "13C line of C9H13O4-", "a": [{}]}]
    record = level_of(
        row(peak_facts=facts(competitors=competitors, isotope_lines=lines))
    )
    assert record["level"] == scale.LEVEL_5A
    assert record["competitors_left"] == ["13C line of C9H13O4-"]


def test_competitors_past_the_listed_ones_stand_untested():
    competitors = facts()["competitors"] | {"competitors": [], "competitors_total": 3}
    record = level_of(row(peak_facts=facts(competitors=competitors)))
    assert record["level"] == scale.LEVEL_5A
    assert record["competitors_left"] == [
        "3 more in the window, past the 0 the record lists"
    ]


def test_a_shadow_only_competitor_is_listed_and_not_counted():
    competitors = facts()["competitors"] | {
        "not_counted": [
            {
                "ion": "C8H7F2O5-",
                "sources": ["window"],
                "why": "family_not_open",
                "readings": [{"formula": "C8H8F2O3", "mechanism": "[M+NO3]-"}],
            }
        ],
        "not_counted_total": 1,
    }
    record = level_of(row(peak_facts=facts(competitors=competitors)))
    assert record["level"] == scale.LEVEL_4B
    assert record["not_counted"] == ["C8H8F2O3 [M+NO3]-"]


def test_a_committed_neutral_no_widening_admits_is_untestable():
    competitors = facts()["competitors"] | {"widened": {"admitted": False}}
    record = level_of(row(peak_facts=facts(competitors=competitors)))
    assert record["level"] == scale.LEVEL_5B
    assert record["untested"] == ["outside_enumerable_space"]


def test_the_reading_contradicted_by_its_own_lines_is_5b():
    lines = copy.deepcopy(facts()["isotope_lines"])
    lines["source"]["a"] = [{"line": "13C", "what": "absent", "bad": 1, "tested": 1}]
    lines["source"]["contradicted"] = True
    record = level_of(row(peak_facts=facts(isotope_lines=lines)))
    assert record["level"] == scale.LEVEL_5B
    assert record["rejected_by"] == ["contradicted_own_line_a"]


def test_the_13c_gate_gives_c_and_the_vote_gives_the_other_elements():
    lines = copy.deepcopy(facts()["isotope_lines"])
    lines["source"]["matched"] = {"neutral": ["C", "S"], "adduct": [], "lines": []}
    sulfur = row(
        formula="C10H16O4S", ion="C10H16NO7S-", peak_facts=facts(isotope_lines=lines)
    )
    record = level_of(sulfur)
    # The vote's C is not read: on an Orbitrap only the 13C gate gives it.
    assert record["fact_kind"] == "ion: 34S"
    lines["c13_gate"] = {"fact": True, "source": "own", "tested": 1, "in_band": 1}
    record = level_of(
        row(
            formula="C10H16O4S",
            ion="C10H16NO7S-",
            peak_facts=facts(isotope_lines=lines),
        )
    )
    assert record["level"] == scale.LEVEL_4A
    assert record["fact_kind"] == "ion: 13C, 34S"


def test_a_line_of_an_element_the_adduct_brings_is_no_fact():
    lines = copy.deepcopy(facts()["isotope_lines"])
    lines["source"]["matched"] = {"neutral": [], "adduct": ["Br"], "lines": ["81Br"]}
    record = level_of(row(peak_facts=facts(isotope_lines=lines)))
    assert record["level"] == scale.LEVEL_4B


def test_an_open_split_reads_4c_with_its_why():
    split = copy.deepcopy(facts()["split"])
    split["readings"][1] = reading("C10H17NO7", "[M-H]-")
    record = level_of(row(peak_facts=facts(split=split)))
    assert record["level"] == scale.LEVEL_4C
    assert record["ion_only_why"].startswith("split open: 2 decompositions")
    assert record["claim"] == scale.CLAIM_ION


def test_a_window_isobar_keeps_the_split_open():
    split = copy.deepcopy(facts()["split"])
    split["readings"][1] = reading(
        "C10H17NO7", "[M-H]-", outside=["N/C"], window="window_isobar", reagent="HNO3"
    )
    assert level_of(row(peak_facts=facts(split=split)))["level"] == scale.LEVEL_4C


def test_a_window_only_reading_is_out():
    split = copy.deepcopy(facts()["split"])
    split["readings"][1] = reading(
        "C10H17NO7", "[M-H]-", outside=["O/C"], window="window_only"
    )
    record = level_of(row(peak_facts=facts(split=split)))
    assert record["level"] == scale.LEVEL_4B
    assert "pinned only by the context window" in record["split"]["how"]


def test_an_ion_only_channel_reads_4c():
    split = copy.deepcopy(facts()["split"])
    split["ion_only"] = True
    split["readings"] = []
    one = row(mechanism="im-e", peak_facts=facts(split=split))
    apply_levels(
        [one],
        notation_by_id={**NOTATIONS, "im-e": "[M]-."},
        measurement_model=ORBITRAP,
        profile_name="NO3",
    )
    record = one["provenance"][IDENTIFICATION_LEVEL]
    assert record["level"] == scale.LEVEL_4C
    assert record["ion_only_why"].startswith("ion-only channel")


def test_the_15n_label_pins_and_alone_reads_4b():
    split = {
        "ion": "C10H16[15N]O7-",
        "channel": "[M+^NO3]-",
        "grid": ["[M+^NO3]-", "[M-H]-"],
        "readings": [reading("C10H16O4", "[M+^NO3]-", committed=True)],
        "locked": [],
        "label": {"adduct": True, "ion": True, "neutral": False},
    }
    one = row(mechanism="im-15", ion="C10H16[15N]O7-", peak_facts=facts(split=split))
    apply_levels(
        [one],
        notation_by_id={**NOTATIONS, "im-15": "[M+^NO3]-"},
        measurement_model=ORBITRAP,
        profile_name="NO3_15N",
    )
    record = one["provenance"][IDENTIFICATION_LEVEL]
    assert record["level"] == scale.LEVEL_4B
    assert any(tag.startswith("15N label alone") for tag in record["tags"])


def test_lowconf_on_one_file_is_the_rows_own_evidence_under_the_bar():
    record = level_of(row(evidence=0.79))
    assert record["level"] == scale.LEVEL_5A
    assert record["ceilings"] == ["low_confidence"]
    assert record["evidence"].startswith(
        "5a: the evidence is under 0.80 in every sample: not established (5a "
        "ceiling; a sample at 0.80 or above lifts it), not refuted"
    )
    assert level_of(row(evidence=0.80))["level"] == scale.LEVEL_4B


def test_unconfirmed_fluorine_and_an_incomplete_ladder_cap_at_5a():
    record = level_of(
        row(
            peak_facts=facts(fluorine={"f": 5, "confirmed_by": [], "unconfirmed": True})
        )
    )
    assert record["ceilings"] == ["fluorine_ladder_incomplete"]
    lifts = facts(
        fluorine={"f": 5, "confirmed_by": [], "unconfirmed": True},
        cf2_ladder={"members": [], "lifts": True, "full": False, "refuted_by": None},
    )
    assert level_of(row(peak_facts=lifts))["ceilings"] == ["fluorine_ladder_incomplete"]
    full = facts(
        fluorine={"f": 5, "confirmed_by": [], "unconfirmed": True},
        cf2_ladder={"members": [], "lifts": True, "full": True, "refuted_by": None},
    )
    assert level_of(row(peak_facts=full))["level"] == scale.LEVEL_4B


def test_a_refuted_ladder_rejects_the_row():
    refuted = facts(
        cf2_ladder={
            "members": [],
            "lifts": False,
            "full": False,
            "refuted_by": {"by": "13c_line", "carbons_read": 9},
        }
    )
    record = level_of(row(peak_facts=refuted))
    assert record["level"] == scale.LEVEL_5B
    assert "chemistry_rule" in record["rejected_by"]


def test_the_mass_z_past_six_rejects_the_row():
    record = level_of(row(mass_z=6.4))
    assert record["level"] == scale.LEVEL_5B


def test_a_single_structure_on_a_4a_is_2c():
    lines = copy.deepcopy(facts()["isotope_lines"])
    lines["source"]["matched"] = {"neutral": ["O"], "adduct": [], "lines": ["18O"]}
    one = row(
        peak_facts=facts(
            isotope_lines=lines, formula_structures={"count": 1, "detail": "one"}
        )
    )
    assert level_of(one)["level"] == scale.LEVEL_2C


def test_a_named_compound_of_an_evaluated_universe_is_3c():
    universe = {
        "evaluable": True,
        "not_evaluated": None,
        "n": 1,
        "lift": True,
        "name": "pinonic acid",
        "detail": "one compound",
    }
    record = level_of(row(peak_facts=facts(name_universe=universe)))
    assert record["level"] == scale.LEVEL_3C
    assert record["rung_base"] == scale.LEVEL_4B


def test_with_a_required_universe_source_missing_no_row_reads_3c():
    # The shipped universe lacks MCM v3.3.1 (Decision MAS-1731): no formula
    # is evaluated, so the gap rule leaves 3c not evaluated on every row.
    rows = [
        row(f"r{n}", formula=f"C{n}H{2 * n}O4", ion=f"C{n}H{2 * n}NO7-")
        for n in range(5, 12)
    ]
    apply_levels(
        rows, notation_by_id=NOTATIONS, measurement_model=ORBITRAP, profile_name="NO3"
    )
    for one in rows:
        record = one["provenance"][IDENTIFICATION_LEVEL]
        assert record["level"] != scale.LEVEL_3C
        assert record["rule_3c_why"].startswith("not evaluated")


# --- the amine gate alone (no time series) ------------------------------------------


AMINE = {
    "readings": [
        {
            "formula": "C6H10O3",
            "si": False,
            "carbon": 6,
            "oxygen": 3,
            "class": "multifunctional",
            "amine": {"formula": "C6H13NO3", "possible": True},
            "protected": [],
            "parents": [
                {
                    "mechanism": "[M+H]+",
                    "ion": "C6H11O3+",
                    "mz": 131.07,
                    "in_scan": True,
                    "present_as": [],
                }
            ],
            "admissible": True,
        },
    ],
    "scan": [50.0, 500.0],
}


def test_alone_a_multifunctional_y_present_as_a_parent_keeps_its_nh4_reading():
    # The no-time-series path: Y committed as [M+H]+ by name is present.
    [call] = amine_calls(AMINE, frozenset({("C6H10O3", "[M+H]+")}))
    assert call.kept and not call.pins
    assert "no time series" in call.how


def test_alone_a_multifunctional_y_whose_parents_are_absent_is_re_read():
    # On the uronium side channel Y's absent parents still refute it.
    [call] = amine_calls(AMINE, frozenset())
    assert not call.kept


def test_alone_a_weak_y_whose_parents_are_absent_is_re_read_as_the_amine():
    weak = copy.deepcopy(AMINE)
    weak["readings"][0]["class"] = "weak"
    [call] = amine_calls(weak, frozenset())
    assert not call.kept


def test_silicon_and_protection_keep_and_pin():
    si = copy.deepcopy(AMINE)
    si["readings"][0]["si"] = True
    assert amine_calls(si, frozenset())[0].pins
    guarded = copy.deepcopy(AMINE)
    guarded["readings"][0]["protected"] = [
        {"by": "reference_list", "mechanism": "[M+H]+"}
    ]
    assert amine_calls(guarded, frozenset())[0].pins


def test_an_impossible_amine_keeps_the_nh4_reading_pinned():
    impossible = copy.deepcopy(AMINE)
    impossible["readings"][0]["class"] = "weak"
    impossible["readings"][0]["amine"] = {"formula": "X", "possible": False}
    [call] = amine_calls(impossible, frozenset())
    assert call.kept and call.pins


def test_on_a_batch_tracking_keeps_the_reading_as_a_tag():
    tracking = {
        "C6H10O3": {
            "parents": [{"mechanism": "[M+H]+", "r": 0.8, "bins": 14, "shaped": True}]
        }
    }
    [call] = amine_calls(AMINE, frozenset(), tracking=tracking)
    assert call.kept and call.tracks and not call.pins


def test_a_uronium_amine_reading_with_an_admissible_nh4_reading_reads_4c():
    split = {
        "ion": "C6H14NO3+",
        "channel": "[M+H]+",
        "grid": ["[M+H]+", "[M+CH4N2O+H]+", "[M+NH4]+"],
        "readings": [
            reading("C6H13NO3", "[M+H]+", committed=True),
            reading("C6H10O3", "[M+NH4]+"),
        ],
        "locked": [],
    }
    one = row(
        formula="C6H13NO3",
        mechanism="im-mh",
        ion="C6H14NO3+",
        peak_facts=facts(split=split, amine=AMINE),
    )
    apply_levels(
        [one],
        notation_by_id={**NOTATIONS, "im-mh": "[M+H]+"},
        measurement_model=ORBITRAP,
        profile_name="UR",
    )
    record = one["provenance"][IDENTIFICATION_LEVEL]
    assert record["level"] == scale.LEVEL_4C
    assert "amine default" in record["ion_only_why"]
    # Y committed as its own [M+H]+ by name: the gate keeps the NH4 reading,
    # and the committed amine reading is contested.
    parent = row("r2", formula="C6H10O3", mechanism="im-mh", ion="C6H11O3+")
    apply_levels(
        [one, parent],
        notation_by_id={**NOTATIONS, "im-mh": "[M+H]+"},
        measurement_model=ORBITRAP,
        profile_name="UR",
    )
    record = one["provenance"][IDENTIFICATION_LEVEL]
    assert record["level"] == scale.LEVEL_4C
    assert "contested" in record["ion_only_why"]


# --- hand rows, the record's reads and the vocabulary --------------------------------


def test_a_hand_row_whose_competitors_no_run_enumerated_reads_5a():
    hand = {
        "role": "M0",
        "assigned_formula": "C10H16O4",
        "source": "manual",
        "provenance": {},
    }
    record = hand_level(hand)
    assert record["level"] == scale.LEVEL_5A
    assert record["evidence"].startswith("5a: competitors not enumerated")


def test_a_hand_row_refuted_by_a_setter_reads_5b():
    hand = {
        "role": "M0",
        "assigned_formula": "C10H16O4",
        "source": "manual",
        "provenance": {"plausibility": 0.01},
    }
    assert hand_level(hand)["level"] == scale.LEVEL_5B


def test_a_record_made_row_with_its_facts_reads_the_ion_formula_at_best():
    one = row(source="manual")
    one["source"] = "manual"
    record = level_of(one)
    assert record["level"] == scale.LEVEL_4C
    assert record["ion_only_why"].startswith("record-made row")


def test_the_engine_states_no_3a_and_no_level_1():
    assert "3a" not in ENGINE_LEVELS and "1" not in ENGINE_LEVELS
    with pytest.raises(ValueError):
        engine_stated({"level": "3a"})
    with pytest.raises(ValueError):
        engine_stated({"level": "1"})


def test_members_level_is_the_level_most_members_hold_ties_going_lower():
    assert members_level({"4a": 2, "4c": 2}) == "4c"
    assert members_level({"4b": 3, "5a": 1}) == "4b"
    assert members_level({"reagent": 4}) is None
    assert members_level({}) is None
    assert LEVELS.index("4c") > LEVELS.index("4b")


def test_the_reads_serve_the_lines_and_the_contracts_columns():
    one = row()
    record = level_of(one)
    provenance = one["provenance"]
    assert level_lines(provenance) == {
        "level_evidence": record["evidence"],
        "level_lift": record["lift"],
    }
    assert contract_columns(provenance) == {
        "ion_only_why": None,
        "fact_kind": None,
        "fact_family": None,
    }
    fields = level_fields(one[LEVEL_COLUMN], provenance)
    assert fields["level"] == scale.LEVEL_4B
    assert level_fields("4d", provenance)["level"] is None
    assert level_fields("reagent", {})["level"] == "reagent"


def test_missing_facts_reads_nothing_off_a_sample_not_assessed():
    run = run_facts(
        [],
        notation_by_id=NOTATIONS,
        measurement_model=model(instrument_class={"class": "tof", "assessed": False}),
        profile_name="NO3",
    )
    assert missing_facts({"provenance": {}}, run) == []
    pair = sample_pair(row(), run)
    assert pair.not_assessed
