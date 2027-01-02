"""Peaky's level rules, one case per rule of the level map (MAS-1634).

``level_rules.decide`` derives each letter from a pair's facts in the
contract's order (peaky's ``docs/EVIDENCE_LEVELS.md`` at ``v0.11.0b1``): the
buckets, step 0's 5b and the 5a ceilings, step 1's competitors, step 2's
split, and the rungs above it, 2c, 3c, 4a and 4b. Each test builds the facts
one rule reads and nothing else.
"""

from __future__ import annotations

import importlib.util
from dataclasses import replace
from pathlib import Path

import pytest

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.identification_level import (
    engine_stated,
    hand_level,
)
from mascope_backend.api.new.peak_assignments.level_rules import (
    AmineCall,
    Competitor,
    Options,
    PairFacts,
    Reading,
    Universe,
    Veto,
    decide,
    decide_source,
    pin,
    reagent_identity,
    setters_of,
)
from mascope_tools.composition.heuristic_filter import polyhalide_cluster


OWN = Reading("C10H16O4", "[M+NO3]-", committed=True)


def pair(**changes) -> PairFacts:
    """An Orbitrap pair whose ion is unique and whose split is pinned by its
    one decomposition, with no positive fact: 4b, unless a test changes it."""
    base = PairFacts(
        neutral="C10H16O4",
        adduct="[M+NO3]-",
        ion="C10H16NO7",
        polarity="negative",
        readings=(OWN,),
        plausibility=0.8,
    )
    return replace(base, **changes)


# --- the buckets and no level -------------------------------------------------------


def test_a_source_not_assessed_reads_na_and_its_claim():
    level = decide(pair(not_assessed="a TOF file"))
    assert level.level == scale.NOT_ASSESSED
    assert level.claim == scale.CLAIM_NOT_ASSESSED


def test_a_source_with_no_calibrated_window_states_no_level():
    level = decide(pair(no_window="the sample is not calibrated"))
    assert level.level is None
    assert level.claim == scale.CLAIM_TENTATIVE


@pytest.mark.parametrize(
    "neutral, adduct, polarity, identity",
    [
        ("HNO3", "[M+NO3]-", "negative", "HNO3"),
        ("H3NO4", "[M+NO3]-", "negative", "HNO3 + H2O"),
        ("HBr", "[M-H]-", "negative", "HBr"),
        ("H2O", "[M+NO3]-", "negative", "H2O"),
        ("CH4N2O", "[M+H]+", "positive", "urea"),
        ("CH6N2O2", "[M+CH4N2O+H]+", "positive", "urea + H2O"),
    ],
)
def test_a_neutral_made_of_the_reagents_molecules_is_the_reagent_bucket(
    neutral, adduct, polarity, identity
):
    assert reagent_identity(neutral, adduct, polarity) == identity
    level = decide(pair(neutral=neutral, adduct=adduct, polarity=polarity))
    assert level.level == scale.REAGENT
    assert level.claim == scale.CLAIM_REAGENT


@pytest.mark.parametrize(
    "neutral, adduct",
    [
        # Water alone is a reagent neutral only on a cluster channel.
        ("H2O", "[M-H]-"),
        # A reagent molecule on a channel that is no reagent channel.
        ("HNO3", "[M+CO3]-"),
        # Carbon is no nitrate reagent's.
        ("CH2O2", "[M+NO3]-"),
    ],
)
def test_no_reagent_bucket_off_the_reagents_molecules_or_channels(neutral, adduct):
    assert reagent_identity(neutral, adduct, "negative") == ""


# --- step 0: 5b -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "check, token",
    [
        ("C", "contradicted_carbon_count"),
        ("REQ", "contradicted_required_line_absent"),
        ("HIGH", "contradicted_line_too_high"),
        ("SAT", "contradicted_isotopologue_of_other"),
        ("WD", "contradicted_isotopologue_of_other"),
        ("K", "contradicted_label_twin"),
    ],
)
def test_a_batch_veto_rejects_the_pair(check, token):
    level = decide(pair(vetoes=(Veto(check, "the note"),)))
    assert level.level == scale.LEVEL_5B
    assert level.rejected_by == (token,)


@pytest.mark.parametrize("test", ["a", "b", "c"])
def test_the_reading_contradicted_by_its_own_lines_is_5b(test):
    level = decide(pair(contradicted=((test, "its 13C line absent"),)))
    assert level.level == scale.LEVEL_5B
    assert level.rejected_by == (f"contradicted_own_line_{test}",)


def test_each_rejection_token_once_in_peakys_order():
    # Three lines of test (a) contradict the reading: one token, with the
    # first line's note (peaky's _once). The veto, then the chemistry rule,
    # then the own lines, as peaky's why_codes_of orders them.
    level = decide(
        pair(
            plausibility=0.05,
            vetoes=(Veto("REQ", "the required 81Br line is absent"),),
            contradicted=(
                ("a", "its 13C line at a third"),
                ("a", "its 34S line absent"),
                ("b", "its 37Cl line too high"),
                ("a", "its 18O line absent"),
            ),
        )
    )
    assert level.rejected_by == (
        "contradicted_required_line_absent",
        "chemistry_rule",
        "contradicted_own_line_a",
        "contradicted_own_line_b",
    )
    assert level.rejected_note == (
        "the required 81Br line is absent",
        "plausibility floor",
        "its 13C line at a third",
        "its 37Cl line too high",
    )


