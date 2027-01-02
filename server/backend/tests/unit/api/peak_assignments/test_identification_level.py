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
from types import SimpleNamespace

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
from mascope_backend.api.new.peak_assignments.known_species import (
    Species,
    listed_species_row,
)
from mascope_backend.api.new.peak_assignments.level_competitors import (
    record_level_space,
)
from mascope_backend.api.new.peak_assignments.level_inputs import (
    amine_calls,
    missing_facts,
    run_facts,
    sample_pair,
)
from mascope_backend.api.new.peak_assignments.split_facts import record_splits
from mascope_tools.composition import amine_gate, profiles
from mascope_tools.composition.level_space import _ion_of, counts_of
from mascope_tools.composition.utils import parse_ionization


NOTATIONS = {
    "im-no3": "[M+NO3]-",
    "im-br": "[M+Br]-",
    "im-h": "[M-H]-",
    "im-mh": "[M+H]+",
    "im-ur": "[M+CH4N2O+H]+",
}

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


#: The run's level space as its run recorded it: a chamber nitrate run's, no
#: family open.
LEVEL_SPACE = {
    "profile": "NO3",
    "context": "chamber",
    "base": "C0-40 H0-60 N0-3 O0-25 S0-2",
    "open": [],
    "shadow": [],
    "nox_skeleton": False,
    "positive": False,
    "curated_formulas": [],
}


def level_space(**changes) -> dict:
    return {**LEVEL_SPACE, **changes}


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


def level_of(one: dict, *, measurement=None, profile="NO3", space=LEVEL_SPACE) -> dict:
    apply_levels(
        [one],
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP if measurement is None else measurement,
        profile_name=profile,
        level_space=space,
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
        rows,
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP,
        level_space=LEVEL_SPACE,
        profile_name="NO3",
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
        [one],
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP,
        level_space=LEVEL_SPACE,
        profile_name="NO3",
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


def test_a_run_that_recorded_no_level_space_is_marked_for_a_rerun():
    # Its splits have no space to be judged in.
    for space in (None, {}, {"nox_skeleton": False}):
        one = row()
        summary = apply_levels(
            [one],
            notation_by_id=NOTATIONS,
            measurement_model=ORBITRAP,
            level_space=space,
            profile_name="NO3",
        )
        assert summary["needs_rerun"] is True
        assert summary["missing_facts"] == {"level_space": 1}
        assert one[LEVEL_COLUMN] is None
    # A run from before both says so of both.
    summary = apply_levels(
        [row(peak_facts={})],
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP,
        level_space=None,
        profile_name="NO3",
    )
    assert summary["missing_facts"] == {"level_space": 1, "peak_facts": 1}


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
        level_space=LEVEL_SPACE,
        profile_name="NO3",
    )
    record = child["provenance"][IDENTIFICATION_LEVEL]
    assert child[LEVEL_COLUMN] == owner[LEVEL_COLUMN] == scale.LEVEL_4B
    assert record["inherited_from"] == "r1"
    assert record["rules_version"] == LEVEL_RULES_VERSION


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
    assert "untested" not in record
    # One the enumeration could not read either names that as well.
    outside = facts()["competitors"] | {"widened": {"admitted": False}}
    record = level_of(row(peak_facts=facts(isotope_lines=lines, competitors=outside)))
    assert record["rejected_by"] == ["contradicted_own_line_a"]
    assert record["untested"] == ["outside_enumerable_space"]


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


def split_of(*readings, own="[M+NO3]-", **more) -> dict:
    """A row's split record, its readings as ``split_facts`` writes them."""
    return {
        "channel": own,
        "grid": [one["mechanism"] for one in readings],
        "readings": list(readings),
        "locked": [],
        "space": {"profile": "NO3", "context": "chamber"},
        **more,
    }


def test_a_window_isobar_keeps_the_split_open():
    # Malonic acid's nitrate cluster, and C3H5NO7 deprotonated: the same ion,
    # which the chamber's O/C window keeps out of the space.
    split = split_of(
        reading("C3H4O4", "[M+NO3]-", committed=True),
        reading(
            "C3H5NO7",
            "[M-H]-",
            outside=["O/C"],
            window="window_isobar",
            reagent="HNO3",
        ),
    )
    record = level_of(
        row(formula="C3H4O4", ion="C3H4NO7-", peak_facts=facts(split=split))
    )
    assert record["level"] == scale.LEVEL_4C
    assert "X+reagent isobar admitted over the context window" in record["split"]["how"]


