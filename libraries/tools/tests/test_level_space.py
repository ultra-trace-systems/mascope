"""The level space: its families, its profiles and its probes (MAS-1698).

``mascope_tools.composition.level_space`` builds the space peaky's level rules
count a reading's competitors in (its contract at ``v0.11.0b1``, §5.2) over
Mascope's chemistry: the run's grid with its context's windows as a filter,
the families two files hold real evidence for, no cross-family mixtures, the
curated formulas.
"""

from __future__ import annotations

import pytest

from mascope_tools.composition import profiles as P
from mascope_tools.composition.level_space import (
    ASSIGNED_EVIDENCE,
    IN,
    OUT,
    WINDOWS,
    CuratedIons,
    Reading,
    _ion_of,
    boxes_of,
    build_spaces,
    cf2_chain,
    counts_of,
    file_families,
    is_assigned,
    level_families,
    line_isotopes,
    probe,
    probe_many,
    space_profiles,
)
from mascope_tools.composition.utils import parse_ionization


AIR = P.get_chemistry_context("ambient-air")
WINDOWS_OF_AIR = AIR.ratio_windows()
BASE = P.resolve_element_ranges(P.NO3, AIR)
CHANNELS = ["[M+NO3]-", "[M-H]-"]


def ion_mz(formula: str, channel: str) -> float:
    return _ion_of(counts_of(formula), parse_ionization(channel))[1]


def chloro(evidence=None, lines=(), formula="C6H5ClO", channel="[M-H]-", setters=()):
    return Reading(
        formula=formula,
        channel=channel,
        evidence=evidence,
        setters=tuple(setters),
        lines=frozenset(lines),
    )


class TestAFamilysEvidence:
    def test_a_family_one_file_opened_stays_shut_and_a_second_files_line_opens_it(
        self,
    ):
        one = file_families([chloro(lines={"37Cl"})])
        assert one["Cl"]["evidence"] == "line"
        assert one["Cl"]["lines"][0]["lines"] == ["37Cl"]
        run = level_families({"a": one, "b": {}})
        assert run["open"] == []
        assert run["dropped"] == ["Cl"]
        # A second file that opens it without a line holds no evidence: the
        # family is unevidenced, out of the space and in the shadow.
        bare = file_families([chloro()])
        run = level_families({"a": one, "b": bare})
        assert run["open"] == [] and run["unevidenced"] == ["Cl"]
        assert run["shadow"] == ["Cl"]
        # Its own 37Cl line in the second file opens it.
        run = level_families({"a": one, "b": file_families([chloro(lines={"37Cl"})])})
        assert run["open"] == ["Cl"]
        assert run["files"]["Cl"] == {"opened": ["a", "b"], "evidenced": ["a", "b"]}

    def test_rows_under_the_assigned_band_in_both_files_keep_it_shut(self):
        low = file_families([chloro(evidence=ASSIGNED_EVIDENCE - 0.01)])
        assert low["Cl"]["evidence"] is None
        assert low["Cl"]["assigned_total"] == 0
        assert level_families({"a": low, "b": low})["open"] == []
        high = file_families([chloro(evidence=ASSIGNED_EVIDENCE)])
        assert high["Cl"]["evidence"] == "assigned"
        assert high["Cl"]["assigned"] == [
            {"formula": "C6H5ClO", "evidence": ASSIGNED_EVIDENCE}
        ]
        assert level_families({"a": low, "b": high})["open"] == []
        assert level_families({"a": high, "b": high})["open"] == ["Cl"]

    def test_a_5b_setter_keeps_a_reading_from_counting_as_assigned(self):
        named = chloro(evidence=0.95, setters=("oxygen_lattice",))
        assert not is_assigned(named)
        assert file_families([named])["Cl"]["evidence"] is None
        assert is_assigned(chloro(evidence=0.95))
        assert not is_assigned(chloro(evidence=None))

    def test_a_line_its_channel_brings_is_no_evidence(self):
        # The 81Br line of a reading through a bromide cluster is the
        # adduct's as much as the neutral's.
        cluster = Reading(
            formula="C6H5BrO", channel="[M+Br]-", lines=frozenset({"81Br"})
        )
        assert file_families([cluster])["Br"]["evidence"] is None
        own = Reading(formula="C6H5BrO", channel="[M-H]-", lines=frozenset({"81Br"}))
        assert file_families([own])["Br"]["evidence"] == "line"

    def test_fluorine_opens_on_a_cf2_chain_of_three_assigned_neutrals(self):
        def acid(formula, evidence=0.9):
            return Reading(formula=formula, channel="[M-H]-", evidence=evidence)

        two = file_families([acid("C4HF7O2"), acid("C5HF9O2")])
        assert two["F"]["chain"] == ["C4HF7O2", "C5HF9O2"]
        assert two["F"]["evidence"] is None
        three = file_families([acid("C4HF7O2"), acid("C5HF9O2"), acid("C6HF11O2")])
        assert three["F"]["evidence"] == "chain"
        # A member under the band breaks the chain.
        broken = file_families(
            [acid("C4HF7O2"), acid("C5HF9O2", evidence=0.5), acid("C6HF11O2")]
        )
        assert broken["F"]["evidence"] is None
        # Fluorine has no line: a fluorine reading's lines are no evidence.
        assert "lines" not in three["F"]

    def test_a_one_file_source_keeps_every_family_its_file_holds_evidence_for(self):
        run = level_families({"a": file_families([chloro(lines={"37Cl"})])})
        assert run["min_files"] == 1
        assert run["open"] == ["Cl"]

    def test_the_reagents_own_halogen_is_always_open(self):
        run = level_families({"a": {}, "b": {}}, reagent_family="Br")
        assert run["open"] == ["Br"] and run["shadow"] == ["Br"]

    def test_a_label_names_each_heavy_isotope_once(self):
        assert line_isotopes("37Cl2") == {"37Cl"}
        assert line_isotopes("13C+37Cl") == {"13C", "37Cl"}
        assert line_isotopes("81Br+37Cl") == {"81Br", "37Cl"}
        assert line_isotopes("M+2") == set()

    def test_the_cf2_chain_counts_a_neutral_once(self):
        assert cf2_chain(["C4HF7O2", "C4HF7O2", "C5HF9O2"]) == ["C4HF7O2", "C5HF9O2"]
        assert cf2_chain(["C4HF7O2", "C6HF11O2"]) == ["C4HF7O2"]

    def test_a_chain_member_keeps_a_carbon(self):
        # HF is one CF2 below CHF3, and carries no carbon: no member.
        assert cf2_chain(["HF", "CHF3"]) == ["CHF3"]
        assert cf2_chain(["CHF3", "C2HF5"]) == ["CHF3", "C2HF5"]