@pytest.mark.parametrize(
    "changes, setter",
    [
        ({"plausibility": 0.05}, "plausibility floor"),
        ({"neutral": "C2H2O6", "ion": "C2H2NO9"}, "oxygen lattice"),
        ({"neutral": "H4N2O3", "ion": "H4N3O6"}, "carbon-free"),
        ({"neutral": "C10H16", "ion": "C10H16NO3"}, "oxygen-free cluster"),
        ({"mass_z": 6.5}, "off-calibration residual fit"),
        ({"mass_z": -7.0}, "off-calibration residual fit"),
        ({"refuted_ladder": "13c_line"}, "refuted fluorine ladder"),
    ],
)
def test_a_setter_of_implausible_chemistry_rejects_the_pair(changes, setter):
    facts = pair(**changes)
    assert setter in setters_of(facts)
    level = decide(facts)
    assert level.level == scale.LEVEL_5B
    assert "chemistry_rule" in level.rejected_by


def test_a_list_spares_the_shape_of_the_composition_and_not_the_ion():
    lattice = pair(neutral="C2H2O6", ion="C2H2NO9", exempt=True)
    assert "oxygen lattice" not in setters_of(lattice)
    cluster = pair(neutral="C10H16", ion="C10H16NO3", exempt=True)
    assert "oxygen-free cluster" in setters_of(cluster)
    off = pair(mass_z=9.0, exempt=True)
    assert "off-calibration residual fit" in setters_of(off)


def test_the_mass_z_at_six_sets_nothing():
    assert setters_of(pair(mass_z=6.0)) == []


def test_an_odd_electron_reading_is_not_rejected_for_being_a_radical():
    # NO2 on its own is a radical, and C10H15O4 an odd-electron neutral: the
    # contract's setters do not include odd_electron (decision MAS-1710).
    facts = pair(neutral="C10H15O4", ion="C10H15NO7")
    assert setters_of(facts) == []
    assert decide(facts).level != scale.LEVEL_5B


def test_a_polyhalide_cluster_sets_no_level():
    # IBr through [M+Br]- is the polyhalide anion IBr2-: the tier caps such a
    # reading, the level does not (decision MAS-1710). A list naming IBr
    # spares its carbon-free shape.
    assert polyhalide_cluster("IBr", "[M+Br]-")
    facts = pair(neutral="IBr", adduct="[M+Br]-", ion="IBr2", exempt=True)
    assert setters_of(facts) == []


def test_an_evidence_band_alone_rejects_nothing():
    # A reading under the lowconf bar in its one file: the ceiling, never a
    # 5b; no setter names it.
    level = decide(pair(lowconf=True))
    assert level.level == scale.LEVEL_5A
    assert level.ceilings == ("low_confidence",)
    assert not level.rejected_by


@pytest.mark.parametrize(
    "cause", ["nothing_enumerable", "no_counts", "outside_enumerable_space"]
)
def test_nothing_enumerable_or_testable_is_5b(cause):
    level = decide(pair(untestable=cause))
    assert level.level == scale.LEVEL_5B
    assert level.untested == (cause,)


# --- the 5a ceilings ----------------------------------------------------------------


@pytest.mark.parametrize(
    "changes, ceiling",
    [
        ({"lowconf": True}, "low_confidence"),
        ({"fluorine_unconfirmed": True}, "fluorine_ladder_incomplete"),
        ({"f_ladder_lift": True}, "fluorine_ladder_incomplete"),
        ({"instrument": "tof", "tof_off_window": True}, "off_axis_window"),
        ({"instrument": "tof", "tof_silicon": True}, "silicon_unresolved"),
    ],
)
def test_a_ceiling_holds_a_pinned_pair_at_5a(changes, ceiling):
    level = decide(pair(lines=frozenset({"C"}), **changes))
    assert level.level == scale.LEVEL_5A
    assert ceiling in level.ceilings


def test_a_pair_under_the_bar_in_every_sample_reads_at_most_5a():
    # Even with every fact a 2c would read.
    level = decide(pair(lowconf=True, lines=frozenset({"C"}), structures=1))
    assert level.level == scale.LEVEL_5A


def test_a_ceiling_holds_an_open_split_at_5a_too():
    two = (OWN, Reading("C10H17NO7", "[M-H]-"))
    level = decide(pair(readings=two, lowconf=True))
    assert level.level == scale.LEVEL_5A


#: A peroxy radical only the formula search names, through bromide: its ion
#: holds an odd electron.
SEARCHED_RADICAL = dict(
    neutral="C10H17O5",
    adduct="[M+Br]-",
    ion="C10H17BrO5-",
    readings=(
        Reading(
            "C10H17O5",
            "[M+Br]-",
            committed=True,
            plausible=False,
            fails="odd_electron",
        ),
    ),
    searched=True,
)