def test_a_window_only_reading_is_out():
    split = copy.deepcopy(facts()["split"])
    split["readings"][1] = reading(
        "C10H2O4", "[M+Cl]-", outside=["H/C", "DBE/C"], window="window_only"
    )
    record = level_of(row(peak_facts=facts(split=split)))
    assert record["level"] == scale.LEVEL_4B
    assert "pinned only by the context window" in record["split"]["how"]


#: A bromide run's level space: its reagent's own halogen is always open.
BROMIDE_SPACE = level_space(profile="BR", open=["Br"], shadow=["Br"])


def bromide(formula, covalent, *, fails="element_space") -> dict:
    """X seen as its bromide cluster, with X + HBr deprotonated, the same ion,
    as the split recorded it: the search grid holds no bromine."""
    split = split_of(
        reading(formula, "[M+Br]-", committed=True),
        reading(covalent, "[M-H]-", plausible=False, fails=fails),
        own="[M+Br]-",
    )
    return row(formula=formula, mechanism="im-br", peak_facts=facts(split=split))


def test_a_bromide_cluster_is_open_where_x_plus_hbr_is_a_molecule():
    # The split is asked in the level's space, where the reagent's bromine is
    # open, not in the search grid that recorded it.
    one = bromide("C10H16O4", "C10H17BrO4")
    record = level_of(one, profile="BR", space=BROMIDE_SPACE)
    assert record["level"] == scale.LEVEL_4C
    assert record["ion_only_why"] == (
        "split open: 2 decompositions: C10H16O4 [M+Br]-; C10H17BrO4 [M-H]-"
    )
    # A saturated X has no X + HBr: two hydrogens too many.
    one = bromide("C10H22O4", "C10H23BrO4", fails="dbe_negative")
    record = level_of(one, profile="BR", space=BROMIDE_SPACE)
    assert record["level"] == scale.LEVEL_4B
    # With bromine shut, as on a nitrate run, the covalent reading is none.
    record = level_of(bromide("C10H16O4", "C10H17BrO4"))
    assert record["level"] == scale.LEVEL_4B


def alone(formula, ion, **entry) -> dict:
    """A nitrate cluster with no other decomposition, its neutral refused by
    the search grid's elements."""
    split = split_of(
        reading(
            formula,
            "[M+NO3]-",
            committed=True,
            plausible=False,
            fails="element_space",
            **entry,
        )
    )
    return row(formula=formula, ion=ion, peak_facts=facts(split=split))


def test_a_neutral_of_an_open_family_or_of_a_list_can_be_pinned():
    chloro = ("C10H15ClO4", "C10H15ClNO7-")
    record = level_of(alone(*chloro))
    assert record["level"] == scale.LEVEL_4C
    assert record["split"]["how"].startswith(
        "committed neutral not plausible (element_space)"
    )
    opened = level_space(open=["Cl"], shadow=["Cl"])
    assert level_of(alone(*chloro), space=opened)["level"] == scale.LEVEL_4B
    # A listed formula is in the space whatever it carries.
    listed = level_space(curated_formulas=["C10H15ClO4"])
    assert level_of(alone(*chloro), space=listed)["level"] == scale.LEVEL_4B


def test_a_neutral_only_the_shadow_admits_is_judged_in_the_shadow():
    # Enough files opened chlorine and none proved it: the level space does
    # not hold it, the shadow does, and there the covalent reading counts.
    shadow = level_space(shadow=["Cl"])
    record = level_of(alone("C10H15ClO4", "C10H15ClNO7-"), space=shadow)
    assert record["level"] == scale.LEVEL_4B
    split = split_of(
        reading(
            "C10H15ClO4",
            "[M+NO3]-",
            committed=True,
            plausible=False,
            fails="element_space",
        ),
        reading("C10H16ClNO7", "[M-H]-", plausible=False, fails="element_space"),
    )
    two = row(formula="C10H15ClO4", ion="C10H15ClNO7-", peak_facts=facts(split=split))
    assert level_of(two, space=shadow)["level"] == scale.LEVEL_4C


