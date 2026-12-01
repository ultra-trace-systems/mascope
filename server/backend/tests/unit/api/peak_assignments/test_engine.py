"""
Unit tests for the peak-centric assignment engine.

Covers the target-to-peak inversion (Stage A), the single-owner-per-peak
arbitration, isotope-child attribution, confidence tiers, and the mapping of
untargeted composition results onto assignment rows (Stage B). Pure
DataFrame/dict logic - no database access.
"""

import inspect
import json

import pandas as pd
import pytest

from mascope_backend.api.controllers.match.lib.match_score_v2 import ion_score_v2
from mascope_backend.api.new.peak_assignments.cut_contenders import (
    CONTENDERS_PAST_CAP,
    FORMULA_ONLY_PAST_CAP,
)
from mascope_backend.api.new.peak_assignments.engine import (
    ISOTOPE_FORMULA_LENGTH,
    RIVALS_PAST_CAP,
    TIER_ASSIGNED,
    TIER_BELOW_ASSIGNABILITY,
    TIER_CANDIDATE,
    TIER_UNASSIGNED,
    ListedIon,
    ReagentOffset,
    base_snr_by_ion,
    build_unassigned_assignments,
    cap_alternatives,
    evidence_for,
    fit_isotope_formula,
    formula_identity,
    invert_matches_to_peak_assignments,
    plausibility_for,
    score_ions_by_fit,
    tier_for_evidence,
)
from mascope_backend.api.new.peak_assignments.monoisotopic import (
    labelled_isotopes,
    monoisotopic_row,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_UNASSIGNED,
    SOURCE_DATABASE,
    SOURCE_UNTARGETED,
)
from mascope_backend.api.new.peak_assignments.stage_a_pass import reference_named
from mascope_backend.api.new.peak_assignments.untargeted_rows import (
    untargeted_matches_to_peak_assignments,
)
from mascope_tools.composition.formula_shape import graded_in, graded_run
from mascope_tools.composition.heuristic_filter import formula_plausibility
from mascope_tools.composition.profiles import AMBIENT_AIR


CANDIDATE = 0.7
ASSIGNED = 0.8


def _isotope_row(
    *,
    target_isotope_id: str,
    target_ion_id: str,
    target_compound_id: str,
    compound_formula: str,
    ion_formula: str,
    mz: float,
    relative_abundance: float,
    sample_peak_id: str,
    sample_peak_mz: float | None = None,
    sample_peak_intensity: float = 1000.0,
    match_score: float = 0.9,
    match_mz_error: float = 1.0,
    match_abundance_error: float = 0.05,
    ionization: str = "[M+H]+",
    ionization_mechanism_id: str | None = None,
) -> dict:
    """One row of the targeted matcher's output enriched with target metadata.

    The mechanism's database id and its notation are two separate columns on the
    real frame. Rows that do not care let the id default to the notation, which
    keeps the fixtures readable; pass ``ionization_mechanism_id`` explicitly when
    the point of the test is WHICH of the two columns a value was read from.
    """
    return {
        "target_isotope_id": target_isotope_id,
        "target_ion_id": target_ion_id,
        "target_isotope_formula": compound_formula,
        "mz": mz,
        "relative_abundance": relative_abundance,
        "resolution": "HIGH",
        "target_ion_formula": ion_formula,
        "ionization_mechanism_id": ionization_mechanism_id or ionization,
        "ionization_mechanism": ionization,
        "target_compound_id": target_compound_id,
        "target_compound_formula": compound_formula,
        "sample_peak_id": sample_peak_id,
        "sample_peak_mz": sample_peak_mz if sample_peak_mz is not None else mz,
        "sample_peak_intensity": sample_peak_intensity,
        "sample_peak_tof": 12.3,
        "match_score": match_score,
        "match_mz_error": match_mz_error,
        "match_abundance_error": match_abundance_error,
    }


def _tier(evidence: float | None) -> str:
    """Tier this evidence under the module's bands."""
    return tier_for_evidence(
        evidence, candidate_threshold=CANDIDATE, assigned_threshold=ASSIGNED
    )


class TestTierForEvidence:
    def test_high_evidence_is_assigned(self):
        assert _tier(0.85) == TIER_ASSIGNED

    def test_threshold_boundaries_are_inclusive(self):
        assert _tier(ASSIGNED) == TIER_ASSIGNED
        assert _tier(CANDIDATE) == TIER_CANDIDATE

    def test_middling_evidence_is_candidate(self):
        assert _tier(0.75) == TIER_CANDIDATE

    def test_weak_evidence_is_below_assignability(self):
        assert _tier(0.3) == TIER_BELOW_ASSIGNABILITY

    def test_zero_and_missing_evidence_are_below_assignability(self):
        assert _tier(0.0) == TIER_BELOW_ASSIGNABILITY
        assert _tier(None) == TIER_BELOW_ASSIGNABILITY
        assert _tier(float("nan")) == TIER_BELOW_ASSIGNABILITY

    def test_the_bands_are_keyword_only(self):
        # They read in the opposite order to the band names, which is exactly how
        # a positional call written in band order used to invert them and tier a
        # whole run wrong. Passing them positionally must now be impossible, which
        # is what a keyword-only parameter guarantees - checked on the signature
        # itself, so the test names both bands rather than just provoking a
        # TypeError that any extra positional argument would raise.
        parameters = inspect.signature(tier_for_evidence).parameters
        for band in ("candidate_threshold", "assigned_threshold"):
            assert parameters[band].kind is inspect.Parameter.KEYWORD_ONLY


class TestIsotopeFormulaWidth:
    """A merged line's isotopologue names must fit the column they land in: one
    row too long fails the insert of the whole run."""

    # The M+3 line of a nitrogen-bearing bromide adduct at TOF resolution, named
    # in full the way the isotope generator writes it - the row that failed a
    # run's insert once a reference list brought such formulas into Stage A.
    MERGED = (
        "[81Br][15N]C10H17O8-/[15N][18O]C10H17BrO7-/[13C][81Br]C9H17NO8-/"
        "[81Br][17O]C10H17NO7-/[13C]2[15N]C8H17BrO8-/[2H][81Br]C10H16NO8-/"
        "[13C][18O]C9H17BrNO7-/[17O][18O]C10H17BrNO6-/[13C]3C7H17BrNO8-/"
        "[2H][18O]C10H16BrNO7-/[13C]2[17O]C8H17BrNO7-/[13C]2[2H]C8H16BrNO8-"
    )

    def test_a_formula_that_fits_passes_through(self):
        assert fit_isotope_formula("[81Br]Br2-") == "[81Br]Br2-"
        assert fit_isotope_formula(None) is None
        assert fit_isotope_formula(float("nan")) is None

    def test_a_merged_line_keeps_whole_names_from_the_front(self):
        assert len(self.MERGED) > ISOTOPE_FORMULA_LENGTH
        fitted = fit_isotope_formula(self.MERGED)
        assert len(fitted) <= ISOTOPE_FORMULA_LENGTH
        names = self.MERGED.split("/")
        kept = fitted.split("/")
        assert kept == names[: len(kept)]
        # And no further name would have fitted.
        assert len(fitted) + 1 + len(names[len(kept)]) > ISOTOPE_FORMULA_LENGTH

    def test_a_single_name_longer_than_the_column_is_cut(self):
        name = "[13C]" * 60 + "C10H17BrNO8-"
        assert fit_isotope_formula(name) == name[:ISOTOPE_FORMULA_LENGTH]

    def test_a_stage_a_row_fits_its_column(self):
        mono = _isotope_row(
            target_isotope_id="iso-mono",
            target_ion_id="ion1",
            target_compound_id="cmp1",
            compound_formula="C10H17NO8",
            ion_formula="C10H17BrNO8-",
            mz=357.9985,
            relative_abundance=1.0,
            sample_peak_id="p1",
        )
        merged = {
            **_isotope_row(
                target_isotope_id="iso-m3",
                target_ion_id="ion1",
                target_compound_id="cmp1",
                compound_formula="C10H17NO8",
                ion_formula="C10H17BrNO8-",
                mz=361.0019,
                relative_abundance=0.02,
                sample_peak_id="p2",
            ),
            "target_isotope_formula": self.MERGED,
        }
        assignments = invert_matches_to_peak_assignments(
            pd.DataFrame([mono, merged]), "sample1", "run1", CANDIDATE, ASSIGNED
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}
        assert by_peak["p2"]["role"] == ROLE_ISO_CHILD
        assert by_peak["p2"]["isotope_formula"] == fit_isotope_formula(self.MERGED)


class TestEvidenceFor:
    """``evidence_for`` is what every caller holding a stored row tiers on."""

    def test_a_plausible_formula_keeps_its_fit(self):
        # The common case by a wide margin: a formula whose element ratios sit in
        # the Seven Golden Rules' common range scores plausibility 1.0, so its
        # evidence IS its fit and the row tiers exactly as it did before.
        assert evidence_for(0.9, "C6H12O6") == pytest.approx(0.9)

    def test_an_implausible_formula_is_weighed_down(self):
        # Methanesulfonic acid: real, but three oxygens on one carbon puts its
        # O/C ratio in the far tail, and the fit alone would have called this
        # near-perfect match 'assigned'.
        evidence = evidence_for(0.95, "CH4O3S")
        assert evidence < 0.5
        assert _tier(evidence) == TIER_BELOW_ASSIGNABILITY

    def test_an_impossible_formula_has_no_evidence_however_well_it_fits(self):
        # Senior-infeasible: more atoms than can be bonded. Plausibility is
        # exactly 0, so no fit can rescue it.
        assert evidence_for(1.0, "C6H17NO4") == 0.0

    def test_no_fit_score_is_no_evidence(self):
        assert evidence_for(None, "C6H12O6") is None

    def test_an_unparseable_formula_fails_open_to_the_fit(self):
        # Plausibility must never decide whether a write happens, so a formula
        # this layer cannot read weighs nothing rather than zeroing the row.
        assert evidence_for(0.9, "not a formula") == pytest.approx(0.9)


class TestPlausibilityFor:
    """The other factor of the product, which is STORED rather than multiplied.

    ``evidence_for`` and this one fail open in opposite directions on the same
    input, and that is the point rather than an inconsistency: an unreadable
    formula must not demote a row (so it weighs 1.0 in the product) and must not
    be presented as chemistry this server vouches for (so it is shown as
    nothing). The inspector renders it under "Chemical plausibility (Seven
    Golden Rules)", which is a claim, not a weighting.
    """

    def test_a_plausible_formula_scores_one(self):
        assert plausibility_for("C6H12O6") == pytest.approx(1.0)

    def test_an_implausible_formula_is_graded_down(self):
        assert plausibility_for("CH4O3S") < 0.5

    def test_an_impossible_formula_scores_zero(self):
        assert plausibility_for("C6H17NO4") == 0.0

    def test_no_formula_has_no_plausibility(self):
        assert plausibility_for(None) is None
        assert plausibility_for("") is None

    def test_an_unparseable_formula_has_no_plausibility_rather_than_one(self):
        # The case the underlying `formula_plausibility` answers 1.0 to, because
        # for WEIGHING a fit that is the fail-open answer. Stored and rendered
        # it would read as this server asserting perfect chemistry for a string
        # nothing could parse, so it is None here and the inspector shows a dash
        # while the evidence beside it stays the bare fit.
        assert plausibility_for("not a formula") is None
        assert evidence_for(0.9, "not a formula") == pytest.approx(0.9)

    def test_an_unfamiliar_ELEMENT_still_scores(self):
        # The line is "could this be read", not "is every element one we hold
        # valence data for". `Xx99` parses to 99 atoms of an element outside
        # `_VALENCE_STATES`, and the Seven Golden Rules deliberately fail open
        # there rather than call a rare element implausible - so this is a real
        # 1.0, not the unreadable case above, and it is right to store it.
        assert plausibility_for("Xx99") == pytest.approx(1.0)