def test_a_radical_only_the_search_names_reads_at_most_5a():
    # Decision MAS-1987: under a list's name or a person's it keeps its 4c.
    level = decide(pair(**SEARCHED_RADICAL))
    assert level.level == scale.LEVEL_5A
    assert level.ceilings == ("searched_radical",)
    assert level.evidence.startswith("5a: a radical only the formula search names")
    assert "a reference list or the target library" in level.lift
    named = decide(pair(**{**SEARCHED_RADICAL, "searched": False}))
    assert (named.level, named.ceilings) == (scale.LEVEL_4C, ())


def test_a_radical_keeps_4c_in_an_ion_with_no_odd_electron():
    # C10H17O5 with Br2- is C10H16O5 with HBr and Br-: one closed-shell ion.
    level = decide(
        pair(**{**SEARCHED_RADICAL, "adduct": "[M+Br2]-", "ion": "C10H17Br2O5-"})
    )
    assert (level.level, level.ceilings) == (scale.LEVEL_4C, ())


def test_a_molecule_the_search_names_is_under_no_ceiling_in_a_radical_ion():
    # A molecule with Br2-, and one on its usual channel.
    for changes in ({"adduct": "[M+Br2]-", "ion": "C10H16Br2O4-"}, {}):
        level = decide(pair(searched=True, **{"ion": "C10H16NO7-", **changes}))
        assert (level.level, level.ceilings) == (scale.LEVEL_4B, ())


def test_the_radicals_ceiling_is_named_after_peakys():
    level = decide(pair(**SEARCHED_RADICAL, lowconf=True))
    assert level.ceilings == ("low_confidence", "searched_radical")
    assert level.evidence.startswith("5a: the evidence is under")
    # A competitor left is step 1's, before any ceiling.
    rival = decide(pair(**SEARCHED_RADICAL, competitors=(Competitor("a rival"),)))
    assert rival.evidence.startswith("5a: competitors left")


def test_every_ceiling_the_rules_give_is_of_the_scales_closed_list():
    assert set(scale.CEILING_TEXT) < set(scale.CEILINGS)


def test_a_ceiling_under_a_rejection_reads_5b_and_says_so():
    level = decide(pair(lowconf=True, vetoes=(Veto("REQ"),)))
    assert level.level == scale.LEVEL_5B
    assert "ceiling under 5b: low_confidence" in level.tags


def test_the_tof_ceilings_hold_on_a_tof_only():
    level = decide(pair(tof_off_window=True, tof_silicon=True))
    assert level.level == scale.LEVEL_4B


# --- step 1: the competitors --------------------------------------------------------


def test_a_competitor_left_in_the_window_is_5a():
    level = decide(pair(competitors=(Competitor("C9H12O5 [M+NO3]-"),)))
    assert level.level == scale.LEVEL_5A
    assert level.competitors_left == ("C9H12O5 [M+NO3]-",)


@pytest.mark.parametrize("test", ["a", "b", "c", "k"])
def test_a_competitor_its_lines_exclude_leaves_the_ion_established(test):
    competitor = Competitor("C9H12O5 [M+NO3]-", excluded_by=test)
    level = decide(pair(competitors=(competitor,)))
    assert level.level == scale.LEVEL_4B


def test_a_competitor_only_the_shadow_space_proposes_is_not_counted():
    competitor = Competitor("C8H8F2O3 [M+NO3]-", counted=False)
    level = decide(pair(competitors=(competitor,)))
    assert level.level == scale.LEVEL_4B
    assert level.not_counted == ("C8H8F2O3 [M+NO3]-",)


def test_the_series_exclusion_puts_out_a_testable_competitor_only():
    series = Competitor("C9H12O5 [M+NO3]-")
    line = Competitor("13C line of C9H14O4 [M+NO3]-", series_testable=False)
    out = frozenset({series.name, line.name})
    assert decide(pair(competitors=(series,)), series_out=out).level == scale.LEVEL_4B
    level = decide(pair(competitors=(series, line)), series_out=out)
    assert level.level == scale.LEVEL_5A
    assert level.competitors_left == (line.name,)


# --- step 2: the split --------------------------------------------------------------


def test_an_ion_only_channel_reads_the_ion_formula_only():
    level = decide(
        pair(adduct="[M]-.", ion_only=scale.ION_ONLY_CHANNEL, lines=frozenset({"C"}))
    )
    assert level.level == scale.LEVEL_4C
    assert level.ion_only_why.startswith("ion-only channel: [M]-.")
    assert level.claim == scale.CLAIM_ION


def test_an_acid_cluster_and_a_record_made_row_read_4c():
    acid = decide(pair(ion_only=scale.ION_ONLY_ACID_CLUSTER))
    assert acid.level == scale.LEVEL_4C
    assert acid.ion_only_why.startswith("acid cluster")
    record = decide(pair(ion_only=scale.ION_ONLY_RECORD))
    assert record.ion_only_why.startswith("record-made row")