def test_a_committed_neutral_outside_the_windows_leaves_its_split_open():
    # Phthalic acid, too unsaturated for the chamber's windows: no space
    # admits it, and the one widened to count its competitors is not the one
    # its split is asked in.
    split = split_of(reading("C8H6O4", "[M+NO3]-", committed=True))
    one = row(formula="C8H6O4", ion="C8H6NO7-", peak_facts=facts(split=split))
    record = level_of(one)
    assert record["level"] == scale.LEVEL_4C
    assert record["split"]["how"] == (
        "committed neutral not plausible (outside the context's H/C, DBE/C); "
        "0 plausible"
    )
    # Its other readings are asked in the widest space the run has open.
    split["readings"].append(
        reading("C10H16ClNO7", "[M+Cl]-", plausible=False, fails="element_space")
    )
    one = row(formula="C8H6O4", ion="C8H6NO7-", peak_facts=facts(split=split))
    how = level_of(one, space=level_space(shadow=["Cl"]))["split"]["how"]
    assert how.endswith("1 plausible: C10H16ClNO7 [M+Cl]-")


def test_a_count_tests_failure_stands_in_every_space():
    # A Senior cap is the neutral's own: the level's space does not ask again.
    one = alone("C10H15ClO4", "C10H15ClNO7-")
    entry = one["provenance"]["peak_facts"]["split"]["readings"][0]
    entry["fails"] = "senior_cap"
    opened = level_space(open=["Cl"], shadow=["Cl"])
    record = level_of(one, space=opened)
    assert record["level"] == scale.LEVEL_4C
    assert "(senior_cap)" in record["split"]["how"]


#: What Stage A writes on a row whose neutral a reference list names, which
#: the chemistry setters spare.
LISTED = [{"name": "a listed compound"}]


def test_a_listed_radicals_split_is_open():
    # HO2 on a nitrate source: its list names it, so its ion is counted, and
    # no closed-shell neutral is left to pin.
    split = split_of(
        reading(
            "HO2", "[M+NO3]-", committed=True, plausible=False, fails="odd_electron"
        )
    )
    radical = row(
        formula="HO2",
        ion="HNO5-",
        peak_facts=facts(split=split),
        reference_identities=LISTED,
    )
    listed = level_space(curated_formulas=["HO2"])
    record = level_of(radical, space=listed)
    assert record["level"] == scale.LEVEL_4C
    assert record["split"]["how"] == (
        "committed neutral not plausible (odd_electron); 0 plausible"
    )


def recorded(formula, mechanism, reagent, context, *, listed=(), **changes):
    """A row with its competitors and its split as its run's own stages
    record them off it, and the run's level space."""
    chosen = profiles.get_chemistry_context(context)
    resolved = SimpleNamespace(
        profile=reagent,
        context=chosen,
        element_ranges=profiles.resolve_element_ranges(reagent, chosen),
        nox_skeleton=False,
    )
    ion, mz = _ion_of(counts_of(formula), parse_ionization(NOTATIONS[mechanism]))
    top = {k: changes.pop(k) for k in ("source", "alternatives") if k in changes}
    one = row(formula=formula, mechanism=mechanism, ion=ion, **changes) | {
        "sample_peak_id": "p1",
        "sample_peak_mz": mz,
        "sample_peak_intensity": 1000.0,
        **top,
    }
    space = record_level_space(
        [one],
        notation_by_id=NOTATIONS,
        resolved=resolved,
        window=ORBITRAP["calibrated_window"],
        listed_formulas=listed,
    )
    record_splits([one], notation_by_id=NOTATIONS, resolved=resolved)
    return one, space


@pytest.mark.parametrize(
    "formula, source, listed",
    [
        # HO2, which a bromide source's list names.
        ("HO2", "database", ("HO2",)),
        # A peroxy radical the target library names, and one it names that the
        # search found, through a channel the library does not read it through.
        ("C10H17O5", "database", ("C10H17O5",)),
        ("C10H17O5", "untargeted", ("C10H17O5",)),
    ],
)
def test_a_named_radicals_row_reads_4c_and_5a_under_the_bar(formula, source, listed):
    named = {"reference_identities": LISTED} if formula == "HO2" else {}

    def read(evidence: float) -> dict:
        one, space = recorded(
            formula,
            "im-br",
            profiles.BR,
            "ambient-air",
            listed=listed,
            evidence=evidence,
            source=source,
            **named,
        )
        fact = one["provenance"]["peak_facts"]["competitors"]
        assert fact["space"] == "level" and "widened" not in fact
        return level_of(one, profile="BR", space=space)

    record = read(0.97)
    assert record["level"] == scale.LEVEL_4C and "untested" not in record
    assert record["split"]["how"].startswith(
        "committed neutral not plausible (odd_electron)"
    )
    weak = read(0.65)
    assert weak["level"] == scale.LEVEL_5A
    assert weak["ceilings"] == ["low_confidence"]