class TestInvertMatches:
    def test_empty_input_yields_no_assignments(self):
        assert (
            invert_matches_to_peak_assignments(
                pd.DataFrame(), "sample1", "run1", CANDIDATE, ASSIGNED
            )
            == []
        )

    def test_best_score_wins_contested_peak_and_loser_becomes_alternative(self):
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                    ionization="[M+H]+",
                    ionization_mechanism_id="mech-h",
                ),
                _isotope_row(
                    target_isotope_id="iso3",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C7H16O5",
                    ion_formula="C7H16NaO5+",
                    mz=181.0705,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.75,
                    ionization="[M+Na]+",
                    ionization_mechanism_id="mech-na",
                ),
            ]
        )

        assignments = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )

        assert len(assignments) == 1
        winner = assignments[0]
        assert winner["sample_peak_id"] == "p1"
        assert winner["assigned_formula"] == "C6H12O6"
        assert winner["target_compound_id"] == "cmp1"
        assert winner["target_ion_id"] == "ion1"
        assert winner["source"] == SOURCE_DATABASE
        assert winner["role"] == ROLE_M0
        assert winner["tier"] == TIER_ASSIGNED
        assert winner["peak_assignment_run_id"] == "run1"
        assert winner["sample_item_id"] == "sample1"

        # The losing candidate is preserved as an alternative
        assert len(winner["alternatives"]) == 1
        alternative = winner["alternatives"][0]
        assert alternative["target_ion_id"] == "ion2"
        assert alternative["assigned_formula"] == "C7H16O5"
        assert alternative["fit_score"] == pytest.approx(0.75)
        # The runner-up records the adduct IT was scored under, not the winner's.
        # A formula without its mechanism is half an assignment: promoting one by
        # hand would put an adductless claim on the ledger, and a verification's
        # identity (peak + formula + mechanism) could not be formed from it. The
        # id is a column of its own - the notation ("[M+Na]+") must not stand in.
        assert winner["ionization_mechanism_id"] == "mech-h"
        assert alternative["ionization_mechanism_id"] == "mech-na"
        # Both candidates are their ion's most abundant isotope, so the runner-up
        # is labelled the main peak it is; the isotopologue case is the test below.
        assert alternative["isotope_label"] == "M0"

    def test_runner_up_isotopologue_keeps_its_own_isotope_label(self):
        """A runner-up is as free as a winner to be one of its ion's isotopologues.

        ion2's M+1 contests the peak ion1's M0 wins. The label is computed per
        candidate off ion2's own M0 m/z, not copied from the winner: without it
        there is nothing on the alternative to say it is an isotopologue, and
        promoting it by hand would enter C7H11NO3's M+1 into the ledger as
        C7H11NO3 itself - one compound owning a peak a mass unit off its own,
        and an isotopologue family headed by its own child.
        """
        match_df = pd.DataFrame(
            [
                _isotope_row(  # wins the contested peak
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                    ionization_mechanism_id="mech-h",
                ),
                _isotope_row(  # ion2's own M0, on a peak of its own
                    target_isotope_id="iso2",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C7H11NO3",
                    ion_formula="C7H11NNaO3+",
                    mz=180.0631,
                    relative_abundance=1.0,
                    sample_peak_id="p0",
                    match_score=0.60,
                    ionization="[M+Na]+",
                    ionization_mechanism_id="mech-na",
                ),
                _isotope_row(  # ion2's M+1, contesting p1 and losing it
                    target_isotope_id="iso3",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C7H11NO3",
                    ion_formula="C7H11NNaO3+",
                    mz=181.0665,
                    relative_abundance=0.08,
                    sample_peak_id="p1",
                    sample_peak_mz=181.0707,
                    match_score=0.60,
                    match_mz_error=23.0,
                    ionization="[M+Na]+",
                    ionization_mechanism_id="mech-na",
                ),
            ]
        )

        assignments = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}

        contested = by_peak["p1"]
        assert contested["assigned_formula"] == "C6H12O6"
        assert contested["isotope_label"] == "M0"
        [alternative] = contested["alternatives"]
        assert alternative["assigned_formula"] == "C7H11NO3"
        assert alternative["target_ion_id"] == "ion2"
        assert alternative["ionization_mechanism_id"] == "mech-na"
        # 181.0665 sits one nominal mass above ion2's own M0 at 180.0631.
        assert alternative["isotope_label"] == "M+1"
        # ...and ion2's M0 is labelled as the main peak it is, on its own peak.
        assert by_peak["p0"]["isotope_label"] == "M0"

    def test_runner_up_names_its_isotopologue_and_its_m0_names_none(self):
        """Promoting a runner-up read at an isotopologue commits that
        isotopologue's formula, so the entry records it as the winner's row
        does; one read at its ion's main peak records none (mascope#3682)."""

        def contender(isotope_id, ion_id, compound, mz, line, peak, score, share=1.0):
            return {
                **_isotope_row(
                    target_isotope_id=isotope_id,
                    target_ion_id=ion_id,
                    target_compound_id=f"cmp-{ion_id}",
                    compound_formula=compound,
                    ion_formula="C7H12BrO3+",
                    mz=mz,
                    relative_abundance=share,
                    sample_peak_id=peak,
                    match_score=score,
                ),
                "target_isotope_formula": line,
            }

        merged = "/".join(["[81Br]C7H12O3+"] * 30)
        assignments = invert_matches_to_peak_assignments(
            pd.DataFrame(
                [
                    contender("w", "ion1", "C6H12O6", 225.0, "x", "p2", 0.95),
                    contender("l", "ion2", "C7H11O3Br", 225.0, merged, "p2", 0.6, 0.97),
                    contender("m", "ion2", "C7H11O3Br", 223.0, "y", "p0", 0.6),
                    contender("v", "ion3", "C5H10O5", 223.0, "z", "p0", 0.95),
                ]
            ),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}

        [line] = by_peak["p2"]["alternatives"]
        assert line["isotope_label"] == "M+2"
        # The names that fit the column, as on the winner's row.
        assert line["isotope_formula"] == fit_isotope_formula(merged)
        assert len(line["isotope_formula"]) <= 256 < len(merged)
        [main] = by_peak["p0"]["alternatives"]
        assert main["isotope_label"] == "M0"
        assert main["isotope_formula"] is None

    def test_winner_is_not_listed_among_its_own_alternatives(self):
        # The reference mirror sits in the same frame as the curated library, so a
        # compound that is both a target and a known reference reaches one peak on
        # two rows. Excluding the winner by position alone kept the loser, which
        # carries the same formula and the same ion formula and so renders in the
        # inspector as the committed assignment offered as an alternative to itself.
        shared = dict(
            compound_formula="C10H16O3",
            ion_formula="C10H15O3",
            mz=183.1027,
            relative_abundance=1.0,
            sample_peak_id="p1",
            ionization="[M-H]-",
        )
        df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    match_score=0.95,
                    **shared,
                ),
                _reference_row(
                    target_isotope_id="refiso1",
                    target_ion_id="refion1",
                    match_score=0.80,
                    **shared,
                ),
                # A genuinely different formula on the same peak must survive.
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C9H12N2O2",
                    ion_formula="C9H11N2O2",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.60,
                    ionization="[M-H]-",
                ),
            ]
        )

        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )

        assert assignment["assigned_formula"] == "C10H16O3"
        assert [alt["assigned_formula"] for alt in assignment["alternatives"]] == [
            "C9H12N2O2"
        ]

    def test_only_alternative_being_the_winner_leaves_no_alternatives(self):
        # Nothing else contested the peak, so screening the twin out must leave the
        # field empty rather than an empty list.
        shared = dict(
            compound_formula="C10H16O3",
            ion_formula="C10H15O3",
            mz=183.1027,
            relative_abundance=1.0,
            sample_peak_id="p1",
            ionization="[M-H]-",
        )
        df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    match_score=0.95,
                    **shared,
                ),
                _reference_row(
                    target_isotope_id="refiso1",
                    target_ion_id="refion1",
                    match_score=0.80,
                    **shared,
                ),
            ]
        )

        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )

        assert assignment["alternatives"] is None

    def test_same_formula_through_another_adduct_stays_an_alternative(self):
        # One formula seen through two ionization mechanisms is two arrivals of the
        # same compound, not the winner repeated: the screen keys on the mechanism
        # as well as the formula so this alternative survives.
        df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C10H16O3",
                    ion_formula="C10H15O3",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                    ionization="[M-H]-",
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion2",
                    target_compound_id="cmp1",
                    compound_formula="C10H16O3",
                    ion_formula="C10H16ClO3",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.70,
                    ionization="[M+Cl]-",
                ),
            ]
        )

        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )

        assert len(assignment["alternatives"]) == 1
        assert assignment["alternatives"][0]["ion_formula"] == "C10H16ClO3"

    def test_winner_twin_does_not_consume_an_alternatives_slot(self):
        # Screening happens before the cap, so a duplicate cannot displace a rival
        # the analyst would otherwise have seen.
        shared = dict(
            mz=183.1027,
            relative_abundance=1.0,
            sample_peak_id="p1",
            ionization="[M-H]-",
        )
        df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C10H16O3",
                    ion_formula="C10H15O3",
                    match_score=0.95,
                    **shared,
                ),
                _reference_row(
                    target_isotope_id="refiso1",
                    target_ion_id="refion1",
                    compound_formula="C10H16O3",
                    ion_formula="C10H15O3",
                    match_score=0.90,
                    **shared,
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C9H12N2O2",
                    ion_formula="C9H11N2O2",
                    match_score=0.60,
                    **shared,
                ),
            ]
        )

        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
            max_alternatives=1,
        )

        assert [alt["assigned_formula"] for alt in assignment["alternatives"]] == [
            "C9H12N2O2"
        ]

    def test_arbitration_demotes_implausible_higher_fit_winner(self):
        # C6H17NO4 is over-saturated (plausibility 0): despite the higher fit it must
        # lose the peak to the plausible glucose formula (evidence = fit x plausibility).
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="isoX",
                    target_ion_id="ionX",
                    target_compound_id="cmpX",
                    compound_formula="C6H17NO4",
                    ion_formula="C6H18NO4+",
                    mz=180.1,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                ),
                _isotope_row(
                    target_isotope_id="isoG",
                    target_ion_id="ionG",
                    target_compound_id="cmpG",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=180.1,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.85,
                ),
            ]
        )
        [winner] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        assert winner["assigned_formula"] == "C6H12O6"
        assert winner["fit_score"] == pytest.approx(0.85)  # its own pure fit
        assert winner["provenance"]["plausibility"] == pytest.approx(1.0)
        assert winner["provenance"]["confidence"] == pytest.approx(1.0)
        # the implausible formula survives as a runner-up, carrying its plausibility
        assert winner["alternatives"][0]["assigned_formula"] == "C6H17NO4"
        assert winner["alternatives"][0]["plausibility"] == pytest.approx(0.0)

    def test_provenance_carries_confidence_and_tie_flag(self):
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                )
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        assert a["provenance"]["confidence"] == pytest.approx(1.0)
        assert a["provenance"]["is_tie"] is False
        # provenance must be JSON-serializable (it lands in a JSON column) — guards
        # against numpy scalars (e.g. numpy.bool_) leaking in.
        assert json.loads(json.dumps(a["provenance"]))["is_tie"] is False
        assert isinstance(a["provenance"]["is_tie"], bool)

    def test_duplicate_formula_arrivals_do_not_split_confidence(self):
        """One formula via two adducts is one hypothesis, not two competitors.

        Uncollapsed, the two arrivals split the normalisation between
        themselves and tie against each other - a peak whose assignment is not
        in doubt reporting 50% confidence and an unresolved tie with itself.
        Delegating to arbitrate_candidates collapses them (issue #1731).
        """
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion2",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H16NO6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.85,
                ),
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        assert a["provenance"]["confidence"] == pytest.approx(1.0)
        assert a["provenance"]["is_tie"] is False
        assert a["provenance"]["n_candidates"] == 1

    def test_low_evidence_candidates_resolve_when_clearly_separated(self):
        """The tie gap is relative to the best evidence, not one absolute width.

        Evidence 0.05 vs 0.02 is one candidate with 2.5x the support of the
        other - a resolved winner. The old inline copy compared against an
        absolute 0.1 gap, which called nearly everything at low evidence a tie.
        """
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.05,
                ),
                _isotope_row(
                    target_isotope_id="iso3",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C7H16O5",
                    ion_formula="C7H17O5+",
                    mz=181.0705,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.02,
                ),
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        assert a["assigned_formula"] == "C6H12O6"
        assert a["provenance"]["is_tie"] is False
        assert a["provenance"]["confidence"] == pytest.approx(0.05 / 0.07, abs=1e-3)

    def test_noise_level_candidates_still_tie_under_the_absolute_floor(self):
        """A big relative gap between two negligible evidences is still a tie.

        0.004 vs 0.001 is a 4x relative gap between candidates that both have
        essentially no support; the absolute floor keeps that an honest tie
        rather than a confidently resolved winner.
        """
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.004,
                ),
                _isotope_row(
                    target_isotope_id="iso3",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C7H16O5",
                    ion_formula="C7H17O5+",
                    mz=181.0705,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.001,
                ),
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        assert a["provenance"]["is_tie"] is True

    def test_lone_zero_evidence_candidate_reports_no_confidence(self):
        """Zero evidence means nothing to distinguish: confidence 0, tie True.

        Pins the library's zero-evidence semantics now that the engine
        delegates - a lone candidate with no evidence must not read as a
        confident (1.0) assignment.
        """
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.0,
                )
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        assert a["provenance"]["confidence"] == pytest.approx(0.0)
        assert a["provenance"]["is_tie"] is True
        assert isinstance(a["provenance"]["is_tie"], bool)

    def test_calibrated_p_correct_for_known_instrument(self):
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                )
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED, instrument="orbi"
        )
        prov = a["provenance"]
        assert 0.0 <= prov["p_correct"] <= 1.0
        # Which curve produced it is the run's record, not the row's: the row
        # carries neither the block nor the flag (the detail read folds them
        # back in from the run).
        assert "calibrated" not in prov
        assert "calibration" not in prov
        # fully JSON-serializable
        json.dumps(prov)

    def test_the_run_records_the_curve_it_applied(self):
        from mascope_backend.api.new.peak_assignments.engine import calibration_meta
        from mascope_tools.composition.calibration import calibration_for

        meta = calibration_meta(calibration_for("orbi"))
        assert meta["instrument"] == "orbi"
        assert meta["provisional"] is True
        assert set(meta) == {"instrument", "provisional", "source"}
        json.dumps(meta)
        # An uncalibrated run records nothing, which is what "no curve" means.
        assert calibration_meta(None) is None

    def test_adduct_corroboration_lifts_p_correct(self):
        # Same compound assigned via two adducts ([M+H]+ and the distinctive [M+Br]-): the [M+H]+
        # winner is corroborated by the [M+Br]- (weight ~1.63) and should get a p_correct boost
        # + corroboration provenance; the [M+Br]- winner is corroborated only by the generic [M+H]+
        # (weight 0), so it gets no lift. Both share evidence (same fit + formula).
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="isoA",
                    target_ion_id="ionA",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                    ionization="[M+H]+",
                ),
                _isotope_row(
                    target_isotope_id="isoB",
                    target_ion_id="ionB",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H12BrO6-",
                    mz=258.9823,
                    relative_abundance=1.0,
                    sample_peak_id="p2",
                    match_score=0.9,
                    ionization="[M+Br]-",
                ),
            ]
        )
        out = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED, instrument="orbi"
        )
        by_peak = {a["sample_peak_id"]: a for a in out}
        prot, brom = by_peak["p1"], by_peak["p2"]
        # the protonated winner is lifted by the co-occurring bromide
        assert prot["provenance"]["corroboration"]["n_adducts"] == 2
        assert set(prot["provenance"]["corroboration"]["adducts"]) == {
            "[M+H]+",
            "[M+Br]-",
        }
        assert prot["provenance"]["corroboration"]["boost"] > 0
        assert prot["provenance"]["p_correct"] > brom["provenance"]["p_correct"]
        json.dumps(prot["provenance"])  # still serializable

    def test_no_corroboration_for_single_adduct_compound(self):
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                    ionization="[M+H]+",
                )
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED, instrument="orbi"
        )
        assert "corroboration" not in a["provenance"]

    def test_explicit_calibration_overrides_the_registry(self):
        # the service passes a calibration from the D6 store; passing None forces uncalibrated
        # even for an instrument the in-code registry would calibrate.
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                )
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df,
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            instrument="orbi",
            calibration=None,
        )
        assert a["provenance"]["p_correct"] is None
        assert "calibrated" not in a["provenance"]

    def test_uncalibrated_instrument_reports_no_probability(self):
        # TOF has no calibration yet -> p_correct null, calibrated False (never a
        # borrowed Orbitrap number).
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                )
            ]
        )
        [a] = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED, instrument="tof"
        )
        assert a["provenance"]["p_correct"] is None
        assert "calibrated" not in a["provenance"]
        assert "calibration" not in a["provenance"]

    def test_isotope_child_points_at_its_ions_m0_assignment(self):
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=182.0741,
                    relative_abundance=0.065,
                    sample_peak_id="p2",
                    match_score=0.85,
                ),
            ]
        )

        assignments = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}

        m0 = by_peak["p1"]
        child = by_peak["p2"]
        assert m0["role"] == ROLE_M0
        assert m0["isotope_label"] == "M0"
        assert m0["owner_peak_assignment_id"] is None
        assert child["role"] == ROLE_ISO_CHILD
        assert child["isotope_label"] == "M+1"
        assert child["owner_peak_assignment_id"] == m0["peak_assignment_id"]

    def test_the_m0_is_the_monoisotopic_isotopologue_not_the_tallest(self):
        # Br3-: the monoisotopic isotopologue (79Br3, the formula without an
        # isotope marker) is the lightest peak of the cluster but not the most
        # intense - the 79Br2 81Br combination is three times as likely. The M0
        # an isotope table counts from is the monoisotopic one, so that peak
        # carries the assignment and the tallest peak is its M+2, whichever
        # order the matcher listed them in.
        mono = _isotope_row(
            target_isotope_id="iso-mono",
            target_ion_id="ion1",
            target_compound_id="cmp1",
            compound_formula="Br2",
            ion_formula="Br3-",
            mz=236.7558,
            relative_abundance=0.128,
            sample_peak_id="p1",
            sample_peak_intensity=340.0,
            match_score=0.9,
        )
        tallest = {
            **_isotope_row(
                target_isotope_id="iso-81",
                target_ion_id="ion1",
                target_compound_id="cmp1",
                compound_formula="Br2",
                ion_formula="Br3-",
                mz=238.7537,
                relative_abundance=0.373,
                sample_peak_id="p2",
                sample_peak_intensity=1000.0,
                match_score=0.9,
            ),
            "target_isotope_formula": "[81Br]Br2-",
        }

        assignments = invert_matches_to_peak_assignments(
            pd.DataFrame([tallest, mono]), "sample1", "run1", CANDIDATE, ASSIGNED
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}

        assert by_peak["p1"]["role"] == ROLE_M0
        assert by_peak["p1"]["isotope_label"] == "M0"
        assert by_peak["p1"]["owner_peak_assignment_id"] is None
        assert by_peak["p2"]["role"] == ROLE_ISO_CHILD
        assert by_peak["p2"]["isotope_label"] == "M+2"
        assert (
            by_peak["p2"]["owner_peak_assignment_id"]
            == by_peak["p1"]["peak_assignment_id"]
        )

    def test_an_isotopologue_whose_ion_lost_its_m0_peak_is_not_written(self):
        # ion1's M0 loses peak p1 to ion2, but ion1's M+1 still wins p2. The
        # M+1 has no M0 assignment of its own ion to belong to, so it is left
        # out and p2 goes to the untargeted stage - which leaves out an
        # isotopologue of its own whose ion committed no monoisotopic peak.
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.6,
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=182.0741,
                    relative_abundance=0.065,
                    sample_peak_id="p2",
                    match_score=0.75,
                ),
                _isotope_row(
                    target_isotope_id="iso3",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C7H16O5",
                    ion_formula="C7H17O5+",
                    mz=181.0705,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                ),
            ]
        )

        assignments = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )

        assert [(a["sample_peak_id"], a["target_ion_id"]) for a in assignments] == [
            ("p1", "ion2")
        ]

    def test_an_isotopologue_whose_m0_found_no_peak_is_not_written(self):
        # The M0 went unmatched, so the ion won no monoisotopic peak for its
        # M+1 to belong to.
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="",
                    sample_peak_intensity=0.0,
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=182.0741,
                    relative_abundance=0.065,
                    sample_peak_id="p2",
                ),
            ]
        )

        assert (
            invert_matches_to_peak_assignments(
                match_df, "sample1", "run1", CANDIDATE, ASSIGNED
            )
            == []
        )

    def test_unmatched_isotopes_are_ignored(self):
        match_df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="",  # matcher placeholder for unmatched
                    match_score=0.0,
                ),
            ]
        )
        assert (
            invert_matches_to_peak_assignments(
                match_df, "sample1", "run1", CANDIDATE, ASSIGNED
            )
            == []
        )

    def test_out_of_tolerance_pairing_does_not_claim_its_peak(self):
        # A trace isotopologue paired to a peak within the wide 0.5 Da search window but
        # out of tolerance (apply_match_params zeroed its intensity) must NOT own that
        # peak - it belongs to another compound and should fall through to Stage B.
        match_df = pd.DataFrame(
            [
                _isotope_row(  # in-tolerance M0 -> owns its peak
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="pGood",
                    sample_peak_intensity=1000.0,
                    match_score=0.95,
                ),
                _isotope_row(  # trace isotopologue, 40 ppm off -> gated to intensity 0
                    target_isotope_id="iso2",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=182.0741,
                    relative_abundance=0.06,
                    sample_peak_id="pStolen",
                    sample_peak_intensity=0.0,  # apply_match_params zeroed (out of tol)
                    match_score=0.95,  # ion fit carried onto the row
                    match_mz_error=40.0,
                ),
            ]
        )
        assignments = invert_matches_to_peak_assignments(
            match_df, "sample1", "run1", CANDIDATE, ASSIGNED
        )
        peaks = {a["sample_peak_id"] for a in assignments}
        assert peaks == {"pGood"}  # the stolen peak is released, not owned

    def test_alternatives_are_capped(self):
        # One formula per contender: rows repeating the winner's formula through
        # the winner's mechanism are a single hypothesis and are screened out
        # before the cap is applied, so a field of six identical formulas would
        # leave nothing to cap in the first place.
        contenders = [
            ("C6H12O6", "C6H13O6+"),
            ("C7H14O6", "C7H15O6+"),
            ("C8H16O6", "C8H17O6+"),
            ("C9H18O6", "C9H19O6+"),
            ("C10H20O6", "C10H21O6+"),
            ("C11H22O6", "C11H23O6+"),
        ]
        rows = [
            _isotope_row(
                target_isotope_id=f"iso{i}",
                target_ion_id=f"ion{i}",
                target_compound_id=f"cmp{i}",
                compound_formula=compound_formula,
                ion_formula=ion_formula,
                mz=181.0707,
                relative_abundance=1.0,
                sample_peak_id="p1",
                match_score=0.9 - i * 0.05,
            )
            for i, (compound_formula, ion_formula) in enumerate(contenders)
        ]
        assignments = invert_matches_to_peak_assignments(
            pd.DataFrame(rows),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            max_alternatives=2,
        )
        assert len(assignments) == 1
        assert len(assignments[0]["alternatives"]) == 2