def test_two_plausible_decompositions_leave_the_split_open():
    two = (OWN, Reading("C10H17NO7", "[M-H]-"))
    level = decide(pair(readings=two, lines=frozenset({"C"})))
    assert level.level == scale.LEVEL_4C
    assert level.ion_only_why.startswith("split open: 2 decompositions")


def test_a_committed_neutral_not_plausible_leaves_the_split_open():
    readings = (
        replace(OWN, plausible=False, fails="senior_cap"),
        Reading("C10H17NO7", "[M-H]-"),
    )
    split = pin(pair(readings=readings))
    assert not split.pinned
    assert split.how.startswith("committed neutral not plausible (senior_cap)")


def test_an_implausible_reading_does_not_open_the_split():
    readings = (OWN, Reading("C10H17NO7", "[M-H]-", plausible=False))
    assert pin(pair(readings=readings)).pinned


def test_a_reading_outside_only_the_window_is_out_and_disclosed():
    readings = (OWN, Reading("C10H17NO7", "[M-H]-", outside=("O/C",)))
    split = pin(pair(readings=readings))
    assert split.pinned
    assert "pinned only by the context window" in split.how


def test_the_x_plus_reagent_isobar_stays_live_over_the_window():
    readings = (
        OWN,
        Reading("C10H17NO7", "[M-H]-", outside=("N/C",), isobar="HNO3"),
    )
    split = pin(pair(readings=readings))
    assert not split.pinned
    assert "X+reagent isobar admitted over the context window" in split.how


def test_a_committed_reading_outside_the_windows_leaves_the_split_open():
    # The space widened to count its competitors is not the one its split is
    # asked in: the committed neutral is no plausible reading there.
    own = replace(OWN, outside=("O/C",))
    split = pin(pair(readings=(own,)))
    assert not split.pinned
    assert split.how == (
        "committed neutral not plausible (outside the context's O/C); 0 plausible"
    )
    # Another reading outside the same window joins nothing.
    both = (own, Reading("C10H17NO7", "[M-H]-", outside=("O/C",)))
    assert "0 plausible" in pin(pair(readings=both)).how


def test_a_tof_keeps_the_isobar_over_any_rule_but_a_valence_test():
    # On a TOF the HNO3 twins are readings of the split (§1.3): one the space
    # refuses stays, one that is no closed-shell molecule goes.
    refused = Reading(
        "C10H17NO7", "[M-H]-", plausible=False, isobar="HNO3", fails="element_space"
    )
    readings = (OWN, refused)
    on_tof = pin(pair(readings=readings, instrument="tof"))
    assert not on_tof.pinned
    assert "X+reagent isobar admitted over the space" in on_tof.how
    assert pin(pair(readings=readings)).pinned
    for test in ("dbe_negative", "odd_electron", "senior_cap"):
        alien = (OWN, replace(refused, fails=test))
        assert pin(pair(readings=alien, instrument="tof")).pinned


def test_the_split_says_what_the_readings_own_line_did():
    said = "element opened by its own line: Cl1 (own 37Cl line in band)"
    split = pin(pair(own_line=said))
    assert split.pinned
    assert split.how == f"only decomposition [{said}]"


def test_the_15n_label_pins_the_split():
    readings = (
        Reading("C10H16O4", "[M+^NO3]-", committed=True),
        Reading("C10H17^NO7", "[M-H]-"),
    )
    facts = pair(
        adduct="[M+^NO3]-",
        readings=readings,
        labelled=True,
        label_ion=True,
        label_channel=True,
    )
    split = pin(facts)
    assert split.pinned and split.label_pin


@pytest.mark.parametrize(
    "changes",
    [
        {"label_refused": True},
        {"label_neutral": True},
    ],
)
def test_no_label_pin_under_a_label_veto_or_on_a_labelled_neutral(changes):
    readings = (
        Reading("C10H16O4", "[M+^NO3]-", committed=True),
        Reading("C10H17^NO7", "[M-H]-"),
    )
    facts = pair(
        adduct="[M+^NO3]-",
        readings=readings,
        labelled=True,
        label_ion=True,
        label_channel=True,
        **changes,
    )
    assert not pin(facts).label_pin


def test_neither_the_label_nor_the_amine_gate_pins_a_radical():
    # A radical is no plausible neutral, so it reads 4c at most (MAS-1710).
    fails = {"plausible": False, "fails": "odd_electron"}
    labelled = pair(
        neutral="C10H15O4",
        adduct="[M+^NO3]-",
        readings=(Reading("C10H15O4", "[M+^NO3]-", committed=True, **fails),),
        labelled=True,
        label_ion=True,
        label_channel=True,
    )
    ammonium = pair(
        neutral="C6H9O3",
        adduct="[M+NH4]+",
        ion="C6H13NO3",
        polarity="positive",
        uronium=True,
        readings=(Reading("C6H9O3", "[M+NH4]+", committed=True, **fails),),
        # Its amine is a radical too, which the gate reads as impossible.
        amine=(AmineCall("C6H9O3", True, True, "amine valence-impossible"),),
    )
    for radical in (labelled, ammonium):
        level = decide(radical)
        assert level.level == scale.LEVEL_4C
        assert pin(radical).how.startswith(
            "committed neutral not plausible (odd_electron)"
        )
    # What the gate says of one it leaves open stands.
    dropped = (AmineCall("C6H9O3", False, False, "parent channels absent"),)
    assert pin(replace(ammonium, amine=dropped)).how.startswith("amine default")