class TestTheSpaces:
    def test_a_familys_profile_keeps_no_heteroatom_no_open_family_brings(self):
        base = P.parse_element_ranges(BASE)
        level = space_profiles(base, ["F"], mixtures=False)
        assert level[1] == {**{k: v for k, v in base.items() if k != "S"}, "F": (0, 25)}
        shadow = space_profiles(base, ["F"], mixtures=True)
        assert shadow[1] == {**base, "F": (0, 25)}
        # An open sulfur family brings sulfur to the fluorine profile.
        both = space_profiles(base, ["S", "F"], mixtures=False)
        assert both[1] == {**base, "F": (0, 25)}

    def test_a_cross_family_formula_only_the_shadow_admits(self):
        level, shadow = build_spaces(BASE, WINDOWS_OF_AIR, families=["F"], opened=["F"])
        mixture = counts_of("C8HF17O3S")
        assert level.verdict(mixture) == (OUT, "element_space")
        assert shadow is not None and shadow.verdict(mixture) == (IN, None)
        assert level.admits(counts_of("C8HF15O2"))

    def test_no_shadow_where_it_holds_what_the_level_space_does(self):
        level, shadow = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        assert shadow is None
        assert level.to_json() == {"families": [], "profiles": [BASE]}

    def test_a_positive_runs_halogen_family_opens_no_space(self):
        base = P.resolve_element_ranges(P.UR, P.get_chemistry_context("uronium"))
        level, shadow = build_spaces(
            base, {}, families=["Cl"], opened=["Cl"], positive=True
        )
        assert level.families == () and shadow is None

    def test_the_windows_keep_a_reading_out_and_say_which(self):
        level, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        assert level.verdict(counts_of("C4H6O7")) == (WINDOWS, ["O/C"])
        assert level.verdict(counts_of("C10H16O5")) == (IN, None)

    def test_a_count_test_refuses_before_the_space_is_asked(self):
        level, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        assert level.verdict(counts_of("C10H17O5")) == (OUT, "odd_electron")

    def test_a_curated_formula_passes_every_profile_and_the_windows(self):
        level, _ = build_spaces(
            BASE, WINDOWS_OF_AIR, families=[], opened=[], curated=["C8HF15O2"]
        )
        assert level.verdict(counts_of("C8HF15O2"), "C8HF15O2") == (IN, None)
        assert level.verdict(counts_of("C8HF15O2")) == (OUT, "element_space")

    @pytest.mark.parametrize(
        ("formula", "test"),
        [
            ("C2H10O", "dbe_negative"),
            ("C2O2P2", "senior_cap"),
            ("CH4O7", "oxygen_cap"),
        ],
    )
    def test_a_curated_formula_passes_the_valence_tests_and_the_oxygen_cap(
        self, formula, test
    ):
        # A list names what no rule of a molecule's shape refuses.
        listed, _ = build_spaces(
            BASE, WINDOWS_OF_AIR, families=[], opened=[], curated=[formula]
        )
        assert listed.verdict(counts_of(formula), formula) == (IN, None)
        plain, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        assert plain.verdict(counts_of(formula), formula) == (OUT, test)
        # Of counts that are not a molecule's nothing is a name.
        assert listed.verdict({}, formula) == (OUT, "empty")
        assert listed.verdict({"^N": 1, "H": 3}, formula) == (OUT, "labelled_atom")

    def test_a_list_makes_no_radical_another_ions_neutral(self):
        # No radical is a rival to a molecule, named by a list or not
        # (MAS-1465): a listed one is in the space as the reading levelled.
        listed, _ = build_spaces(
            BASE, WINDOWS_OF_AIR, families=[], opened=[], curated=["HO2", "C6H4ClO"]
        )
        for radical in ("HO2", "C6H4ClO"):
            asked = counts_of(radical)
            assert listed.verdict(asked, radical) == (OUT, "odd_electron")
            assert listed.verdict(asked, radical, committed=True) == (IN, None)

    def test_a_committed_radical_is_refused_for_no_odd_electron(self):
        # One no list names, which the formula search chose (MAS-1710, 3A).
        level, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        for radical in ("C10H17O5", "HO2", "NO3"):
            asked = counts_of(radical)
            assert level.verdict(asked, radical, committed=True) == (IN, None)
            assert level.admits(asked, radical, committed=True)
            # As another ion's or a split's neutral it is no molecule.
            assert level.verdict(asked, radical) == (OUT, "odd_electron")

    @pytest.mark.parametrize(
        ("formula", "test"),
        [
            ("C2H9O", "dbe_negative"),
            ("C2HO2P2", "senior_cap"),
            ("CH3O7", "oxygen_cap"),
            ("C6H4ClO", "element_space"),
        ],
    )
    def test_a_committed_radical_is_asked_every_other_test(self, formula, test):
        level, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        verdict = level.verdict(counts_of(formula), formula, committed=True)
        assert verdict == (OUT, test)
        windows = level.verdict(counts_of("C4H7O7"), "C4H7O7", committed=True)
        assert windows == (WINDOWS, ["O/C"])

    def test_an_ion_another_channel_reads_a_plausible_neutral_off_is_reached(self):
        base = P.resolve_element_ranges(P.BR, AIR)
        level, _ = build_spaces(
            base, WINDOWS_OF_AIR, families=["Br"], opened=["Br"], curated=["HO2"]
        )
        # Bromoacetate's bromide cluster, committed as a radical through Br2-.
        channels = ["[M+Br]-", "[M-H]-"]
        assert level.reaches("C2H3Br2O2-", channels)
        assert not level.reaches("C2H3Br2O2-", ["[M+Br2]-"])
        # A neutral outside the windows is none the space proposes (H/C 0.2),
        # but for a listed one ...
        assert not level.reaches("C10HO2-", ["[M-H]-"])
        listed, _ = build_spaces(
            base, WINDOWS_OF_AIR, families=[], opened=[], curated=["C10H2O2"]
        )
        assert listed.reaches("C10HO2-", ["[M-H]-"])
        # ... and a listed radical is still no closed-shell neutral (§6.2).
        assert not level.reaches("HBrO2-", ["[M+Br]-"])
        # The ion-only channels, one nobody can read, and no ion read nothing.
        assert not level.reaches("C6H6O2-", ["[M]-.", "", None, "nonsense"])
        assert not level.reaches(None, channels)

    def test_the_space_widens_to_admit_a_committed_neutral_outside_a_window(self):
        level, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        committed = counts_of("C4H8O7")
        assert not level.admits(committed)
        widened, record = level.widened(committed)
        assert record == {"raised": {}, "accepts": ["O/C"]}
        assert widened.admits(committed)
        # A rival failing the same kind of window is admitted with it; one
        # failing another kind is not.
        assert widened.admits(counts_of("C4H6O7"))
        assert widened.verdict(counts_of("C20H10O2"))[0] == WINDOWS

    def test_the_space_widens_its_caps_to_a_committed_neutrals_counts(self):
        level, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        widened, record = level.widened(counts_of("C6H5ClO"))
        assert record["raised"] == {"Cl": [0, 1]}
        assert widened.admits(counts_of("C7H7ClO"))
        # No widening gives a neutral back the hydrogens it cannot bond.
        assert level.widened(counts_of("C2H10O")) is None

    def test_the_space_widens_to_a_committed_radical_and_admits_no_other(self):
        level, _ = build_spaces(BASE, WINDOWS_OF_AIR, families=[], opened=[])
        widened, record = level.widened(counts_of("C6H4ClO"))
        assert record["raised"] == {"Cl": [0, 1]}
        assert widened.admits(counts_of("C6H5ClO"))
        assert not widened.admits(counts_of("C6H4ClO"))
        assert level.widened(counts_of("C2H9O")) is None

    def test_the_boxes_are_each_profile_no_other_holds(self):
        level, shadow = build_spaces(BASE, WINDOWS_OF_AIR, families=["F"], opened=["F"])
        # Each family's profile alone; the base, which both hold, not again.
        assert boxes_of([level, shadow]) == [BASE + " F0-25"]
        level, shadow = build_spaces(
            BASE, WINDOWS_OF_AIR, families=["F"], opened=["F", "Cl"]
        )
        assert boxes_of([level, shadow]) == [BASE + " F0-25", BASE + " Cl0-4"]