@pytest.mark.parametrize(
    "source, level, ceilings",
    [
        # Decision MAS-1987: 5a at most, however high its evidence.
        ("untargeted", scale.LEVEL_5A, ["searched_radical"]),
        # A person named it: a row no stage made, its ion at best.
        ("manual", scale.LEVEL_4C, None),
    ],
)
def test_a_radical_no_list_names_reads_5a_from_the_search(source, level, ceilings):
    one, space = recorded(
        "C10H17O5",
        "im-br",
        profiles.BR,
        "ambient-air",
        listed=("HO2",),
        evidence=0.97,
        source=source,
    )
    record = level_of(one, profile="BR", space=space)
    assert (record["level"], record.get("ceilings")) == (level, ceilings)


def test_a_radical_no_list_names_is_still_asked_the_other_rules():
    # HO2 from the formula search: carbon-free, off every list.
    one, space = recorded("HO2", "im-br", profiles.BR, "ambient-air", evidence=0.97)
    record = level_of(one, profile="BR", space=space)
    assert record["level"] == scale.LEVEL_5B
    assert record["rejected_by"] == ["chemistry_rule"]


@pytest.mark.parametrize("held", [False, True])
def test_a_stored_radical_alternative_is_no_competitor_left(held):
    # mascope#3751: a glucose row of a list, beside C6H13O5 through [M+NH4]+ or
    # as it is, which the rival set leaves out, or holds at a tied fit.
    radical = {
        "ion_formula": "C6H14O5+",
        "fit_score": 0.89 if held else 0.6,
        "mz_error_ppm": 0.2,
    }
    one, space = recorded(
        "C6H12O6",
        "im-mh",
        profiles.UR,
        "uronium",
        source="database",
        alternatives=[
            {"assigned_formula": "C6H13O5", "isotope_label": "M0", **radical}
        ],
        grid_rivals={},
        rival_set={
            "fit_score": 0.9,
            "rivals": [{"formula": "C6H13O5", **radical}] if held else [],
        },
    )
    fact = one["provenance"]["peak_facts"]["competitors"]
    assert fact["alternatives_measured"] is True
    assert fact["competitors"] == []
    assert [entry["why"] for entry in fact["not_counted"]] == (
        ["outside_space"] if held else []
    )
    assert level_of(one, profile="UR", space=space)["level"] == scale.LEVEL_4B


def test_a_listed_formula_is_not_asked_the_oxygen_cap():
    # Over 2 O per C, N, S or P and 4: the contract asks a listed one nothing.
    def over_the_cap() -> dict:
        split = split_of(
            reading(
                "CH2O7", "[M+NO3]-", committed=True, plausible=False, fails="oxygen_cap"
            )
        )
        return row(
            formula="CH2O7",
            ion="CH2NO10-",
            peak_facts=facts(split=split),
            reference_identities=LISTED,
        )

    record = level_of(over_the_cap())
    assert "(oxygen_cap)" in record["split"]["how"]
    listed = level_of(over_the_cap(), space=level_space(curated_formulas=["CH2O7"]))
    assert listed["split"]["pinned"] is True


def own_line(**changes) -> dict:
    return {
        "elements": {"Cl": 1},
        "option": "own_line_open",
        "opened": True,
        "lines": {"Cl": {"line": "37Cl", "count": 1, "verified_to": 1}},
        **changes,
    }


def protonated_chloro(opening: dict) -> dict:
    """A chlorinated neutral protonated on a run whose space holds no
    chlorine, with what its own 37Cl line said (``own_line_open``)."""
    split = split_of(
        reading(
            "C10H15ClO4",
            "[M+H]+",
            committed=True,
            plausible=False,
            fails="element_space",
        ),
        own="[M+H]+",
    )
    return row(
        formula="C10H15ClO4",
        ion="C10H16ClO4+",
        mechanism="im-mh",
        peak_facts=facts(split=split, own_line_open=opening),
    )