class TestScoreIonsByFit:
    """Stage A deliberately scores with the ion-level fit score (score_pattern_v2)
    instead of the targeted matcher's per-isotopologue term."""

    @staticmethod
    def _iso(
        ion: str,
        rel: float,
        mz_err: float | None,
        intensity: float,
        score: float,
        snr: float | None = None,
        peak_id: str = "p",
    ) -> dict:
        return {
            "target_ion_id": ion,
            "relative_abundance": rel,
            "match_mz_error": mz_err,
            "sample_peak_intensity": intensity,
            "match_score": score,
            "signal_to_noise": snr,
            "sample_peak_id": peak_id,
        }

    def test_noop_when_required_columns_missing(self):
        df = pd.DataFrame({"target_ion_id": ["a"], "match_score": [0.5]})
        out = score_ions_by_fit(df)
        assert out["match_score"].tolist() == [0.5]

    def test_empty_frame_returned_unchanged(self):
        assert score_ions_by_fit(pd.DataFrame()).empty

    def test_every_isotopologue_of_an_ion_shares_its_fit_score(self):
        df = pd.DataFrame(
            [
                self._iso("ion1", 1.0, 0.5, 1000.0, 0.9, snr=50.0, peak_id="a"),
                self._iso("ion1", 0.5, 0.5, 500.0, 0.85, snr=30.0, peak_id="b"),
            ]
        )
        out = score_ions_by_fit(df)
        scores = out["match_score"].tolist()
        assert scores[0] == pytest.approx(scores[1])
        assert 0.0 < scores[0] <= 1.0

    def test_gated_out_monoisotopic_scores_zero(self):
        # apply_match_params zeroes an out-of-tolerance isotopologue's match_score;
        # the fit score must then treat it as absent (M0 absent -> fit 0).
        df = pd.DataFrame(
            [self._iso("ion1", 1.0, 0.5, 1000.0, 0.0, snr=50.0, peak_id="a")]
        )
        out = score_ions_by_fit(df)
        assert out["match_score"].tolist() == [0.0]

    def test_corroborated_envelope_beats_missing_detectable_sibling(self):
        df = pd.DataFrame(
            [
                # full: M0 + a matched M+1
                self._iso("full", 1.0, 0.5, 1000.0, 0.9, snr=50.0, peak_id="a"),
                self._iso("full", 0.5, 0.5, 500.0, 0.85, snr=30.0, peak_id="b"),
                # miss: M0 matched, its predicted M+1 detectable but absent
                self._iso("miss", 1.0, 0.5, 1000.0, 0.9, snr=50.0, peak_id="c"),
                self._iso("miss", 0.5, None, float("nan"), 0.0, snr=None, peak_id=""),
            ]
        )
        out = score_ions_by_fit(df)
        fit = out.groupby("target_ion_id")["match_score"].first()
        assert fit["full"] > fit["miss"]

    def test_a_reference_mirror_does_not_set_the_width_stage_a_scores_at(self):
        # The mirror's lines are paired in the same frame as the target
        # library's, and on a TOF most of them are lines the window reached by
        # chance. Fitted into the width, twenty of them scattered across +-9 ppm
        # would let a mirror ion 3 ppm off an axis the library measures at 0.15
        # ppm fit as well as a real one. It must score the same with them in the
        # frame as without them.
        identities = [{"name": "a seed compound", "source": "test"}]

        def line(ion, mz_err, reference=None):
            row = self._iso(ion, 1.0, mz_err, 1000.0, 0.9, snr=50.0, peak_id=ion)
            row["reference_identities"] = reference
            return row

        library = [line(f"lib{i}", 0.1 if i % 2 else -0.1) for i in range(10)]
        chance = [
            line(f"chance{i}", -9.0 + i * 18.0 / 19, identities) for i in range(20)
        ]
        probe = [line("probe", 3.0, identities)]

        def fit_of(rows):
            out = score_ions_by_fit(pd.DataFrame(rows))
            return out.groupby("target_ion_id")["match_score"].first()

        alone = fit_of(library + probe)
        crowded = fit_of(library + chance + probe)

        assert crowded["probe"] == pytest.approx(alone["probe"])
        assert crowded["probe"] < crowded["lib0"]

    def _fit_of(self, lines, **kwargs):
        rows = [
            self._iso(ion, 1.0, mz_err, 1000.0, 0.9, snr=50.0, peak_id=ion)
            for ion, mz_err in lines
        ]
        out = score_ions_by_fit(pd.DataFrame(rows), **kwargs)
        return out.groupby("target_ion_id")["match_score"].first()

    def test_a_library_too_thin_to_fit_a_width_scores_at_the_class_width(self):
        # Four lines are too few to fit a width. The untargeted stage stands in
        # the instrument class's width there, so Stage A must too. The fit
        # score's own fallback is a generic 2 ppm, which on an Orbitrap scores a
        # line 1.5 ppm off almost as well as one on the axis.
        lines = [("lib0", 0.05), ("lib1", -0.05), ("lib2", 0.0), ("probe", 1.5)]

        orbitrap = self._fit_of(lines, fallback_sigma_ppm=0.3)
        generic = self._fit_of(lines)

        probe = pd.DataFrame(
            [self._iso("probe", 1.0, 1.5, 1000.0, 0.9, snr=50.0, peak_id="probe")]
        )
        assert orbitrap["probe"] == pytest.approx(ion_score_v2(probe, sigma_ppm=0.3))
        assert orbitrap["probe"] < generic["probe"]

    def test_a_fitted_width_is_not_replaced_by_the_class_width(self):
        lines = [(f"lib{i}", 0.1 if i % 2 else -0.1) for i in range(10)]
        lines.append(("probe", 1.5))

        assert self._fit_of(lines, fallback_sigma_ppm=5.0)["probe"] == pytest.approx(
            self._fit_of(lines)["probe"]
        )

    def test_a_library_too_thin_to_fit_an_offset_scores_at_the_reagent_lines(self):
        # The labelled-nitrate set once its workaround entries were gone: too
        # few library lines to fit an offset, and the source's own lines put
        # the axis 1.26 ppm low, where the sample's commits sit too. A line
        # there is on the axis; scored at zero, it was 1.26 ppm off it.
        lines = [("lib0", -1.2), ("lib1", -1.3), ("lib2", -1.25), ("probe", -1.26)]
        reading = ReagentOffset(-1.26, 7, beyond_width=True)

        corrected = self._fit_of(lines, fallback_sigma_ppm=0.3, reagent_offset=reading)
        uncorrected = self._fit_of(lines, fallback_sigma_ppm=0.3)

        probe = pd.DataFrame(
            [self._iso("probe", 1.0, -1.26, 1000.0, 0.9, snr=50.0, peak_id="probe")]
        )
        assert corrected["probe"] == pytest.approx(
            ion_score_v2(probe, sigma_ppm=0.3, mu=-1.26)
        )
        assert corrected["probe"] > uncorrected["probe"]

    def test_a_reading_inside_the_width_leaves_the_sample_uncorrected(self):
        lines = [("lib0", 0.3), ("lib1", 0.2), ("probe", 0.3)]
        inside = ReagentOffset(0.3, 9, beyond_width=False)

        assert self._fit_of(lines, fallback_sigma_ppm=0.3, reagent_offset=inside)[
            "probe"
        ] == pytest.approx(self._fit_of(lines, fallback_sigma_ppm=0.3)["probe"])

    def test_a_fitted_offset_is_not_replaced_by_the_reagent_lines(self):
        # The uronium set's lines sit at -0.9 ppm while its library and its
        # commits sit at zero: pooled or preferred, they would move a sample
        # that measures its own offset away from it.
        lines = [(f"lib{i}", 0.1 if i % 2 else -0.1) for i in range(10)]
        lines.append(("probe", 0.0))
        reading = ReagentOffset(-0.93, 10, beyond_width=True)

        assert self._fit_of(lines, fallback_sigma_ppm=0.3, reagent_offset=reading)[
            "probe"
        ] == pytest.approx(self._fit_of(lines)["probe"])