class TestTheProbes:
    def test_a_reading_1_ppm_off_finds_only_its_own_ion(self):
        mz = ion_mz("C3H4O4", "[M-H]-") * (1 + 1e-6)
        found, censored = probe(mz, 0.7, 1.3, CHANNELS, BASE)
        assert [(p.formula, p.mechanism) for p in found] == [("C3H4O4", "[M-H]-")]
        assert found[0].ppm == pytest.approx(1.0, abs=1e-6)
        assert not censored

    def test_a_probe_finds_every_reading_of_an_ion_in_its_window(self):
        mz = ion_mz("C10H16O5", "[M+NO3]-")
        found, _ = probe(mz, -0.5, 0.5, CHANNELS, BASE)
        readings = {(p.formula, p.mechanism) for p in found}
        # The same ion through both channels: one ion, two readings.
        assert {("C10H16O5", "[M+NO3]-"), ("C10H17NO8", "[M-H]-")} <= readings
        assert (
            len({p.key for p in found if p.formula in ("C10H16O5", "C10H17NO8")}) == 1
        )

    def test_a_window_off_the_ion_finds_it_not(self):
        mz = ion_mz("C3H4O4", "[M-H]-") * (1 + 1e-6)
        found, _ = probe(mz, 1.5, 3.0, CHANNELS, BASE)
        assert ("C3H4O4", "[M-H]-") not in {(p.formula, p.mechanism) for p in found}

    def test_an_ion_the_search_reaches_past_the_window_is_judged_out(self):
        # The search reaches PROBE_PAD_PPM past the window's edge; the ion at
        # 1.0 ppm is found and judged outside [1.02, 1.3].
        mz = ion_mz("C3H4O4", "[M-H]-") * (1 + 1e-6)
        assert probe(mz, 1.02, 1.3, CHANNELS, BASE)[0] == []
        # A probe beside a wider one is searched as wide, and judged as its own.
        found = probe_many([(mz, 1.02, 1.3), (mz, -2.0, 2.0)], CHANNELS, BASE)
        assert found[0][0] == []
        assert "C3H4O4" in {p.formula for p in found[1][0]}

    def test_many_probes_answer_each_in_its_own_window(self):
        one = ion_mz("C3H4O4", "[M-H]-") * (1 + 1e-6)
        two = ion_mz("C10H16O5", "[M+NO3]-") * (1 - 2e-6)
        found = probe_many(
            [(one, 0.7, 1.3), (two, -2.5, -1.5), (0.0, 0.0, 1.0)], CHANNELS, BASE
        )
        assert [p.formula for p in found[0][0]] == ["C3H4O4"]
        assert "C10H16O5" in {p.formula for p in found[1][0]}
        assert found[2] == ([], False)

    def test_a_curated_formula_is_found_by_mass_whatever_its_elements(self):
        curated = CuratedIons.of(["C8HF15O2"], CHANNELS)
        mz = ion_mz("C8HF15O2", "[M-H]-")
        found, _ = probe(mz, -0.5, 0.5, CHANNELS, BASE, curated=curated)
        assert ("C8HF15O2", "[M-H]-") in {(p.formula, p.mechanism) for p in found}
        assert curated.within(mz, 1.0, 2.0) == []
        # Only through the channels the probe asks.
        found, _ = probe(mz, -0.5, 0.5, ["[M+NO3]-"], BASE, curated=curated)
        assert "C8HF15O2" not in {p.formula for p in found}