def test_a_halogen_its_own_line_opens_is_in_its_splits_space():
    record = level_of(protonated_chloro(own_line()), profile="UR")
    assert record["level"] == scale.LEVEL_4B
    assert record["split"]["how"] == (
        "only decomposition [element opened by its own line: Cl1 (own 37Cl line "
        "in band)]"
    )
    unverified = own_line(
        elements={"Cl": 2},
        lines={"Cl": {"line": "37Cl", "unverified": "37Cl2 not testable"}},
    )
    record = level_of(protonated_chloro(unverified), profile="UR")
    assert "Cl2 (own 37Cl line in band, 37Cl2 not testable)" in record["split"]["how"]
    shut = {
        "elements": {"Cl": 1},
        "option": "own_line_open",
        "opened": False,
        "closed": "Cl: own 37Cl line not in band",
    }
    record = level_of(protonated_chloro(shut), profile="UR")
    assert record["level"] == scale.LEVEL_4C
    assert record["split"]["how"].endswith("[own line: Cl: own 37Cl line not in band]")


def test_a_locked_side_channel_that_would_open_the_split_is_disclosed():
    split = copy.deepcopy(facts()["split"])
    split["locked"] = [
        reading("C9H15NO5", "[M+HCOO]-"),
        # Outside the level's windows: it would open nothing.
        reading("C8H6O4", "[M+HCO3]-", outside=["H/C", "DBE/C"]),
    ]
    how = level_of(row(peak_facts=facts(split=split)))["split"]["how"]
    assert how == (
        "only decomposition; side channels locked (they would open it: "
        "C9H15NO5 [M+HCOO]-)"
    )


def test_a_urea_cluster_is_open_to_x_plus_urea_outside_the_windows():
    # Oxalic acid's urea cluster, and C3H6N2O5 protonated, past uronium's O/C
    # and N/C windows: the isobar rule of a positive run.
    split = split_of(
        reading("C2H2O4", "[M+CH4N2O+H]+", committed=True),
        reading("C3H6N2O5", "[M+H]+", outside=["O/C", "N/C"]),
        own="[M+CH4N2O+H]+",
    )
    one = row(
        formula="C2H2O4",
        ion="C3H7N2O5+",
        mechanism="im-ur",
        peak_facts=facts(split=split),
    )
    record = level_of(
        one, profile="UR", space=level_space(context="uronium", positive=True)
    )
    assert record["level"] == scale.LEVEL_4C
    assert "C3H6N2O5 [M+H]+ (X+urea)" in record["split"]["how"]


def test_the_runs_skeleton_reading_spares_an_organonitrate():
    # Nitroglycerin's oxygen is its three nitrates': three to a carbon, and
    # one on the skeleton the run's level space reads.
    split = split_of(reading("C3H5N3O9", "[M+NO3]-", committed=True))

    def nitrate() -> dict:
        return row(formula="C3H5N3O9", ion="C3H5N4O12-", peak_facts=facts(split=split))

    assert level_of(nitrate())["level"] == scale.LEVEL_5B
    read = level_of(nitrate(), space=level_space(nox_skeleton=True))
    assert read["level"] == scale.LEVEL_4B