class TestUntargetedMatches:
    def _matches_df(self) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    "mz": 100.1,
                    "formula": "C5H10O2",
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 2.0,
                    "intensity_error": 0.1,
                    "other_candidates": "C4H8N2O, C6H14N",
                    "neutral_mass": 102.068,
                    "unsaturation": 1.0,
                },
                {
                    "mz": 101.1033,
                    "formula": "C5H10O2",
                    "ion": "[13C]C4H11O2+",
                    "isotope_label": "13C",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 3.0,
                    "intensity_error": 0.2,
                    "other_candidates": "",
                    "neutral_mass": 103.071,
                    "unsaturation": 1.0,
                },
                {
                    "mz": 102.2,
                    "formula": "---",
                    "ion": "---",
                    "isotope_label": "---",
                    "other_candidates": "",
                },
            ]
        )

    def _peaks_df(self) -> pd.DataFrame:
        # The peaks fed to the untargeted search, in the order they were fed.
        # Results join back to this frame by position, not by float m/z equality.
        return pd.DataFrame(
            {
                "sample_peak_id": ["pA", "pB", "pC"],
                "mz": [100.1, 101.1033, 102.2],
                "intensity": [5000.0, 300.0, 50.0],
            }
        )

    def _one_peak_df(self, peak_id: str, mz: float, intensity: float) -> pd.DataFrame:
        return pd.DataFrame(
            {"sample_peak_id": [peak_id], "mz": [mz], "intensity": [intensity]}
        )

    def _untargeted_row(self, **overrides) -> dict:
        """One composition-finder result row, all contending for the same peak."""
        return {
            "mz": 100.1,
            "formula": "C5H10O2",
            "ion": "C5H11O2+",
            "isotope_label": "M0",
            "ionization_mechanism": "[M+H]+",
            "mz_error_ppm": 2.0,
            "intensity_error": 0.1,
            "other_candidates": "",
            "neutral_mass": 102.068,
            "unsaturation": 1.0,
        } | overrides

    def test_winner_formula_in_the_finder_shortlist_is_not_an_alternative(self):
        # The finder freezes `other_candidates` before the heuristic filter and the
        # isotope-pattern ranking choose the winner, so a stored result can name the
        # winning formula among the peak's "other" candidates. Extending that into
        # `alternatives` put the committed assignment in its own shortlist.
        assignments = untargeted_matches_to_peak_assignments(
            pd.DataFrame([self._untargeted_row(other_candidates="C5H10O2, C4H8N2O")]),
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )

        [assignment] = assignments
        assert assignment["assigned_formula"] == "C5H10O2"
        assert [alt["assigned_formula"] for alt in assignment["alternatives"]] == [
            "C4H8N2O"
        ]

    def test_shortlist_naming_only_the_winner_leaves_no_alternatives(self):
        assignments = untargeted_matches_to_peak_assignments(
            pd.DataFrame([self._untargeted_row(other_candidates="C5H10O2")]),
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )

        assert assignments[0]["alternatives"] is None

    def test_losing_contender_restating_the_winner_is_not_an_alternative(self):
        # Two finder rows can land on one observed peak. One reaching the winner's
        # formula through the winner's mechanism is the same explanation arriving
        # twice; a different formula is a real rival and stays.
        assignments = untargeted_matches_to_peak_assignments(
            pd.DataFrame(
                [
                    self._untargeted_row(),
                    self._untargeted_row(mz_error_ppm=5.0, intensity_error=0.3),
                    self._untargeted_row(
                        formula="C4H8N2O",
                        ion="C4H9N2O+",
                        mz_error_ppm=8.0,
                        intensity_error=0.4,
                    ),
                ]
            ),
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )

        [assignment] = assignments
        assert assignment["assigned_formula"] == "C5H10O2"
        assert [alt["assigned_formula"] for alt in assignment["alternatives"]] == [
            "C4H8N2O"
        ]

    def test_same_formula_through_another_mechanism_stays_an_alternative(self):
        # The screen keys on the mechanism too, so one composition seen through two
        # ionizations keeps the loser as the distinct alternative it is.
        assignments = untargeted_matches_to_peak_assignments(
            pd.DataFrame(
                [
                    self._untargeted_row(),
                    self._untargeted_row(
                        ion="C5H10NaO2+",
                        ionization_mechanism="[M+Na]+",
                        mz_error_ppm=5.0,
                        intensity_error=0.3,
                    ),
                ]
            ),
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )

        [assignment] = assignments
        assert len(assignment["alternatives"]) == 1
        assert assignment["alternatives"][0]["ion_formula"] == "C5H10NaO2+"

    def test_assigned_rows_map_to_assignments_and_placeholder_is_skipped(self):
        assignments = untargeted_matches_to_peak_assignments(
            self._matches_df(),
            self._peaks_df(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            mechanism_id_by_notation={"[M+H]+": "mech1"},
        )

        assert len(assignments) == 2
        by_peak = {a["sample_peak_id"]: a for a in assignments}
        assert set(by_peak) == {"pA", "pB"}

        m0 = by_peak["pA"]
        assert m0["role"] == ROLE_M0
        assert m0["source"] == SOURCE_UNTARGETED
        assert m0["assigned_formula"] == "C5H10O2"
        assert m0["ionization_mechanism_id"] == "mech1"
        assert m0["target_compound_id"] is None
        # score = (1 - 0.1) * (1 - 2.0/100)
        assert m0["fit_score"] == pytest.approx(0.9 * 0.98)
        assert m0["tier"] == TIER_ASSIGNED
        assert [alt["assigned_formula"] for alt in m0["alternatives"]] == [
            "C4H8N2O",
            "C6H14N",
        ]
        # untargeted runner-ups are formula-only, but still carry plausibility
        assert all(alt["plausibility"] is not None for alt in m0["alternatives"])
        # ...and nothing else. The finder's other_candidates shortlist resolved no
        # adduct for them, so there is no mechanism id to record - which is why
        # curation refuses to commit one of these rather than write an assignment
        # whose verification identity (peak + formula + mechanism) is half missing.
        assert all(
            alt.get("ionization_mechanism_id") is None for alt in m0["alternatives"]
        )
        assert m0["provenance"]["neutral_mass"] == pytest.approx(102.068)
        # Chemical plausibility now rides on untargeted winners too (previously
        # database-stage only), so an assigned de-novo formula reports it and
        # the inspector shows it consistently across stages.
        assert 0.0 <= m0["provenance"]["plausibility"] <= 1.0

    def test_scored_runner_up_carries_its_own_adduct_and_isotope_label(self):
        """A losing CONTENDER is a whole candidate, unlike the shortlist above.

        Two compositions explain the same observed peak; the loser was scored on
        that peak under a resolved ionization, so it records the mechanism id
        that ionization maps to - the runner-up a person can actually promote.
        Its isotope label rides along for the same reason a Stage A runner-up's
        does: promoting a 13C child as though it were an M0 would enter a
        compound's isotopologue into the ledger as the compound.
        """
        matches_df = pd.DataFrame(
            [
                {
                    "mz": 100.1,
                    "formula": "C5H10O2",
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 1.0,
                    "intensity_error": 0.05,
                    "other_candidates": "",
                },
                {
                    # A second composition's 13C child, sodiated, landing on the
                    # same peak and losing it on evidence.
                    "mz": 100.1,
                    "formula": "C4H8N2O",
                    "ion": "[13C]C3H8N2NaO+",
                    "isotope_label": "13C",
                    "ionization_mechanism": "[M+Na]+",
                    "mz_error_ppm": 12.0,
                    "intensity_error": 0.4,
                    "other_candidates": "",
                },
            ]
        )
        [assignment] = untargeted_matches_to_peak_assignments(
            matches_df,
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            mechanism_id_by_notation={"[M+H]+": "mech1", "[M+Na]+": "mech2"},
        )

        assert assignment["assigned_formula"] == "C5H10O2"
        assert assignment["ionization_mechanism_id"] == "mech1"
        [alternative] = assignment["alternatives"]
        assert alternative["assigned_formula"] == "C4H8N2O"
        assert alternative["source"] == SOURCE_UNTARGETED
        assert alternative["ionization_mechanism_id"] == "mech2"
        assert alternative["isotope_label"] == "13C"
        # The finder names the isotope in the ion, so the ion is its formula.
        assert alternative["isotope_formula"] == "[13C]C3H8N2NaO+"
        # fit = (1 - 0.4) * (1 - 12.0/100), well under the winner's
        assert alternative["fit_score"] == pytest.approx(0.6 * 0.88)

    def test_a_scored_runner_up_at_its_m0_names_no_isotopologue(self):
        [assignment] = untargeted_matches_to_peak_assignments(
            pd.DataFrame(
                [
                    self._untargeted_row(),
                    self._untargeted_row(
                        formula="C4H8N2O", ion="C4H9N2O+", intensity_error=0.4
                    ),
                ]
            ),
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        [alternative] = assignment["alternatives"]
        assert alternative["isotope_label"] == "M0"
        assert alternative["isotope_formula"] is None

    def test_a_runner_up_whose_isotope_the_finder_could_not_name_names_none(self):
        # The finder writes "[]" before such an ion. The entry keeps the ion.
        [assignment] = untargeted_matches_to_peak_assignments(
            pd.DataFrame(
                [
                    self._untargeted_row(),
                    self._untargeted_row(
                        formula="C4H8N2O",
                        ion="[]C4H8N^N2O-",
                        isotope_label="14N",
                        intensity_error=0.4,
                    ),
                ]
            ),
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        [alternative] = assignment["alternatives"]
        assert alternative["isotope_label"] == "14N"
        assert alternative["ion_formula"] == "[]C4H8N^N2O-"
        assert alternative["isotope_formula"] is None

    def test_isotopic_pattern_fit_score_is_used_when_present(self):
        # When assign_compositions scored the whole envelope, Stage B uses that
        # fit score, not the crude single-peak abundance*mz term.
        matches_df = pd.DataFrame(
            [
                {
                    "mz": 100.1,
                    "formula": "C5H10O2",
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 2.0,
                    "intensity_error": 0.1,
                    "isotopic_pattern_score": 0.42,
                    "other_candidates": "",
                }
            ]
        )
        assignments = untargeted_matches_to_peak_assignments(
            matches_df,
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            mechanism_id_by_notation={"[M+H]+": "mech1"},
        )
        assert len(assignments) == 1
        # uses the envelope fit (0.42), not the inline 0.9 * 0.98
        assert assignments[0]["fit_score"] == pytest.approx(0.42)
        assert assignments[0]["tier"] == TIER_BELOW_ASSIGNABILITY

    def test_signed_abundance_error_is_persisted_unchanged(self):
        # The finder's intensity_error is the signed relative error
        # (observed/predicted - 1), the same convention as the targeted
        # matcher's match_abundance_error. The inspector recovers the
        # predicted relative abundance as observed_rel / (1 + error), so the
        # sign must survive persistence; only the score works on |error|.
        matches_df = pd.DataFrame(
            [
                {
                    "mz": 100.1,
                    "formula": "C5H10O2",
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 2.0,
                    "intensity_error": -0.3,
                    "other_candidates": "",
                }
            ]
        )
        assignments = untargeted_matches_to_peak_assignments(
            matches_df,
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            mechanism_id_by_notation={"[M+H]+": "mech1"},
        )
        assert len(assignments) == 1
        assert assignments[0]["abundance_error"] == pytest.approx(-0.3)
        # fallback score = (1 - |-0.3|) * (1 - 2.0/100)
        assert assignments[0]["fit_score"] == pytest.approx(0.7 * 0.98)

    def test_signed_mz_error_is_persisted_unchanged(self):
        # mz_error_ppm is signed too ((observed - predicted)/predicted * 1e6), the
        # same convention as the targeted matcher's match_mz_error. A peak measured
        # BELOW its prediction persists a negative ppm error: the spectrum chart
        # recovers the theoretical m/z as observed / (1 + ppm/1e6) and the inspector
        # shows the sign, while only the score works on |ppm|.
        matches_df = pd.DataFrame(
            [
                {
                    "mz": 100.1,
                    "formula": "C5H10O2",
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": -2.0,
                    "intensity_error": 0.1,
                    "other_candidates": "",
                }
            ]
        )
        assignments = untargeted_matches_to_peak_assignments(
            matches_df,
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            mechanism_id_by_notation={"[M+H]+": "mech1"},
        )
        assert len(assignments) == 1
        assert assignments[0]["mz_error_ppm"] == pytest.approx(-2.0)
        # fallback score = (1 - 0.1) * (1 - |-2.0|/100)
        assert assignments[0]["fit_score"] == pytest.approx(0.9 * 0.98)

    def test_negative_composition_error_fallback_is_persisted_signed(self):
        # The fallback source is signed as well, so a row with no isotope-envelope
        # error still persists which side of its prediction the peak sits on.
        matches_df = pd.DataFrame(
            [
                {
                    "mz": 100.1,
                    "formula": "C5H10O2",
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": float("nan"),
                    "composition_error_ppm": -2.0,
                    "intensity_error": 0.1,
                    "other_candidates": "",
                }
            ]
        )
        assignments = untargeted_matches_to_peak_assignments(
            matches_df,
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            mechanism_id_by_notation={"[M+H]+": "mech1"},
        )
        assert len(assignments) == 1
        assert assignments[0]["mz_error_ppm"] == pytest.approx(-2.0)
        assert assignments[0]["fit_score"] == pytest.approx(0.9 * 0.98)

    def test_isotope_child_is_attributed_to_its_formula_group_m0(self):
        assignments = untargeted_matches_to_peak_assignments(
            self._matches_df(),
            self._peaks_df(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}
        child = by_peak["pB"]
        assert child["role"] == ROLE_ISO_CHILD
        assert child["isotope_label"] == "13C"
        assert child["owner_peak_assignment_id"] == by_peak["pA"]["peak_assignment_id"]

    def test_rows_without_observed_peak_are_skipped(self):
        assignments = untargeted_matches_to_peak_assignments(
            self._matches_df(),
            # Only pA was fed to the search, so pB's row has no peak to own.
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        assert [a["sample_peak_id"] for a in assignments] == ["pA"]

    def test_formula_formatter_is_applied(self):
        assignments = untargeted_matches_to_peak_assignments(
            self._matches_df(),
            self._peaks_df(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            formula_formatter=lambda formula: f"fmt({formula})",
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}
        assert by_peak["pA"]["assigned_formula"] == "fmt(C5H10O2)"
        assert by_peak["pA"]["alternatives"][0]["assigned_formula"] == ("fmt(C4H8N2O)")

    def test_nan_mz_error_falls_back_to_composition_error(self):
        # A NaN mz_error_ppm (present column, no isotope-envelope error for this
        # row) must fall back to composition_error_ppm, not collapse the score.
        matches_df = pd.DataFrame(
            [
                {
                    "mz": 100.1,
                    "formula": "C5H10O2",
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": float("nan"),
                    "composition_error_ppm": 2.0,
                    "intensity_error": 0.1,
                    "other_candidates": "",
                }
            ]
        )
        assignments = untargeted_matches_to_peak_assignments(
            matches_df,
            self._one_peak_df("pA", 100.1, 5000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            mechanism_id_by_notation={"[M+H]+": "mech1"},
        )
        assert len(assignments) == 1
        # score = (1 - 0.1) * (1 - 2.0/100), not 0 from a collapsed mz term.
        assert assignments[0]["fit_score"] == pytest.approx(0.9 * 0.98)
        assert assignments[0]["tier"] == TIER_ASSIGNED

    def test_ionization_placeholder_formula_is_skipped(self):
        # The finder emits "()" for reagent/ionization peaks; it is not a
        # molecular formula and must not be persisted as one.
        matches_df = pd.DataFrame(
            [
                {
                    "mz": 19.018,
                    "formula": "()",
                    "ion": "H3O+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 1.0,
                    "intensity_error": 0.0,
                    "other_candidates": "",
                }
            ]
        )
        assignments = untargeted_matches_to_peak_assignments(
            matches_df,
            self._one_peak_df("pR", 19.018, 1000.0),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        assert assignments == []


class TestAnIsotopologueBelongsToAnM0:
    """An isotopologue row is written by the monoisotopic row that claims it.

    The ledger's owner link is what says a peak is part of an envelope, so an
    isotopologue with nobody to point at states a claim about an ion the ledger
    never commits. It is not written; its peak stays unassigned, which is what
    it is.
    """

    def _pair(self, *, m0_mz: float, child_mz: float, m0_formula="C5H10O2"):
        """One ion's M0 and its 13C line, as the finder reports them."""
        return pd.DataFrame(
            [
                {
                    "mz": m0_mz,
                    "formula": m0_formula,
                    "ion": "C5H11O2+",
                    "isotope_label": "M0",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 1.0,
                    "intensity_error": 0.05,
                    "other_candidates": "",
                },
                {
                    "mz": child_mz,
                    "formula": m0_formula,
                    "ion": "[13C]C4H11O2+",
                    "isotope_label": "13C",
                    "ionization_mechanism": "[M+H]+",
                    "mz_error_ppm": 1.5,
                    "intensity_error": 0.1,
                    "other_candidates": "",
                },
            ]
        )

    def _peaks(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "sample_peak_id": ["pA", "pB"],
                "mz": [100.1, 101.1033],
                "intensity": [5000.0, 300.0],
            }
        )

    def test_an_isotopologue_whose_ion_won_no_peak_is_not_written(self):
        # The finder reported the 13C line but not the M0 it belongs to - the
        # monoisotopic line failed the envelope's intensity test, or another
        # candidate took its peak. Before, the child was written with a null
        # owner; the reference engines' ledgers show the same peaks as ordinary
        # isotopologues, and a row that names no owner cannot be read as one.
        assignments = untargeted_matches_to_peak_assignments(
            self._pair(m0_mz=100.1, child_mz=101.1033).iloc[1:],
            self._peaks(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        assert assignments == []

    def test_the_isotopologue_is_written_when_its_m0_is(self):
        assignments = untargeted_matches_to_peak_assignments(
            self._pair(m0_mz=100.1, child_mz=101.1033),
            self._peaks(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}
        assert by_peak["pB"]["role"] == ROLE_ISO_CHILD
        assert (
            by_peak["pB"]["owner_peak_assignment_id"]
            == by_peak["pA"]["peak_assignment_id"]
        )

    def test_an_m0_reported_after_its_isotopologue_still_owns_it(self):
        # For a bromine- or chlorine-rich envelope the finder reports the most
        # abundant isotopologue first, and the monoisotopic line can sit at a
        # lower m/z than an isotopologue already seen. Ownership is therefore
        # settled in a second pass, not as the rows arrive.
        rows = self._pair(m0_mz=100.1, child_mz=101.1033)
        assignments = untargeted_matches_to_peak_assignments(
            rows.iloc[::-1].reset_index(drop=True),
            self._peaks(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}
        assert (
            by_peak["pB"]["owner_peak_assignment_id"]
            == by_peak["pA"]["peak_assignment_id"]
        )

    def test_a_peak_another_pass_claimed_gets_no_row(self):
        # The whole peak list is pattern context now, so the search sees peaks
        # the reagent and artifact pre-passes and Stage A already own. They are
        # context, not territory: the ledger holds one row per peak.
        assignments = untargeted_matches_to_peak_assignments(
            self._pair(m0_mz=100.1, child_mz=101.1033),
            self._peaks(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            excluded_peak_ids={"pB"},
        )
        assert [a["sample_peak_id"] for a in assignments] == ["pA"]

    def test_excluding_the_m0_takes_its_isotopologues_with_it(self):
        # Stage A owns the monoisotopic peak, so that ion's envelope is Stage
        # A's to write. A Stage B isotopologue left behind would claim the peak
        # for an ion this stage never committed.
        assignments = untargeted_matches_to_peak_assignments(
            self._pair(m0_mz=100.1, child_mz=101.1033),
            self._peaks(),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            excluded_peak_ids={"pA"},
        )
        assert assignments == []


class TestBuildUnassigned:
    def test_every_leftover_peak_gets_a_placeholder_row(self):
        peaks_df = pd.DataFrame(
            {
                "sample_peak_id": ["p9", "p10"],
                "mz": [55.05, 56.06],
                "intensity": [12.0, 0.0],
            }
        )
        rows = build_unassigned_assignments(peaks_df, "sample1", "run1")

        assert len(rows) == 2
        for row in rows:
            assert row["role"] == ROLE_UNASSIGNED
            assert row["tier"] == TIER_UNASSIGNED
            assert row["source"] is None
            assert row["assigned_formula"] is None
            assert row["peak_assignment_run_id"] == "run1"
            assert row["sample_item_id"] == "sample1"
        assert rows[0]["sample_peak_id"] == "p9"
        assert rows[0]["sample_peak_mz"] == pytest.approx(55.05)


_REF_IDENTITIES = [
    {
        "name": "Pinonic acid",
        "source": "pinene-tracers",
        "license": "custom",
        "inchikey": None,
        "source_native_id": "473-72-3",
        "xrefs": {"cas": "473-72-3"},
    }
]


def _reference_row(**kwargs) -> dict:
    """A Stage A match row sourced from the reference mirror (no curated target)."""
    row = _isotope_row(target_compound_id=None, **kwargs)
    row["reference_identities"] = _REF_IDENTITIES
    return row


#: Dinitrophenol: a cited list's compound whose aromatic H/C and DBE/C sit just
#: outside ambient air's windows.
_DINITROPHENOL = "C6H4N2O5"


def _dinitrophenol(reference: bool) -> dict:
    """Its Stage A row, from a reference list or from the target library."""
    fields = dict(
        target_isotope_id="dnp-mono",
        target_ion_id="dnp-ion",
        compound_formula=_DINITROPHENOL,
        ion_formula="C6H3N2O5-",
        mz=183.0047,
        relative_abundance=1.0,
        sample_peak_id="p1",
        match_score=0.95,
        ionization="[M-H]-",
    )
    if reference:
        return _reference_row(**fields)
    return _isotope_row(target_compound_id="cmp-dnp", **fields)


class TestAListedNeutralIsSparedTheWindows:
    """Decision MAS-1280: Stage A grades a neutral a reference list names on the
    universal bands alone inside a run's windows, and one only the target
    library names in them (``formula_shape.GradedRun.listed``)."""

    def test_the_names_are_the_reference_mirrors(self):
        frame = pd.DataFrame(
            [
                _dinitrophenol(reference=True),
                _isotope_row(
                    target_isotope_id="glc",
                    target_ion_id="glc-ion",
                    target_compound_id="cmp-glc",
                    compound_formula="C6H12O6",
                    ion_formula="C6H11O6-",
                    mz=179.0561,
                    relative_abundance=1.0,
                    sample_peak_id="p2",
                ),
            ]
        )
        assert reference_named(frame) == {_DINITROPHENOL}
        assert reference_named(pd.DataFrame()) == frozenset()
        assert reference_named(None) == frozenset()  # a pass that scored no frame
        ions = {
            (_DINITROPHENOL, "im-1"): ListedIon("cmp-dnp", _REF_IDENTITIES),
            ("C6H12O6", "im-1"): ListedIon("cmp-glc", None),
        }
        assert reference_named(ions) == {_DINITROPHENOL}

    def test_stage_a_spares_the_neutrals_its_own_frame_lists(self):
        def plausibility(reference: bool) -> float:
            [row] = invert_matches_to_peak_assignments(
                pd.DataFrame([_dinitrophenol(reference)]),
                "s1",
                "run1",
                CANDIDATE,
                ASSIGNED,
            )
            return row["provenance"]["plausibility"]

        bare = round(formula_plausibility(_DINITROPHENOL), 4)
        with graded_in(AMBIENT_AIR.ratio_windows()):
            assert plausibility(reference=True) == bare
            assert plausibility(reference=False) < bare
            # The run's own block is left as it was: the frame's names are
            # this pass's alone.
            assert graded_run().listed == frozenset()

    def test_stage_a_spares_a_target_row_whose_provenance_names_a_list(self):
        # The lists name the target's neutral only through an ion with no
        # match, or through one Stage A left out of its frame for reaching no
        # peak (MAS-1282). Either way the row's provenance carries the lists'
        # names, and the arbitration spares the names its provenance reads.
        unmatched = _reference_row(
            target_isotope_id="dnp-cl-mono",
            target_ion_id="dnp-cl-ion",
            compound_formula=_DINITROPHENOL,
            ion_formula="C6H4N2O5Cl-",
            mz=218.9814,
            relative_abundance=1.0,
            sample_peak_id="",
            sample_peak_intensity=0.0,
            ionization="[M+Cl]-",
        )

        def row(frame, **names) -> dict:
            [row] = invert_matches_to_peak_assignments(
                pd.DataFrame(frame), "s1", "run1", CANDIDATE, ASSIGNED, **names
            )
            return row

        bare = round(formula_plausibility(_DINITROPHENOL), 4)
        target = _dinitrophenol(reference=False)
        with graded_in(AMBIENT_AIR.ratio_windows()):
            assert row([target])["provenance"]["plausibility"] < bare
            for spared in (
                row([target, unmatched]),
                row([target], reference_identities={_DINITROPHENOL: _REF_IDENTITIES}),
            ):
                assert spared["target_compound_id"] == "cmp-dnp"
                assert spared["provenance"]["reference_identities"] == _REF_IDENTITIES
                assert spared["provenance"]["plausibility"] == bare


class TestReferenceStageAInversion:
    """Reference-sourced Stage A winners: identity in provenance, null target FKs."""

    def test_reference_winner_persists_identity_and_nulls_target_fks(self):
        df = pd.DataFrame(
            [
                _reference_row(
                    target_isotope_id="refiso1",
                    target_ion_id="refion1",  # synthetic - must not persist as FK
                    compound_formula="C10H16O3",
                    ion_formula="C10H15O3",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                    ionization="[M-H]-",
                )
            ]
        )
        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )
        assert assignment["source"] == SOURCE_DATABASE
        assert assignment["assigned_formula"] == "C10H16O3"
        # Reference winners carry no curated target linkage...
        assert assignment["target_compound_id"] is None
        assert assignment["target_ion_id"] is None
        # ...but their one-to-many identity rides in provenance.
        assert assignment["provenance"]["reference_identities"] == _REF_IDENTITIES
        # JSON-serializable (the provenance column is JSON).
        json.dumps(assignment["provenance"])

    def test_target_winner_has_no_reference_identities(self):
        df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H11O6",
                    mz=179.0561,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                    ionization="[M-H]-",
                )
            ]
        )
        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )
        assert assignment["target_compound_id"] == "cmp1"
        assert assignment["target_ion_id"] == "ion1"
        assert "reference_identities" not in assignment["provenance"]

    def test_reference_beats_target_on_same_peak_and_target_is_alternative(self):
        df = pd.DataFrame(
            [
                _reference_row(
                    target_isotope_id="refiso1",
                    target_ion_id="refion1",
                    compound_formula="C10H16O3",
                    ion_formula="C10H15O3",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                    ionization="[M-H]-",
                    ionization_mechanism_id="mech-deprot",
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion2",
                    target_compound_id="cmp2",
                    compound_formula="C9H12N2O2",
                    ion_formula="C9H11N2O2",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.60,
                    ionization="[M-H]-",
                    ionization_mechanism_id="mech-deprot",
                ),
            ]
        )
        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )
        # Higher-scoring reference candidate owns the peak, with identity.
        assert assignment["assigned_formula"] == "C10H16O3"
        assert assignment["target_ion_id"] is None
        assert assignment["provenance"]["reference_identities"] == _REF_IDENTITIES
        # The curated target drops to alternatives, keeping its own ids.
        alt = assignment["alternatives"][0]
        assert alt["assigned_formula"] == "C9H12N2O2"
        assert alt["target_ion_id"] == "ion2"
        # Both candidates were scored deprotonated, and the alternative says so:
        # the id comes off the mechanism column, not the "[M-H]-" notation beside it.
        assert alt["ionization_mechanism_id"] == "mech-deprot"
        # Each is its ion's only isotope, so the runner-up is a main peak too.
        assert alt["isotope_label"] == "M0"

    def test_target_winner_inherits_reference_identity_for_shared_formula(self):
        # Convergence precedence: when the curated target and a reference compound
        # share the winning peak's formula, the target owns the FK but the known
        # name still rides alongside in provenance.
        df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C10H16O3",
                    ion_formula="C10H15O3",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.95,
                    ionization="[M-H]-",
                ),
                _reference_row(
                    target_isotope_id="refiso1",
                    target_ion_id="refion1",
                    compound_formula="C10H16O3",
                    ion_formula="C10H15O3",
                    mz=183.1027,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.80,
                    ionization="[M-H]-",
                ),
            ]
        )
        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )
        # Target owns the curated FK...
        assert assignment["target_compound_id"] == "cmp1"
        assert assignment["target_ion_id"] == "ion1"
        # ...and the reference name rides alongside.
        assert assignment["provenance"]["reference_identities"] == _REF_IDENTITIES


@pytest.mark.parametrize(
    ("written", "identity"),
    [
        ("CH3COOH", "C2H4O2"),
        ("C2H4O2", "C2H4O2"),
        ("NH3", "H3N"),
        ("H2SO4", "H2O4S"),
        ("(HNO3)2", "H2N2O6"),
        ("()", "()"),
        ("H2O6^N2", "H2O6^N2"),
        ("not a formula", "not a formula"),
    ],
)
def test_a_formulas_identity_is_its_composition_in_hill_order(written, identity):
    # An unreadable formula keeps its own text, so it is never merged with another.
    assert formula_identity(written) == identity


class TestALibraryEntryKeepsItsLineHoweverItIsSpelled:
    """A target library holds what a person typed; a reference list holds the
    same neutral in Hill order. Compared as text the two were two hypotheses on
    one peak: the tie between them fell to alphabetical order, so the library's
    ``CH3COOH`` lost its own line to the list's ``C2H4O2``, sat beside it as an
    alternative, and the density rule counted it as a rival. Read as
    compositions they are one reading, and the library's row owns it."""

    def _frame(
        self,
        *,
        library_score: float = 0.9,
        copy_score: float = 0.9,
        copy_mechanism: str = "[M-H]-",
        library_first: bool = False,
        library_formula: str = "CH3COOH",
        copy_formula: str = "C2H4O2",
    ) -> pd.DataFrame:
        library = _isotope_row(
            target_isotope_id="iso1",
            target_ion_id="ion1",
            target_compound_id="acetic",
            compound_formula=library_formula,
            ion_formula="C2H3O2-",
            mz=59.0139,
            relative_abundance=1.0,
            sample_peak_id="p1",
            match_score=library_score,
            ionization="[M-H]-",
        )
        copy = _reference_row(
            target_isotope_id="refiso1",
            target_ion_id="refion1",
            compound_formula=copy_formula,
            ion_formula="C2H3O2-",
            mz=59.0139,
            relative_abundance=1.0,
            sample_peak_id="p1",
            match_score=copy_score,
            ionization=copy_mechanism,
        )
        return pd.DataFrame([library, copy] if library_first else [copy, library])

    def _invert(self, df: pd.DataFrame) -> dict:
        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )
        return assignment

    @pytest.mark.parametrize("library_first", [False, True])
    @pytest.mark.parametrize(
        ("library_formula", "copy_formula"),
        [("CH3COOH", "C2H4O2"), ("C2H4O2", "CH3COOH")],
    )
    def test_the_library_entry_keeps_its_line_over_the_lists_copy(
        self, library_first, library_formula, copy_formula
    ):
        assignment = self._invert(
            self._frame(
                library_first=library_first,
                library_formula=library_formula,
                copy_formula=copy_formula,
            )
        )

        assert assignment["target_compound_id"] == "acetic"
        assert assignment["assigned_formula"] == library_formula
        # The list's names still ride along on the library's row.
        assert assignment["provenance"]["reference_identities"] == _REF_IDENTITIES

    def test_the_lists_copy_is_no_rival(self):
        assignment = self._invert(self._frame())

        provenance = assignment["provenance"]
        assert provenance["n_candidates"] == 1
        assert provenance["candidate_density"] == 1
        assert provenance["is_tie"] is False
        assert provenance["confidence"] == pytest.approx(1.0)
        assert assignment["alternatives"] is None

    def test_a_copy_that_fits_a_shade_better_does_not_take_the_line(self):
        assignment = self._invert(self._frame(library_score=0.90, copy_score=0.92))

        assert assignment["target_compound_id"] == "acetic"

    def test_two_library_entries_spelling_one_neutral_are_one_reading(self):
        # Two lists attached to one batch can hold the same compound written two
        # ways; neither is the other's alternative or its rival.
        df = pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso1",
                    target_ion_id="ion1",
                    target_compound_id="urea-monitor",
                    compound_formula="CON2H4",
                    ion_formula="CH5N2O+",
                    mz=61.0396,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                ),
                _isotope_row(
                    target_isotope_id="iso2",
                    target_ion_id="ion2",
                    target_compound_id="urea-calibrants",
                    compound_formula="CH4N2O",
                    ion_formula="CH5N2O+",
                    mz=61.0396,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                ),
            ]
        )

        assignment = self._invert(df)

        assert assignment["alternatives"] is None
        assert assignment["provenance"]["n_candidates"] == 1
        assert assignment["provenance"]["candidate_density"] == 1

    def test_the_lists_reading_through_another_mechanism_is_not_a_copy(self):
        # Another mechanism makes another ion, so the list's row is a reading of
        # its own and competes on its evidence as before.
        assignment = self._invert(
            self._frame(library_score=0.90, copy_score=0.95, copy_mechanism="[M+NO3]-")
        )

        assert assignment["target_compound_id"] is None
        assert assignment["assigned_formula"] == "C2H4O2"
        assert assignment["alternatives"][0]["target_compound_id"] == "acetic"