def test_a_labelled_ion_on_an_unlabelled_channel_points_to_the_cluster():
    readings = (
        Reading("C10H17^NO7", "[M-H]-", committed=True),
        Reading("C10H16O4", "[M+^NO3]-"),
    )
    facts = pair(
        neutral="C10H17^NO7",
        adduct="[M-H]-",
        readings=readings,
        labelled=True,
        label_ion=True,
        label_neutral=True,
    )
    split = pin(facts)
    assert not split.pinned
    assert split.how.startswith("label points to the cluster reading")


def test_the_label_points_to_no_reading_outside_the_windows():
    facts = pair(
        neutral="C10H17^NO7",
        adduct="[M-H]-",
        readings=(
            Reading("C10H17^NO7", "[M-H]-", committed=True),
            Reading("C10H16O4", "[M+^NO3]-", outside=("O/C",)),
        ),
        labelled=True,
        label_ion=True,
        label_neutral=True,
    )
    assert pin(facts).how == (
        "the ion carries the label but no plausible cluster reading"
    )


# --- the amine gate (§6.5) -----------------------------------------------------------

NH4 = Reading("C6H10O3", "[M+NH4]+")
MH = Reading("C6H13NO3", "[M+H]+", committed=True)


def uronium(**changes) -> PairFacts:
    return pair(
        neutral="C6H13NO3",
        adduct="[M+H]+",
        ion="C6H14NO3",
        polarity="positive",
        uronium=True,
        readings=(MH, NH4),
        **changes,
    )


def test_a_committed_nh4_reading_the_gate_keeps_by_tracking_is_open():
    facts = replace(
        uronium(amine=(AmineCall("C6H10O3", True, False, "tracks", tracks=True),)),
        neutral="C6H10O3",
        adduct="[M+NH4]+",
        readings=(replace(NH4, committed=True), replace(MH, committed=False)),
    )
    level = decide(facts)
    assert level.level == scale.LEVEL_4C
    assert "NH4 adduct tracks its parent" in level.tags


def test_a_committed_nh4_reading_kept_for_its_silicon_is_pinned():
    facts = replace(
        uronium(amine=(AmineCall("C6H10O3", True, True, "Si"),)),
        neutral="C6H10O3",
        adduct="[M+NH4]+",
        readings=(replace(NH4, committed=True), replace(MH, committed=False)),
    )
    assert pin(facts).pinned


def test_a_committed_nh4_reading_the_gate_drops_is_the_amine_default():
    facts = replace(
        uronium(amine=(AmineCall("C6H10O3", False, False, "parent channels absent"),)),
        neutral="C6H10O3",
        adduct="[M+NH4]+",
        readings=(replace(NH4, committed=True), replace(MH, committed=False)),
    )
    split = pin(facts)
    assert not split.pinned and split.how.startswith("amine default")


def test_an_amine_reading_with_an_admissible_nh4_reading_is_contested():
    facts = uronium(
        amine=(AmineCall("C6H10O3", True, False, "default", admissible=True),)
    )
    split = pin(facts)
    assert not split.pinned
    assert "the committed [M+H]+ (amine) reading is contested" in split.how


def test_an_inadmissible_nh4_reading_leaves_the_set():
    facts = uronium(
        amine=(AmineCall("C6H10O3", True, False, "default", admissible=False),)
    )
    split = pin(facts)
    assert split.pinned
    assert "NH4 reading inadmissible" in split.how


def test_an_nh4_reading_outside_the_windows_contests_no_amine():
    call = AmineCall("C6H10O3", True, False, "default", admissible=True)
    facts = replace(
        uronium(amine=(call,)), readings=(MH, replace(NH4, outside=("H/C",)))
    )
    split = pin(facts)
    assert split.pinned
    assert "pinned only by the context window" in split.how


def test_an_nh4_reading_the_gate_drops_is_not_disclosed_as_a_windows():
    # The amine gate leaves it out first, whatever window it lies outside.
    call = AmineCall("C6H10O3", False, False, "parent channels absent")
    facts = replace(
        uronium(amine=(call,)), readings=(MH, replace(NH4, outside=("H/C",)))
    )
    split = pin(facts)
    assert split.pinned and "context window" not in split.how


# --- the rungs: 4a, 4b, 2c, 3c ---------------------------------------------------------


def test_a_pinned_split_with_no_positive_fact_is_4b():
    level = decide(pair())
    assert level.level == scale.LEVEL_4B
    assert level.claim == scale.CLAIM_NEUTRAL
    assert level.fact_kind == "" and level.fact_family == ""