def test_an_ion_only_channel_reads_4c():
    split = copy.deepcopy(facts()["split"])
    split["ion_only"] = True
    split["readings"] = []
    one = row(mechanism="im-e", peak_facts=facts(split=split))
    apply_levels(
        [one],
        notation_by_id={**NOTATIONS, "im-e": "[M]-."},
        measurement_model=ORBITRAP,
        level_space=LEVEL_SPACE,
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
        level_space=LEVEL_SPACE,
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


#: A row's CF2 ladder as its run recorded it: one that lifts its fluorine and
#: is not full, a full one, and one its own 13C line refutes.
PARTIAL = {"members": [], "lifts": True, "full": False, "refuted_by": None}
FULL = {"members": [], "lifts": True, "full": True, "refuted_by": None}
REFUTED = {
    "members": [],
    "lifts": False,
    "full": False,
    "refuted_by": {"by": "13c_line", "carbons_read": 9},
}


def fluorinated(formula, ladder=None, *, lines=(), confirmed_by=()) -> dict:
    """A deprotonated fluorine neutral's level in a space that holds fluorine,
    its split pinned: its count, its ladder and its own lines in band as
    recorded."""
    fluorines = counts_of(formula)["F"]
    tests = copy.deepcopy(facts()["isotope_lines"])
    tests["source"]["matched"]["lines"] = list(lines)
    recorded_facts = facts(
        split=split_of(reading(formula, "[M-H]-", committed=True), own="[M-H]-"),
        isotope_lines=tests,
        fluorine={
            "f": fluorines,
            "confirmed_by": list(confirmed_by),
            "unconfirmed": fluorines >= 4 and not confirmed_by,
        },
        **({} if ladder is None else {"cf2_ladder": ladder}),
    )
    ion = _ion_of(counts_of(formula), parse_ionization("[M-H]-"))[0]
    return level_of(
        row(formula=formula, mechanism="im-h", ion=ion, peak_facts=recorded_facts),
        space=level_space(open=["F", "S"], shadow=["F", "S"]),
    )


#: With hydrogens to spare, and with the one a hydroxy acid's ion loses.
@pytest.mark.parametrize("formula", ["C6H8F4O2", "C4HF7O3"])
@pytest.mark.parametrize(
    ("ladder", "level"),
    [
        (None, scale.LEVEL_5A),
        (PARTIAL, scale.LEVEL_5A),
        (FULL, scale.LEVEL_4B),
        (REFUTED, scale.LEVEL_5B),
    ],
)
def test_four_fluorines_or_more_are_in_doubt_until_a_full_ladder(
    formula, ladder, level
):
    record = fluorinated(formula, ladder)
    assert record["level"] == level
    held = ["fluorine_ladder_incomplete"] if level == scale.LEVEL_5A else []
    assert (record.get("ceilings") or []) == held
    if level == scale.LEVEL_5B:
        assert record["rejected_by"] == ["chemistry_rule"]
        assert "refuted fluorine ladder" in record["evidence"]


@pytest.mark.parametrize("ladder", [None, PARTIAL, FULL, REFUTED])
def test_a_perfluoro_acids_fluorine_is_never_in_doubt(ladder):
    # Peaky's ``cleanup._is_pfca``: a known series. Its ladder neither holds
    # nor rejects it.
    assert fluorinated("C4HF7O2", ladder)["level"] == scale.LEVEL_4B


@pytest.mark.parametrize(
    ("ladder", "lines", "level"),
    [
        # Under four fluorines no count is refused, so nothing rejects it ...
        (None, (), scale.LEVEL_4B),
        (REFUTED, (), scale.LEVEL_4B),
        (FULL, (), scale.LEVEL_4B),
        # ... and a ladder that is not full holds it, but for a line of its own.
        (PARTIAL, (), scale.LEVEL_5A),
        (PARTIAL, ("13C",), scale.LEVEL_4B),
    ],
)
def test_a_partly_fluorinated_neutral_is_held_without_a_line_of_its_own(
    ladder, lines, level
):
    assert fluorinated("C6H10F2O2", ladder, lines=lines)["level"] == level


def test_a_neutral_with_one_hydrogen_is_not_partly_fluorinated():
    assert fluorinated("C2HF3O3", PARTIAL)["level"] == scale.LEVEL_4B


@pytest.mark.parametrize("ladder", [None, PARTIAL, REFUTED])
def test_a_heavy_line_that_confirms_the_count_leaves_nothing_in_doubt(ladder):
    record = fluorinated("C6H8F4O2S", ladder, confirmed_by=["34S"])
    assert record["level"] == scale.LEVEL_4B


def test_a_ladder_of_the_adducts_fluorine_says_nothing_of_the_neutral():
    # The ladder is read on the ion: a neutral with no fluorine has no count.
    record = level_of(row(peak_facts=facts(cf2_ladder=PARTIAL)))
    assert record["level"] == scale.LEVEL_4B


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
        rows,
        notation_by_id=NOTATIONS,
        measurement_model=ORBITRAP,
        level_space=LEVEL_SPACE,
        profile_name="NO3",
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


def test_silicon_keeps_and_pins():
    si = copy.deepcopy(AMINE)
    si["readings"][0]["si"] = True
    assert amine_calls(si, frozenset())[0].pins


@pytest.mark.parametrize(
    ("by", "in_grid", "outside_grid"),
    [
        ("reference_list", False, True),
        ("target_library", False, True),
        ("hand", True, True),
        (None, False, False),
    ],
)
def test_a_listed_y_is_protected_only_where_the_grid_cannot_make_it(
    by, in_grid, outside_grid
):
    # The contract protects what its list pass alone committed: a listed Y
    # the search grid makes is the grid's, and its NH4 reading stays open. A
    # person's row stands wherever it is.
    guarded = copy.deepcopy(AMINE)
    named = {"by": by, "mechanism": "[M+H]+"}
    guarded["readings"][0]["protected"] = [named] if by else []
    present = frozenset({("C6H10O3", "[M+H]+")})

    def call(**entry):
        y = reading("C6H10O3", "[M+NH4]+", committed=True, **entry)
        [found] = amine_calls(guarded, present, split={"readings": [y]})
        assert found.kept
        return found

    assert call().pins is in_grid
    assert call(plausible=False, fails="element_space").pins is outside_grid
    # Another test's failure is no grid's refusal.
    assert call(plausible=False, fails="senior_cap").pins is in_grid


def test_an_impossible_amine_keeps_the_nh4_reading_pinned():
    impossible = copy.deepcopy(AMINE)
    impossible["readings"][0]["class"] = "weak"
    impossible["readings"][0]["amine"] = {"formula": "X", "possible": False}
    [call] = amine_calls(impossible, frozenset())
    assert call.kept and call.pins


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
        level_space=LEVEL_SPACE,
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
        level_space=LEVEL_SPACE,
        profile_name="UR",
    )
    record = one["provenance"][IDENTIFICATION_LEVEL]
    assert record["level"] == scale.LEVEL_4C
    assert "contested" in record["ion_only_why"]