class TestALabelledIonCountsFromItsLabel:
    """A labelled reagent's atom is written in brackets like any substituted
    isotope, so the brackets alone cannot find a labelled ion's M0. The ion is
    measured by its labelled line; the formula without a bracket is the
    reagent's unlabelled remainder one mass unit below, a line of a few
    percent. Read as the M0, it put the labelled line at "M+1" and, where the
    remainder found no peak of its own, left the ion's main line an
    isotopologue of nothing."""

    ION = "C9H16O7^N-"

    def _row(self, isotope_id, isotope_formula, mz, abundance, peak_id) -> dict:
        return {
            **_isotope_row(
                target_isotope_id=isotope_id,
                target_ion_id="ion1",
                target_compound_id="cmp1",
                compound_formula="C9H16O4",
                ion_formula=self.ION,
                mz=mz,
                relative_abundance=abundance,
                sample_peak_id=peak_id,
                sample_peak_intensity=1000.0 if peak_id else 0.0,
                ionization="[M+[15N]O3]-",
            ),
            "target_isotope_formula": isotope_formula,
        }

    def _family(self, *, remainder_peak: str) -> pd.DataFrame:
        return pd.DataFrame(
            [
                self._row("iso-14n", "C9H16NO7-", 250.0932, 0.0204, remainder_peak),
                self._row("iso-15n", "[15N]C9H16O7-", 251.0903, 1.0, "p1"),
                self._row("iso-13c", "[13C][15N]C8H16O7-", 252.0936, 0.0997, "p2"),
            ]
        )

    def test_the_labelled_line_is_the_m0(self):
        assignments = invert_matches_to_peak_assignments(
            self._family(remainder_peak="p0"), "sample1", "run1", CANDIDATE, ASSIGNED
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}

        main = by_peak["p1"]
        assert (main["role"], main["isotope_label"]) == (ROLE_M0, "M0")
        assert main["isotope_formula"] == "[15N]C9H16O7-"
        for peak, label in (("p0", "M-1"), ("p2", "M+1")):
            assert by_peak[peak]["role"] == ROLE_ISO_CHILD
            assert by_peak[peak]["isotope_label"] == label
            assert (
                by_peak[peak]["owner_peak_assignment_id"] == main["peak_assignment_id"]
            )

    def test_a_remainder_with_no_peak_leaves_the_ion_whole(self):
        # The remainder is 2% of the labelled line, so on most ions it finds no
        # peak. Read as the M0, it made the ion's main line an isotopologue
        # whose M0 won nothing, which is a row the engine does not write.
        assignments = invert_matches_to_peak_assignments(
            self._family(remainder_peak=""), "sample1", "run1", CANDIDATE, ASSIGNED
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}

        assert set(by_peak) == {"p1", "p2"}
        assert by_peak["p1"]["role"] == ROLE_M0
        assert (
            by_peak["p2"]["owner_peak_assignment_id"]
            == by_peak["p1"]["peak_assignment_id"]
        )

    def test_the_labels_are_read_off_the_ion_formula(self):
        assert labelled_isotopes(self.ION) == {"[15N]": 1}
        assert labelled_isotopes("C5H8O8^N2-") == {"[15N]": 2}
        assert labelled_isotopes("C6H13O6+") == {}
        assert labelled_isotopes(None) == {}

    def test_every_labelled_atom_is_at_its_label(self):
        # Two labelled atoms: the line with one of them unlabelled is the M-1.
        ion = "C5H8O8^N2-"
        rows = pd.DataFrame(
            [
                {"mz": 250.0, "target_isotope_formula": "C5H8N2O8-"},
                {"mz": 251.0, "target_isotope_formula": "[15N]C5H8NO8-"},
                {"mz": 252.0, "target_isotope_formula": "[15N]2C5H8O8-"},
            ]
        ).assign(target_ion_formula=ion)

        assert monoisotopic_row(rows)["target_isotope_formula"] == "[15N]2C5H8O8-"

    def test_a_merged_low_resolution_line_is_the_m0_when_it_holds_it(self):
        # At a low resolution the labelled line and the remainder's 13C line,
        # 6 mDa apart, are one line, and the generator names both.
        rows = pd.DataFrame(
            [
                {"mz": 250.0932, "target_isotope_formula": "C9H16NO7-"},
                {
                    "mz": 251.0930,
                    "target_isotope_formula": "[15N]C9H16O7-/[13C]C8H16NO7-",
                },
            ]
        ).assign(target_ion_formula=self.ION)

        assert monoisotopic_row(rows)["mz"] == 251.0930

    def test_without_the_ion_formula_the_line_without_a_bracket_stands(self):
        rows = pd.DataFrame(
            [
                {"mz": 238.7537, "target_isotope_formula": "[81Br]Br2-"},
                {"mz": 236.7558, "target_isotope_formula": "Br3-"},
            ]
        )

        assert monoisotopic_row(rows)["target_isotope_formula"] == "Br3-"