@pytest.mark.parametrize(
    "element, kind", [("C", "13C"), ("S", "34S"), ("Cl", "37Cl"), ("O", "18O")]
)
def test_an_own_in_band_line_of_the_neutrals_element_is_4a(element, kind):
    neutral = {"C": "C10H16O4", "S": "C2H6O4S", "Cl": "C6H5ClO", "O": "C10H16O4"}
    facts = pair(neutral=neutral[element], lines=frozenset({element}))
    level = decide(facts)
    assert level.level == scale.LEVEL_4A
    assert level.fact_kind == f"ion: {kind}"
    assert level.fact_family == "ion"


def test_a_line_of_an_element_only_the_channel_brings_is_no_fact():
    # The 81Br line of a Br-free neutral's bromide cluster is the adduct's.
    level = decide(pair(adduct="[M+Br]-", lines=frozenset({"Br"})))
    assert level.level == scale.LEVEL_4B


def test_a_13c_reading_that_admits_another_count_names_the_open_kind():
    level = decide(pair(lines=frozenset({"C"}), c13_exact=False))
    assert level.fact_kind == f"ion: {scale.FACT_C13_OPEN}"


def test_rule_cs_batch_reading_is_a_13c_fact_only_where_own_lines_give_no_c():
    level = decide(pair(rule_c="rule C over 9 spectra", rule_c_exact=True))
    assert level.level == scale.LEVEL_4A
    assert level.fact_kind == "ion: 13C"
    both = decide(pair(lines=frozenset({"C"}), rule_c="rule C over 9 spectra"))
    assert "rule C" not in both.positive_fact
    assert both.fact_kind == "ion: 13C"


def test_a_route_fact_is_a_split_fact():
    level = decide(pair(route="two routes co-vary at r 0.93"))
    assert level.level == scale.LEVEL_4A
    assert level.fact_kind == "split: route"
    assert level.fact_family == "split"


def test_the_label_alone_reads_4b_under_label_alone_4b():
    readings = (Reading("C10H16O4", "[M+^NO3]-", committed=True),)
    facts = pair(
        adduct="[M+^NO3]-",
        ion="C10H16^NO7",
        readings=readings,
        labelled=True,
        label_ion=True,
        label_channel=True,
    )
    level = decide(facts)
    assert level.level == scale.LEVEL_4B
    assert any(tag.startswith("15N label alone") for tag in level.tags)
    off = decide(facts, Options(label_alone_4b=False))
    assert off.level == scale.LEVEL_4A
    assert off.fact_kind == "split: 15N label"


def test_a_reagent_o_line_is_no_other_fact_beside_the_label():
    readings = (Reading("C10H16O4", "[M+^NO3]-", committed=True),)
    facts = pair(
        adduct="[M+^NO3]-",
        ion="C10H16^NO7",
        readings=readings,
        labelled=True,
        label_ion=True,
        label_channel=True,
        lines=frozenset({"O"}),
    )
    assert decide(facts).level == scale.LEVEL_4B
    with_c = decide(replace(facts, lines=frozenset({"O", "C"})))
    assert with_c.level == scale.LEVEL_4A
    assert with_c.fact_kind == "ion: 13C, 18O | split: 15N label"
    assert with_c.fact_family == "ion|split"


def test_a_4a_whose_formula_permits_one_structure_is_2c():
    level = decide(
        pair(neutral="HNO2", ion="HN2O5", lines=frozenset({"O"}), structures=1)
    )
    assert level.level == scale.LEVEL_2C
    assert level.claim == scale.CLAIM_IDENTIFIED
    assert level.rung_base == scale.LEVEL_4A


def test_2c_builds_on_4a_only():
    assert decide(pair(structures=1)).level == scale.LEVEL_4B
    assert decide(pair(structures=2, lines=frozenset({"C"}))).level == scale.LEVEL_4A


NAMED = Universe(evaluable=True, n=1, lift=True, name="pinonic acid")


def test_one_named_compound_in_the_universe_is_3c_on_a_pinned_split():
    level = decide(pair(universe=NAMED))
    assert level.level == scale.LEVEL_3C
    assert level.rung_base == scale.LEVEL_4B
    assert level.claim == scale.CLAIM_IDENTIFIED
    on_fact = decide(pair(universe=NAMED, lines=frozenset({"C"})))
    assert on_fact.rung_base == scale.LEVEL_4A


def test_2c_ranks_above_3c():
    level = decide(pair(universe=NAMED, lines=frozenset({"C"}), structures=1))
    assert level.level == scale.LEVEL_2C


@pytest.mark.parametrize(
    "universe, why",
    [
        (
            Universe(evaluable=False, why="the reference data lacks mcm331"),
            "not evaluated: the reference data lacks mcm331",
        ),
        (Universe(evaluable=True, n=3), "3 compounds for this formula"),
        (Universe(evaluable=True, n=0), "no compound known for the formula"),
        (None, "not evaluated: the run recorded no name universe"),
    ],
)
def test_no_3c_where_the_universe_names_no_one_compound(universe, why):
    level = decide(pair(universe=universe))
    assert level.level == scale.LEVEL_4B
    assert level.rule_3c_why == why