# --- the amine gate on a batch: Y's NH4 trace against its parents' -------------------

# Heights over fourteen two-hour bins: a parent too steady to be shaped, a shaped
# one, an ion that follows neither (r 0.07 and -0.07), and one that follows both a
# little (r 0.36 and 0.35).
STEADY = (10, 11, 9, 12, 10, 8, 11, 9, 10, 12, 9, 11, 8, 10)
SHAPED = (3, 5, 2, 8, 4, 9, 6, 7, 3, 5, 8, 2, 6, 4)
APART = (6, 3, 4, 5, 3, 4, 7, 6, 7, 5, 8, 8, 5, 6)
LOOSELY = (6, 5, 3, 7, 3, 8, 6, 5, 4, 8, 5, 7, 4, 6)

# One O on eight C: no default keeps such a Y, so its trace alone does.
WEAK = {"class": "weak", "carbon": 8, "oxygen": 1}


def batch_call(nh4, *, h=None, urea=None, present=False, **y):
    """The gate's call on Y from the record a batch peak keeps of its traces:
    Y's own, its protonated ion's (``h``) and its urea cluster's."""

    def binned(values):
        return None if values is None else dict(enumerate(values))

    record = copy.deepcopy(AMINE)
    record["readings"][0].update(y)
    tracked = amine_gate.tracking(
        binned(nh4),
        {amine_gate.PROTONATED: binned(h), amine_gate.UREA_CLUSTER: binned(urea)},
    )
    committed = frozenset({("C6H10O3", "[M+H]+")} if present else ())
    [call] = amine_calls(record, committed, tracking={"C6H10O3": tracked})
    return call


@pytest.mark.parametrize(
    "traces",
    [
        {"nh4": SHAPED, "h": SHAPED},
        {"nh4": STEADY, "h": STEADY},
        {"nh4": STEADY, "h": STEADY, "urea": SHAPED},
        {"nh4": SHAPED, "h": STEADY, "urea": SHAPED},
    ],
)
def test_on_a_batch_tracking_either_parent_keeps_the_reading_as_a_tag(traces):
    # A steady parent's too: a high r is no noise, whatever the parent's shape.
    call = batch_call(**traces, **WEAK)
    assert call.kept and call.tracks and not call.pins
    assert "tracks its own [M+H]+/urea parent, r 1.00 over 14 2-h bins" in call.how