class TestTheCandidateDensityOnAStageARow:
    """Step 2.4: the count of formulas the peak's evidence could not separate
    from the committed one belongs to the peak the ION was searched at.

    Stage A writes one provenance blob per row of a winner's envelope, so
    without this the isotopologues of every curated identity carried the count
    their PARENT earned - 245 of them on the assignment gate, against the
    schema's "null on an isotopologue"."""

    @staticmethod
    def _family() -> pd.DataFrame:
        """One curated identity claiming its M0 and its M+1."""
        return pd.DataFrame(
            [
                _isotope_row(
                    target_isotope_id="iso-m0",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=181.0707,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                ),
                _isotope_row(
                    target_isotope_id="iso-m1",
                    target_ion_id="ion1",
                    target_compound_id="cmp1",
                    compound_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    mz=182.0740,
                    relative_abundance=0.066,
                    sample_peak_id="p2",
                ),
            ]
        )

    def test_the_main_row_carries_it_and_the_isotopologue_does_not(self):
        assignments = invert_matches_to_peak_assignments(
            self._family(), "sample1", "run1", CANDIDATE, ASSIGNED
        )
        by_peak = {a["sample_peak_id"]: a for a in assignments}

        assert by_peak["p1"]["role"] == ROLE_M0
        assert by_peak["p1"]["provenance"]["candidate_density"] == 1

        assert by_peak["p2"]["role"] == ROLE_ISO_CHILD
        assert "candidate_density" not in by_peak["p2"]["provenance"]

    def test_the_isotopologue_keeps_the_rest_of_its_provenance(self):
        # Only the density is withheld: an isotopologue still records the evidence
        # its tier was read off and the plausibility of the formula it carries.
        assignments = invert_matches_to_peak_assignments(
            self._family(), "sample1", "run1", CANDIDATE, ASSIGNED
        )
        isotopologue = next(a for a in assignments if a["sample_peak_id"] == "p2")
        assert isotopologue["provenance"]["evidence"] is not None
        assert isotopologue["provenance"]["plausibility"] == 1.0
        assert isotopologue["provenance"]["n_candidates"] == 1

    def test_the_count_is_around_the_formula_the_row_commits(self):
        # Two curated identities on one peak, the second fitting better but
        # implausible: the arbitration ranks the plausible one first and that is
        # what the row commits, so the count is taken around it.
        rows = self._family().to_dict("records")
        rows.append(
            _isotope_row(
                target_isotope_id="iso-other",
                target_ion_id="ion2",
                target_compound_id="cmp2",
                compound_formula="C6H17NO4",  # over-saturated: plausibility 0
                ion_formula="C6H18NO4+",
                mz=181.0707,
                relative_abundance=1.0,
                sample_peak_id="p1",
                match_score=0.99,
            )
        )
        assignments = invert_matches_to_peak_assignments(
            pd.DataFrame(rows), "sample1", "run1", CANDIDATE, ASSIGNED
        )
        main = next(a for a in assignments if a["sample_peak_id"] == "p1")
        assert main["assigned_formula"] == "C6H12O6"
        # The rival has no evidence at all, so nothing ties the commit.
        assert main["provenance"]["candidate_density"] == 1
        assert main["provenance"]["n_candidates"] == 2