def test_with_a_required_source_missing_no_pinned_row_reads_3c():
    # The gap rule: while MCM v3.3.1 is missing from the build no formula is
    # evaluated, however many rows the lists name.
    missing = Universe(
        evaluable=False, n=1, lift=True, name="x", why="the reference data lacks mcm331"
    )
    for facts in (
        pair(universe=missing),
        pair(universe=missing, lines=frozenset({"C"})),
    ):
        level = decide(facts)
        assert level.level != scale.LEVEL_3C
        assert level.rule_3c_why.startswith("not evaluated")


def test_a_tof_3c_needs_a_positive_fact():
    level = decide(pair(instrument="tof", universe=NAMED))
    assert level.level == scale.LEVEL_4B
    assert "3c on TOF needs a positive fact (tof_3c_base=4a)" in level.tags
    with_fact = decide(pair(instrument="tof", universe=NAMED, route="r 0.9"))
    assert with_fact.level == scale.LEVEL_3C
    as_orbitrap = decide(
        pair(instrument="tof", universe=NAMED), Options(tof_3c_base=scale.LEVEL_4B)
    )
    assert as_orbitrap.level == scale.LEVEL_3C


def test_a_member_of_a_ch2_series_reads_no_3c_by_its_name():
    # One named compound of a homologous series says which member it is, not
    # which isomer (§7.0): from four members on the name stays a candidate.
    level = decide(pair(universe=NAMED, ch2_series=4))
    assert level.level == scale.LEVEL_4B
    assert level.rule_3c_why.startswith("CH2 series member (4 members")
    assert "name candidate, not 3c (CH2 series member): pinonic acid" in level.tags
    assert decide(pair(universe=NAMED, ch2_series=3)).level == scale.LEVEL_3C
    off = Options(series_name_hold=False)
    assert decide(pair(universe=NAMED, ch2_series=4), off).level == scale.LEVEL_3C
    # The hold is the name's: the one structure of a 4a stands.
    one = pair(universe=NAMED, ch2_series=4, lines=frozenset({"C"}), structures=1)
    assert decide(one).level == scale.LEVEL_2C


def test_the_engine_states_no_3a_and_no_code_only_a_review_reaches():
    for code in ("1", "2a", "2b", "3a", "3d", "3b"):
        with pytest.raises(ValueError):
            engine_stated({"level": code})
    for code in (*scale.ENGINE_LEVELS, *scale.BUCKETS, None):
        assert engine_stated({"level": code})["level"] == code


# --- the record ---------------------------------------------------------------------


def test_the_record_carries_the_contracts_columns_and_the_rules_version():
    record = decide(pair(lines=frozenset({"C"}))).record()
    assert record["level"] == scale.LEVEL_4A
    assert record["claim"] == scale.CLAIM_NEUTRAL
    assert record["fact_kind"] == "ion: 13C"
    assert record["fact_family"] == "ion"
    assert record["ion_only_why"] == ""
    assert record["rules_version"] >= 10
    assert record["split"] == {"pinned": True, "how": "only decomposition"}


def test_fact_kinds_read_back():
    text = scale.fact_kind_text({"13C", "15N label", "18O"})
    assert text == "ion: 13C, 18O | split: 15N label"
    assert scale.fact_kinds_of(text) == {"13C", "15N label", "18O"}
    with pytest.raises(ValueError):
        scale.fact_kind_text({"a kind of nothing"})


# --- a source: the series exclusion's fixed point -----------------------------------


def test_the_series_exclusion_iterates_with_its_anchors_to_a_fixed_point():
    # B's competitor goes only when A anchors; A anchors only once its own
    # competitor goes, which C, already an anchor, puts out.
    a = pair(neutral="C9H14O4", competitors=(Competitor("a-rival"),))
    b = pair(neutral="C11H18O4", competitors=(Competitor("b-rival"),))
    c = pair(neutral="C10H16O4")

    def series(anchors):
        out = {}
        if 2 in anchors:
            out[0] = frozenset({"a-rival"})
        if 0 in anchors:
            out[1] = frozenset({"b-rival"})
        return out

    levels, record = decide_source(
        [a, b, c], two_routes=[True, True, True], series=series
    )
    assert [level.level for level in levels] == [scale.LEVEL_4B] * 3
    assert record["passes"] >= 2
    alone, _ = decide_source([a, b, c], two_routes=[True, True, True])
    assert [level.level for level in alone][:2] == [scale.LEVEL_5A, scale.LEVEL_5A]


def test_an_open_split_anchors_a_series_as_a_pinned_one_does():
    # The pass reads the routes before the pin (peaky's in-pass order).
    two = (OWN, Reading("C10H17NO7", "[M-H]-"))
    a = pair(readings=two)
    b = pair(neutral="C11H18O4", competitors=(Competitor("b-rival"),))
    c = pair(neutral="C12H20O4")

    def series(anchors):
        return {1: frozenset({"b-rival"})} if {0, 2} <= anchors else {}

    levels, _ = decide_source([a, b, c], two_routes=[True, True, True], series=series)
    assert levels[0].level == scale.LEVEL_4C
    assert levels[1].level == scale.LEVEL_4B