@pytest.mark.parametrize("parents", [{"h": SHAPED}, {"h": STEADY, "urea": SHAPED}])
def test_on_a_batch_a_trace_apart_from_a_shaped_parent_refutes_the_reading(parents):
    # Also where the steady parent's r is the higher of the two.
    weak = batch_call(APART, **parents, **WEAK)
    assert not weak.kept and "independent time trace" in weak.how
    multifunctional = batch_call(APART, **parents)
    assert multifunctional.kept and not multifunctional.tracks
    assert "by default (independent time trace" in multifunctional.how


@pytest.mark.parametrize("parents", [{"h": SHAPED}, {"h": STEADY}])
def test_on_a_batch_a_trace_that_half_follows_its_parent_settles_nothing(parents):
    # No row commits Y under a parent, but the parent's ion is there: the
    # multifunctional default stands.
    call = batch_call(LOOSELY, **parents)
    assert call.kept and not call.tracks and "only weak tracking" in call.how
    assert not batch_call(LOOSELY, **parents, **WEAK).kept


def test_on_a_batch_a_trace_apart_from_steady_parents_leaves_it_to_presence():
    # Two steady traces correlate at noise level, so a low r refutes nothing.
    there = batch_call(APART, h=STEADY, present=True)
    assert there.kept and "parent flat, adduct unconfirmable" in there.how
    gone = batch_call(APART, h=STEADY)
    assert not gone.kept and gone.how == "parent channels absent"


@pytest.mark.parametrize(
    ("y", "tells"),
    [
        ({"class": "weak", "carbon": 7, "oxygen": 1}, True),
        ({"class": "weak", "carbon": 6, "oxygen": 1}, False),
        ({"class": "weak", "carbon": 12, "oxygen": 0}, False),
        ({"class": "multifunctional", "carbon": 6, "oxygen": 2}, True),
    ],
)
def test_on_a_batch_a_small_or_oxygen_free_ys_trace_is_no_tag(y, tells):
    # The amine made of it in the source would follow the parent too.
    call = batch_call(SHAPED, h=SHAPED, **y)
    assert call.kept and not call.pins
    assert call.tracks is tells
    assert ("as the amine C6H13NO3 [M+H]+ would too" in call.how) is not tells


@pytest.mark.parametrize(
    ("judged", "level"),
    [
        ({}, scale.LEVEL_4C),
        ({"plausible": False, "fails": "element_space"}, scale.LEVEL_4B),
    ],
)
def test_a_uronium_rows_listed_y_reads_its_own_splits_grid(judged, level):
    listed = copy.deepcopy(AMINE)
    listed["readings"][0]["protected"] = [{"by": "reference_list"}]
    split = split_of(
        reading("C6H10O3", "[M+NH4]+", committed=True, **judged), own="[M+NH4]+"
    )
    one = row(
        formula="C6H10O3",
        mechanism="im-nh4",
        ion="C6H14NO3+",
        peak_facts=facts(split=split, amine=listed),
    )
    parent = row("r2", formula="C6H10O3", mechanism="im-mh", ion="C6H11O3+")
    apply_levels(
        [one, parent],
        notation_by_id={**NOTATIONS, "im-mh": "[M+H]+", "im-nh4": "[M+NH4]+"},
        measurement_model=ORBITRAP,
        level_space=level_space(curated_formulas=["C6H10O3"]),
        profile_name="UR",
    )
    assert one["provenance"][IDENTIFICATION_LEVEL]["level"] == level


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


@pytest.mark.parametrize(
    "run_read, level",
    [
        # The run read the compound itself: the batch lifted its tier alone.
        ({"tier": "below_assignability"}, scale.LEVEL_4B),
        # It read another formula, or none: the batch wrote the compound.
        ({"assigned_formula": "C9H12O5"}, scale.LEVEL_5A),
        ({"role": "unassigned", "assigned_formula": None}, scale.LEVEL_5A),
    ],
)
def test_a_row_a_batch_only_lifted_keeps_its_runs_level(run_read, level):
    compound = Species(
        kind="listed",
        ion_formula="C10H16NO7-",
        formula="C10H16O4",
        ionization_mechanism_id="im-no3",
    )
    one = {**row(), "sample_peak_mz": 262.0, **run_read}
    one.update(listed_species_row(one, {}, compound, {"batch_peak_id": "T"}))
    assert one["tier"] == "candidate"
    assert level_of(one)["level"] == level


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
        level_space=None,
    )
    assert missing_facts({"provenance": {}}, run) == []
    pair = sample_pair(row(), run)
    assert pair.not_assessed