class TestTheBaseSnrOnAStageARow:
    """MAS-1272: a reading Stage A's election writes - a list's, or a given one
    the batch measured - records its peak's S/N as the search's row does
    (``provenance.base_snr``, the finder's ``pattern_base_snr``): the S/N of the
    ion's monoisotopic peak, on every row of its envelope, rounded as the
    search rounds it. A file with none, or one that is not finite and
    positive, records none, and the series floor fails open on it."""

    @staticmethod
    def _family(m0_snr, m1_snr=80.0) -> pd.DataFrame:
        rows = [
            _isotope_row(
                target_isotope_id="iso-m0",
                target_ion_id="ion1",
                target_compound_id="cmp1",
                compound_formula="C6H12O6",
                ion_formula="C6H13O6+",
                mz=181.0707,
                relative_abundance=1.0,
                sample_peak_id="p1",
            ),
            _isotope_row(
                target_isotope_id="iso-m1",
                target_ion_id="ion1",
                target_compound_id="cmp1",
                compound_formula="C6H12O6",
                ion_formula="C6H13O6+",
                mz=182.0741,
                relative_abundance=0.066,
                sample_peak_id="p2",
            ),
        ]
        frame = pd.DataFrame(rows)
        if m0_snr is not None:
            frame["signal_to_noise"] = [m0_snr, m1_snr]
        return frame

    def _by_peak(self, frame):
        return {
            a["sample_peak_id"]: a
            for a in invert_matches_to_peak_assignments(
                frame, "sample1", "run1", CANDIDATE, ASSIGNED
            )
        }

    def test_every_row_of_the_envelope_records_its_m0_peak_s_snr(self):
        by_peak = self._by_peak(self._family(3.456))
        assert by_peak["p1"]["role"] == ROLE_M0
        assert by_peak["p2"]["role"] == ROLE_ISO_CHILD
        # The isotopologue records its ion's peak, not its own, as the
        # search's copy of its ion's row does.
        assert by_peak["p1"]["provenance"]["base_snr"] == 3.46
        assert by_peak["p2"]["provenance"]["base_snr"] == 3.46

    @pytest.mark.parametrize("snr", [None, float("nan"), float("inf"), 0.0, -2.0])
    def test_a_peak_with_no_usable_snr_records_none(self, snr):
        by_peak = self._by_peak(self._family(snr))
        for row in by_peak.values():
            assert "base_snr" not in row["provenance"]

    def test_the_lookup_reads_one_value_per_ion(self):
        references = pd.DataFrame(
            {
                "target_ion_id": ["a", "b", "c"],
                "signal_to_noise": [12.345, float("nan"), 0.0],
            }
        )
        assert base_snr_by_ion(references) == {"a": 12.35}
        assert base_snr_by_ion(references.drop(columns="signal_to_noise")) == {}