def test_a_pair_left_at_5a_anchors_nothing():
    a = pair(competitors=(Competitor("rival"),))
    b = pair(neutral="C11H18O4", competitors=(Competitor("b-rival"),))

    def series(anchors):
        return {1: frozenset({"b-rival"})} if 0 in anchors else {}

    levels, _ = decide_source([a, b], two_routes=[True, True], series=series)
    assert levels[1].level == scale.LEVEL_5A


def test_an_ion_only_pair_anchors_nothing():
    # Seen through two routes, but its channel reads the ion only: no anchor
    # of a series (§5.4), however its own level reads.
    a = pair(ion_only=scale.ION_ONLY_CHANNEL)
    b = pair(neutral="C11H18O4", competitors=(Competitor("b-rival"),))

    def series(anchors):
        return {1: frozenset({"b-rival"})} if 0 in anchors else {}

    levels, record = decide_source([a, b], two_routes=[True, True], series=series)
    assert levels[0].level == scale.LEVEL_4C
    assert levels[1].level == scale.LEVEL_5A
    assert 0 not in record["anchors"]


def test_the_ledgers_level_filter_takes_every_code_and_bucket():
    # A filter on 4c or NA is no 422: the vocabulary is the scale's.
    from typing import get_args

    from mascope_backend.api.new.peak_assignments.schemas_vocabulary import (
        IdentificationLevel,
    )

    assert set(get_args(IdentificationLevel)) == set(scale.LEVEL_ORDER) | set(
        scale.BUCKETS
    )


# --- what the gate card reads of a level's line -------------------------------------


def _card_metrics():
    """The gate card's metrics module (``tooling/assignment_compare``), loaded
    from the checkout: it is a script folder, not a package."""
    root = next(
        parent
        for parent in Path(__file__).resolve().parents
        if (parent / "tooling" / "assignment_compare" / "metrics.py").is_file()
    )
    path = root / "tooling" / "assignment_compare" / "metrics.py"
    spec = importlib.util.spec_from_file_location("card_metrics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: One pair for each rule that holds a level below 4, and the hold the card
#: must read off the line the rules write for it.
CARD_HOLDS = [
    (pair(competitors=(Competitor("C9H12O5 [M+NO3]-"),)), "competitors"),
    (pair(lowconf=True), "lowconf"),
    (pair(fluorine_unconfirmed=True), "fluorine"),
    (pair(f_ladder_lift=True), "fluorine"),
    (pair(instrument="tof", tof_off_window=True), "tof_ceiling"),
    (pair(instrument="tof", tof_silicon=True), "tof_ceiling"),
    (pair(vetoes=(Veto("REQ", "the 81Br line is absent"),)), "veto"),
    (pair(vetoes=(Veto("K", "its labelled twin"),)), "veto"),
    (pair(plausibility=0.05), "chemistry_rule"),
    (pair(mass_z=9.0), "chemistry_rule"),
    (pair(contradicted=(("a", "its 13C line absent"),)), "own_lines"),
    (pair(untestable="outside_enumerable_space"), "untestable"),
    (pair(untestable="nothing_enumerable"), "untestable"),
    (pair(untestable="no_counts"), "untestable"),
    (pair(neutral="HNO3", adduct="[M+NO3]-"), "reagent"),
    (pair(not_assessed="a TOF file"), "not_assessed"),
    (pair(no_window="the sample is not calibrated"), "no_level"),
    # Two rules: the one the rules decide on first names the hold.
    (
        pair(plausibility=0.05, contradicted=(("a", "its 13C line absent"),)),
        "chemistry_rule",
    ),
    (pair(lowconf=True, competitors=(Competitor("a rival"),)), "competitors"),
    (pair(lowconf=True, fluorine_unconfirmed=True), "fluorine"),
    (pair(**SEARCHED_RADICAL), "radical"),
    (pair(**SEARCHED_RADICAL, lowconf=True), "lowconf"),
]


@pytest.mark.parametrize("facts, hold", CARD_HOLDS)
def test_the_card_reads_the_rule_off_the_line_the_rules_write(facts, hold):
    # The gate card counts the reference's rows at 4 or above that this
    # engine holds below 4 by the rule that holds each, read off the head of
    # the row's level line (``metrics.level_hold``, MAS-1634): the rules
    # write that head, and a rewording here would move its rows to "other".
    level = decide(facts)
    assert _card_metrics().level_hold(level.level, level.evidence) == hold


def test_the_card_reads_a_record_made_row_whose_competitors_no_run_enumerated():
    hand = {"role": "M0", "assigned_formula": "C10H16O4", "provenance": {}}
    record = hand_level(hand)
    card = _card_metrics()
    assert card.level_hold(record["level"], record["evidence"]) == "not_enumerated"
    # Every head the card reads has its line written by the rules here.
    tested = {hold for _, hold in CARD_HOLDS} | {"not_enumerated"}
    assert {hold for _, hold in card.LEVEL_LINE_HEADS} <= tested