class TestTheRivalsACapLeavesOut:
    """A row counts the rival formulas the cap on its stored alternatives cut
    (``RIVALS_PAST_CAP``), which the identification level reads: a rival the
    row does not store is one no test can be shown to have excluded."""

    def test_the_count_is_of_distinct_rival_formulas_left_unstored(self):
        row = {"assigned_formula": "C6H12O6", "provenance": {}}
        entries = [
            {"assigned_formula": "C7H16O5"},
            {"assigned_formula": "C8H8O4"},
            # Cut, but still listed through another entry: not unstored.
            {"assigned_formula": "C7H16O5", "ionization_mechanism_id": "im-nh4"},
            # The row's own formula, and a reading of its own ion: no rivals.
            {"assigned_formula": "H12C6O6"},
            {"assigned_formula": "C5H8O5", "same_ion": True},
            {"assigned_formula": "C9H10O3"},
            {"assigned_formula": "C9H10O3"},
        ]

        kept = cap_alternatives(row, entries, 2)

        assert kept == entries[:2]
        assert row["provenance"][RIVALS_PAST_CAP] == 1

    def test_the_count_accumulates_over_the_cuts_a_row_meets(self):
        row = {"assigned_formula": "C6H12O6", "provenance": {RIVALS_PAST_CAP: 2}}

        cap_alternatives(row, [{"assigned_formula": "C7H16O5"}], 0)

        assert row["provenance"][RIVALS_PAST_CAP] == 3

    def test_a_cap_that_cuts_no_rival_writes_nothing(self):
        row = {"assigned_formula": "C6H12O6"}

        kept = cap_alternatives(row, [{"assigned_formula": "C7H16O5"}], 5)

        assert kept == [{"assigned_formula": "C7H16O5"}]
        assert "provenance" not in row
        assert cap_alternatives(row, [], 5) is None

    def test_a_stage_a_row_counts_the_contenders_past_its_cap(self):
        contenders = [
            ("C6H12O6", "C6H13O6+"),
            ("C7H14O6", "C7H15O6+"),
            ("C8H16O6", "C8H17O6+"),
            ("C9H18O6", "C9H19O6+"),
        ]
        rows = [
            _isotope_row(
                target_isotope_id=f"iso{i}",
                target_ion_id=f"ion{i}",
                target_compound_id=f"cmp{i}",
                compound_formula=compound_formula,
                ion_formula=ion_formula,
                mz=181.0707,
                relative_abundance=1.0,
                sample_peak_id="p1",
                match_score=0.9 - i * 0.05,
            )
            for i, (compound_formula, ion_formula) in enumerate(contenders)
        ]

        [capped] = invert_matches_to_peak_assignments(
            pd.DataFrame(rows),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            max_alternatives=2,
        )
        [whole] = invert_matches_to_peak_assignments(
            pd.DataFrame(rows),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            max_alternatives=5,
        )

        assert capped["provenance"][RIVALS_PAST_CAP] == 1
        assert RIVALS_PAST_CAP not in whole["provenance"]
        # A Stage A row is capped as before the untargeted split.
        assert FORMULA_ONLY_PAST_CAP not in capped["provenance"]
        assert CONTENDERS_PAST_CAP not in capped["provenance"]

    def test_a_stage_a_row_counts_no_reading_of_its_own_formula_or_ion(self):
        # Past the cap of one: the winner's own formula through another
        # mechanism, another formula read as the winner's own ion, and one
        # rival. Only the rival is counted, as `shortlist()` would list only it.
        contenders = [
            ("C6H12O6", "C6H13O6+", "[M+H]+", 0.9),
            ("C7H14O6", "C7H15O6+", "[M+H]+", 0.85),
            ("C6H12O6", "C6H16NO6+", "[M+NH4]+", 0.8),
            ("C6H9O5", "C6H13O6+", "[M+NH4]+", 0.75),
            ("C8H16O6", "C8H17O6+", "[M+H]+", 0.7),
        ]
        rows = [
            _isotope_row(
                target_isotope_id=f"iso{i}",
                target_ion_id=f"ion{i}",
                target_compound_id=f"cmp{i}",
                compound_formula=compound_formula,
                ion_formula=ion_formula,
                mz=181.0707,
                relative_abundance=1.0,
                sample_peak_id="p1",
                match_score=score,
                ionization=ionization,
            )
            for i, (compound_formula, ion_formula, ionization, score) in enumerate(
                contenders
            )
        ]

        [capped] = invert_matches_to_peak_assignments(
            pd.DataFrame(rows),
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            max_alternatives=1,
        )

        assert capped["assigned_formula"] == "C6H12O6"
        assert [a["assigned_formula"] for a in capped["alternatives"]] == ["C7H14O6"]
        assert capped["provenance"][RIVALS_PAST_CAP] == 1

    def test_a_stage_b_row_counts_the_shortlist_past_its_cap(self):
        row = {
            "mz": 100.1,
            "formula": "C5H10O2",
            "ion": "C5H11O2+",
            "isotope_label": "M0",
            "ionization_mechanism": "[M+H]+",
            "mz_error_ppm": 2.0,
            "intensity_error": 0.1,
            "other_candidates": "C4H8N2O, C6H14N, C3H6O3",
            "neutral_mass": 102.068,
            "unsaturation": 1.0,
        }
        peaks = pd.DataFrame(
            {"sample_peak_id": ["pA"], "mz": [100.1], "intensity": [5000.0]}
        )

        [capped] = untargeted_matches_to_peak_assignments(
            pd.DataFrame([row]),
            peaks,
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            max_alternatives=1,
        )
        [whole] = untargeted_matches_to_peak_assignments(
            pd.DataFrame([row]), peaks, "sample1", "run1", CANDIDATE, ASSIGNED
        )

        assert [alt["assigned_formula"] for alt in capped["alternatives"]] == [
            "C4H8N2O"
        ]
        assert capped["provenance"][RIVALS_PAST_CAP] == 2
        assert RIVALS_PAST_CAP not in whole["provenance"]
        # Both cut entries are formula-only: no pass measured them.
        assert capped["provenance"][FORMULA_ONLY_PAST_CAP] == 2
        assert CONTENDERS_PAST_CAP not in capped["provenance"]
        assert FORMULA_ONLY_PAST_CAP not in whole["provenance"]

    def test_a_stage_b_row_tells_a_cut_contender_from_a_cut_shortlist_name(self):
        # Two readings on one peak: the loser, another formula's line there,
        # is a contender with its own fit; the winner's shortlist names one
        # more formula. A cap of none cuts both.
        winner = {
            "mz": 100.1,
            "formula": "C5H10O2",
            "ion": "C5H11O2+",
            "isotope_label": "M0",
            "ionization_mechanism": "[M+H]+",
            "mz_error_ppm": 0.5,
            "intensity_error": 0.05,
            "other_candidates": "C6H14N",
        }
        loser = {
            "mz": 100.1,
            "formula": "C4H6O3",
            "ion": "C4H7O3+",
            "isotope_label": "13C",
            "ionization_mechanism": "[M+H]+",
            "mz_error_ppm": 20.0,
            "intensity_error": 0.5,
        }
        peaks = pd.DataFrame(
            {"sample_peak_id": ["pA"], "mz": [100.1], "intensity": [5000.0]}
        )

        [row] = untargeted_matches_to_peak_assignments(
            pd.DataFrame([winner, loser]),
            peaks,
            "sample1",
            "run1",
            CANDIDATE,
            ASSIGNED,
            max_alternatives=0,
        )

        assert row["assigned_formula"] == "C5H10O2"
        assert row["alternatives"] is None
        provenance = row["provenance"]
        assert provenance[RIVALS_PAST_CAP] == 2
        assert provenance[FORMULA_ONLY_PAST_CAP] == 1
        assert provenance[CONTENDERS_PAST_CAP] == [formula_identity("C4H6O3")]


class TestTheUntargetedCutIsSplitByWhatItsEntriesMeasure:
    """On an untargeted row the cap tells the rivals it cuts apart: a losing
    contender carries its fit and its isotope label, a shortlist name
    neither. Rows of every other source are capped as before."""

    def _entries(self):
        return [
            {"assigned_formula": "C7H16O5", "fit_score": 0.5, "isotope_label": "M0"},
            # Formula-only.
            {"assigned_formula": "C8H8O4"},
            # A contender: an isotope line of another reading.
            {"assigned_formula": "C4H6O3", "fit_score": 0.4, "isotope_label": "13C"},
            # A contender also named by the shortlist: a contender.
            {"assigned_formula": "C9H10O3", "fit_score": 0.3, "isotope_label": "M0"},
            {"assigned_formula": "C9H10O3"},
            # A fit with no label, or a label with no fit, measures nothing.
            {"assigned_formula": "C3H6O3", "fit_score": 0.3},
            {"assigned_formula": "C6H10O5", "isotope_label": "M0"},
            # A measured reading of the row's own ion, and its own formula
            # through another channel: no rivals at all.
            {
                "assigned_formula": "C5H8O5",
                "same_ion": True,
                "fit_score": 0.9,
                "isotope_label": "M0",
            },
            {"assigned_formula": "H12C6O6", "fit_score": 0.8, "isotope_label": "M0"},
        ]

    def test_the_formula_only_and_the_contenders_are_counted_apart(self):
        row = {"assigned_formula": "C6H12O6", "source": "untargeted", "provenance": {}}

        cap_alternatives(row, self._entries(), 1)

        provenance = row["provenance"]
        assert provenance[RIVALS_PAST_CAP] == 5
        assert provenance[FORMULA_ONLY_PAST_CAP] == 3
        assert provenance[CONTENDERS_PAST_CAP] == ["C4H6O3", "C9H10O3"]

    def test_they_accumulate_over_the_cuts_a_row_meets(self):
        row = {
            "assigned_formula": "C6H12O6",
            "source": "untargeted",
            "provenance": {
                RIVALS_PAST_CAP: 2,
                FORMULA_ONLY_PAST_CAP: 1,
                CONTENDERS_PAST_CAP: ["C2H4O2", "C9H10O3"],
            },
        }

        cap_alternatives(row, self._entries(), 1)

        provenance = row["provenance"]
        assert provenance[RIVALS_PAST_CAP] == 7
        assert provenance[FORMULA_ONLY_PAST_CAP] == 4
        assert provenance[CONTENDERS_PAST_CAP] == ["C2H4O2", "C4H6O3", "C9H10O3"]

    def test_a_cut_of_contenders_alone_counts_no_formula_only_one(self):
        row = {"assigned_formula": "C6H12O6", "source": "untargeted", "provenance": {}}

        cap_alternatives(row, self._entries()[:3], 2)

        assert row["provenance"][RIVALS_PAST_CAP] == 1
        assert FORMULA_ONLY_PAST_CAP not in row["provenance"]
        assert row["provenance"][CONTENDERS_PAST_CAP] == ["C4H6O3"]

    def test_a_row_of_another_source_is_capped_as_before(self):
        row = {"assigned_formula": "C6H12O6", "source": "database", "provenance": {}}

        cap_alternatives(row, self._entries(), 1)

        assert row["provenance"] == {RIVALS_PAST_CAP: 5}


class TestStageACompetesIonsNotFormulas:
    """Two list compounds that make one ion through two channels share its mass
    and its envelope: the spectrum cannot tell them apart, so neither is the
    other's rival. Stage A counts the peak's ions, as the search elects one
    reading per ion before it ranks anything."""

    def _frame(self, *, bromide_score=0.9, acid_score=0.9, rival=None):
        rows = [
            # C10H18O3 through [M+Br]- and C10H19BrO3 through [M-H]-: one ion,
            # C10H18BrO3-.
            _isotope_row(
                target_isotope_id="iso-br",
                target_ion_id="ion-br",
                target_compound_id="cmp-hydroxy",
                compound_formula="C10H18O3",
                ion_formula="C10H18O3Br-",
                mz=265.0445,
                relative_abundance=1.0,
                sample_peak_id="p1",
                match_score=bromide_score,
                ionization="[M+Br]-",
            ),
            _isotope_row(
                target_isotope_id="iso-acid",
                target_ion_id="ion-acid",
                target_compound_id="cmp-bromo",
                compound_formula="C10H19BrO3",
                ion_formula="C10H18BrO3-",
                mz=265.0445,
                relative_abundance=1.0,
                sample_peak_id="p1",
                match_score=acid_score,
                ionization="[M-H]-",
            ),
        ]
        if rival is not None:
            rows.append(
                _isotope_row(
                    target_isotope_id="iso-rival",
                    target_ion_id="ion-rival",
                    target_compound_id="cmp-rival",
                    compound_formula=rival,
                    ion_formula=f"{rival}Br-",
                    mz=265.0445,
                    relative_abundance=1.0,
                    sample_peak_id="p1",
                    match_score=0.9,
                    ionization="[M+Br]-",
                )
            )
        return pd.DataFrame(rows)

    def _invert(self, df):
        [assignment] = invert_matches_to_peak_assignments(
            df,
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
        )
        return assignment

    def test_an_ion_read_through_two_channels_counts_once_in_the_density(self):
        row = self._invert(self._frame())
        provenance = row["provenance"]
        assert provenance["candidate_density"] == 1
        assert provenance["n_candidates"] == 1
        assert provenance["is_tie"] is False
        assert provenance["confidence"] == 1.0

    def test_the_other_reading_stays_on_the_row_as_a_reading_of_its_ion(self):
        row = self._invert(self._frame())
        (other,) = row["alternatives"]
        assert {row["assigned_formula"], other["assigned_formula"]} == {
            "C10H18O3",
            "C10H19BrO3",
        }
        assert other["same_ion"] is True

    def test_another_ion_on_the_peak_is_still_a_rival(self):
        row = self._invert(self._frame(rival="C11H22O2"))
        provenance = row["provenance"]
        assert provenance["n_candidates"] == 2
        rival = next(
            alt for alt in row["alternatives"] if alt["assigned_formula"] == "C11H22O2"
        )
        assert "same_ion" not in rival

    def test_a_reading_of_the_ion_past_the_cap_is_not_counted_as_a_rival(self):
        [row] = invert_matches_to_peak_assignments(
            self._frame(rival="C11H22O2"),
            sample_item_id="s1",
            peak_assignment_run_id="run1",
            candidate_threshold=CANDIDATE,
            assigned_threshold=ASSIGNED,
            max_alternatives=0,
        )
        assert row["provenance"][RIVALS_PAST_CAP] == 1


class TestTheSampleShowsThisMolecule:
    """The one test the partner gate, the cross-channel pass and the fragment
    claim read (``engine.shows_molecule``)."""

    NOTATIONS = {"im-h": "[M+H]+", "im-ct": "[M]+.", "im-nh4": "[M+NH4]+"}
    MINOR = frozenset({"[M+NH4]+"})

    def _row(self, **overrides):
        row = {
            "role": ROLE_M0,
            "assigned_formula": "C6H6",
            "ionization_mechanism_id": "im-h",
            "tier": TIER_CANDIDATE,
            "provenance": {},
        }
        row.update(overrides)
        return row

    def _shows(self, row):
        from mascope_backend.api.new.peak_assignments.engine import shows_molecule

        return shows_molecule(row, self.NOTATIONS, self.MINOR)

    @pytest.mark.parametrize("tier", [TIER_ASSIGNED, TIER_CANDIDATE])
    def test_a_mode_channel_row_at_candidate_or_better_shows_it(self, tier):
        assert self._shows(self._row(tier=tier))

    def test_a_row_under_candidate_does_not(self):
        assert not self._shows(self._row(tier=TIER_BELOW_ASSIGNABILITY))

    def test_nor_one_the_mass_gate_holds_under_candidate(self):
        row = self._row(provenance={"mass_gate": {"ceiling": TIER_BELOW_ASSIGNABILITY}})
        assert not self._shows(row)

    def test_nor_an_opportunistic_channel(self):
        assert not self._shows(self._row(ionization_mechanism_id="im-nh4"))

    def test_nor_a_channel_the_run_cannot_name(self):
        assert not self._shows(self._row(ionization_mechanism_id="im-other"))

    def test_nor_an_isotopologue(self):
        assert not self._shows(self._row(role=ROLE_ISO_CHILD))

    def test_nor_a_row_with_no_formula(self):
        assert not self._shows(self._row(assigned_formula=None))
