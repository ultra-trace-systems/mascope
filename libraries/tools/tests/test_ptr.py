"""Proton transfer from hydronium (PTR): the profile, its tables and its calls.

The chemistry is an ion of the air run as a reagent, so most of what is tested
here is a boundary: that a PTR's mode and spectrum are read as PTR's, and that
no other source's are.
"""

from dataclasses import fields

import numpy as np
import pytest

from mascope_tools.composition import profiles as P
from mascope_tools.composition import ptr
from mascope_tools.composition import reagents as R
from mascope_tools.composition.chemistry_detection import (
    DECISION_AMBIGUOUS,
    DECISION_NONE,
    DECISION_PROFILE,
    DetectionRules,
    candidate_profiles,
    detect_chemistry,
)
from mascope_tools.composition.decompositions import profile_channels
from mascope_tools.composition.heuristic_filter import (
    SAME_ION_ALTERNATIVES,
    elect_same_ion_families,
)
from mascope_tools.composition.mechanism_notation import parse_mechanism
from mascope_tools.composition.utils import (
    calculate_mass,
    composition_mass,
    formula_mass,
    parse_composition,
    to_hill_notation,
)


PANEL = ("[M+H]+", "[M+H-H2O]+", "[M+H+H2O]+")

#: The analytes of the brief's list, protonated: what a PTR is run for.
ACETONE, ISOPRENE, TOLUENE = ("C3H7O", 1), ("C5H9", 1), ("C7H9", 1)
MONOTERPENE, MONOTERPENE_81 = ("C10H17", 1), ("C6H9", 1)


def _background(count: int = 40, start: float = 140.0, height: float = 2.0e3):
    """Peaks of no reagent and no listed analyte."""
    return [
        (start + 7.0 * n + 0.0371, height * (0.5 + 0.5 * ((n * 7) % 10) / 10))
        for n in range(count)
    ]


def spectrum(*peaks) -> tuple[np.ndarray, np.ndarray]:
    """``(mz, intensity)`` from ``(m/z or (formula, charge), height)``."""
    rows = sorted(
        (R.ion_mz(*where) if isinstance(where, tuple) else where, float(height))
        for where, height in peaks
    )
    return tuple(np.asarray(column) for column in zip(*rows))


def drift_tube(hydronium: float = 1.0e6, hydrate: float = 1.5e5, *more):
    """A PTR-TOF's spectrum: hydronium over its hydrates, and the analytes."""
    heavy = hydronium * 0.205 / 99.757
    ladder = [
        (("H3O", 1), hydronium),
        (("H3[18O]", 1), heavy),
        (("H5O2", 1), hydrate),
        (("H7O3", 1), hydrate / 30),
        (("O2", 1), 6.0e4),
        (("NO", 1), 6.0e4),
    ]
    analytes = [
        (ACETONE, 1.4e4),
        (ISOPRENE, 5.0e3),
        (TOLUENE, 4.0e3),
        (MONOTERPENE, 6.0e3),
        (MONOTERPENE_81, 5.0e3),
    ]
    return spectrum(
        *(peak for peak in ladder if peak[1] > 0), *analytes, *_background(), *more
    )


def detect(peaks, instrument_type: str = "tof", **kwargs):
    return detect_chemistry(
        *peaks, polarity="+", instrument_type=instrument_type, **kwargs
    )


def _score(found, profile: str) -> float:
    return next(item.score for item in found.evidence if item.profile == profile)


class TestTheTables:
    """The module imports nothing of the package, so what it states by name is
    held to the dataclasses and constants here."""

    @pytest.mark.parametrize(
        ("row", "built"),
        [
            (ptr.SourceIon, R.ReagentCluster),
            (ptr.Channel, R.SecondaryChannel),
            (ptr.Fragment, R.FragmentIon),
            (ptr.Ladder, R.FragmentLadder),
        ],
    )
    def test_a_rows_fields_are_its_dataclasss_in_order(self, row, built):
        names = [field.name for field in fields(built)]
        assert names[: len(row._fields)] == list(row._fields)

    def test_its_words_are_the_registries_own(self):
        for ions in ptr.LIBRARIES.values():
            for ion in ions:
                assert ion.kind in (R.KIND_CLUSTER, R.KIND_ADDUCT)
                assert ion.family in (R.FAMILY_REAGENT, R.FAMILY_AIR)
        for channels in ptr.CHANNELS.values():
            for channel in channels:
                assert channel.when_unobservable == R.UNOBSERVABLE_ON

    def test_every_table_names_a_profile_and_its_ions(self):
        tables = (ptr.LIBRARIES, ptr.CHANNELS, ptr.FRAGMENT_LADDERS, ptr.BARE_REAGENT)
        for table in tables:
            assert set(table) <= set(P.REAGENT_PROFILES)
        for name, shares in ptr.BARE_REAGENT.items():
            anchors = {ion.label for ion in R.reagent_library(name) if ion.anchor}
            assert set(shares) <= anchors

    def test_the_formulas_are_written_as_the_library_writes_them(self):
        """A claim is told from another by its ion's formula as text."""
        for ions in ptr.LIBRARIES.values():
            for ion in ions:
                if "[" not in ion.formula:
                    assert ion.formula == to_hill_notation(
                        dict(parse_composition(ion.formula))
                    )


class TestTheLibrary:
    def test_the_ions_land_where_they_should(self):
        """Yuan et al. (2016) calibrate on five of these by exact mass."""
        ions = {ion.label: ion for ion in R.reagent_library("PTR_H3O")}
        expected = {
            "[H3O]+": 19.0178,
            "[H3^18O]+": 21.0221,
            "[H3O+H2O]+": 37.0284,
            "[H3O+2xH2O]+": 55.0390,
            "[H3O+3xH2O]+": 73.0495,
            "[O2]+.": 31.9893,
            "[NO]+": 29.9974,
        }
        assert {label: ion.mz for label, ion in ions.items()} == pytest.approx(
            expected, abs=1e-4
        )
        air = {label for label, ion in ions.items() if ion.family == R.FAMILY_AIR}
        assert air == {"[O2]+.", "[NO]+"}
        anchors = {label for label, ion in ions.items() if ion.anchor}
        assert anchors == {"[H3O]+", "[H3^18O]+", "[H3O+H2O]+"}

    def test_an_isotope_a_formula_names_keeps_its_mass(self):
        """Hydronium's 18O form read as a composition is hydronium."""
        assert composition_mass(parse_composition("H3[18O]")) == pytest.approx(
            formula_mass("H3O")
        )
        assert formula_mass("H3[18O]") - formula_mass("H3O") == pytest.approx(
            2.004246, abs=1e-6
        )
        # And a formula that names none weighs what it did.
        for formula in ("C16H10", "H^N2O6", "(CH4N2O)2H"):
            assert formula_mass(formula) == composition_mass(parse_composition(formula))

    def test_the_18o_form_is_claimed_where_hydronium_is_not_recorded(self):
        mz, intensity = drift_tube()
        kept = mz > 20.0
        hits, _ = R.match_reagent_clusters(
            R.reagent_library("PTR_H3O"), mz[kept], intensity[kept], claim_ppm=10.0
        )
        labels = {hit.cluster.label for hit in hits if not hit.is_isotopologue}
        assert "[H3^18O]+" in labels and "[H3O]+" not in labels

    def test_the_analytes_of_a_ptr_are_left_to_the_stages(self):
        """Ammonia and nitrous acid among them, which other libraries hold as a
        discharge's ammonium and hydrated NO+."""
        mz, intensity = drift_tube(
            1.0e6, 1.5e5, (("H4N", 1), 2.8e4), (("H2NO2", 1), 3.0e3)
        )
        hits, _ = R.match_reagent_clusters(
            R.reagent_library("PTR_H3O"), mz, intensity, claim_ppm=10.0
        )
        claimed = {round(hit.mz, 3) for hit in hits}
        for ion in (
            ("H4N", 1),
            ("H2NO2", 1),
            ACETONE,
            ISOPRENE,
            TOLUENE,
            MONOTERPENE,
            MONOTERPENE_81,
        ):
            assert round(R.ion_mz(*ion), 3) not in claimed, ion


class TestTheMonoterpeneLadder:
    def test_it_holds_the_one_fragment_no_analyte_shows_alone_on(self):
        (ladder,) = R.fragment_ladders("PTR_H3O")
        assert ladder.parent == "C10H16"
        assert [fragment.formula for fragment in ladder.fragments] == ["C6H9"]

    def test_the_fragment_is_the_charge_transfer_ladders_own(self):
        """One measurement of proton transfer, on both ladders."""
        (ladder,) = R.fragment_ladders("PTR_H3O")
        (other,) = R.fragment_ladders("EASYIC_POS")
        assert ladder.fragments[0] in other.fragments

    @pytest.mark.parametrize(
        ("analyte", "ion"),
        [("toluene", "C7H9"), ("benzene", "C6H7"), ("cyclopentadiene", "C5H7")],
    )
    def test_a_protonated_analyte_is_not_on_it(self, analyte, ion):
        (ladder,) = R.fragment_ladders("PTR_H3O")
        (other,) = R.fragment_ladders("EASYIC_POS")
        assert ion in {fragment.formula for fragment in other.fragments}
        assert ion not in {fragment.formula for fragment in ladder.fragments}, analyte


class TestTheModesFingerprint:
    """The mode's mechanisms: which profile a file is assigned under."""

    def test_the_whole_panel_is_a_ptr(self):
        assert P.detect_reagent_profile(PANEL, "+", "tof") is P.PTR_H3O
        # Whatever the order, the spelling or the instrument.
        panel = ("[M+H2O+H]+", "+H+", "[M+H-H2O]+")
        assert P.detect_reagent_profile(panel, "+", None) is P.PTR_H3O

    @pytest.mark.parametrize("missing", PANEL)
    def test_a_part_of_it_is_not(self, missing):
        rest = [notation for notation in PANEL if notation != missing]
        assert P.detect_reagent_profile(rest, "+", "tof") is P.ESI_POS

    def test_another_source_keeps_its_mode(self):
        """One that runs all three channels beside its own."""
        for notation, profile in (
            ("[M+CH4N2O+H]+", P.UR),
            ("[M]+.", P.EASYIC_POS),
            ("[M+Na]+", P.ESI_POS),
            ("[M+K]+", P.ESI_POS),
            ("[M+NH4]+", P.ESI_POS),
        ):
            found = P.detect_reagent_profile((*PANEL, notation), "+", "orbi")
            assert found is profile, notation

    def test_electron_transfer_on_a_tof_does_not_take_a_ptrs_mode(self):
        """The air's O2+ and NO+ ionize by charge transfer in a drift tube."""
        found = P.detect_reagent_profile((*PANEL, "[M]+."), "+", "tof")
        assert found is P.PTR_H3O

    def test_a_negative_sample_is_never_a_ptrs(self):
        assert P.detect_reagent_profile(PANEL, "-", "tof") is P.ESI_NEG


class TestTheProfile:
    def test_its_grid_holds_what_the_literature_reports(self):
        """The heaviest and the most oxidized a PTR is reported to see: the
        bounds' own works are in docs/dev/chemistry_profiles.md."""
        ranges = P.parse_element_ranges(P.PTR_H3O.element_ranges)
        for formula in (
            "C20H32",  # the diterpenes
            "C10H15NO8",  # a monoterpene's organic nitrate
            "C15H24O6",  # a sesquiterpene's oxidation product
            "C2H6S2",  # dimethyl disulfide
            "C7H5N3O6",  # trinitrotoluene
        ):
            counts = parse_composition(formula)
            for element, count in counts.items():
                low, high = ranges[element]
                assert low <= count <= high, formula
        assert "Si" not in ranges

    def test_it_samples_air_unless_told_otherwise(self):
        assert P.PTR_H3O.default_context == "ambient-air"

    def test_its_solvents_are_analytes(self):
        assert P.PTR_H3O.source_solvents == ()

    def test_a_row_splits_through_its_secondary_channels_only_on_evidence(self):
        """The three channels name the mode; one of them is the grid's."""
        assert profile_channels(P.PTR_H3O) == ["[M+H]+"]

    def test_it_is_found_by_the_names_it_is_called(self):
        for name in ("PTR_H3O", "ptr", "PTR-MS", "h3o+"):
            assert P.get_reagent_profile(name) is P.PTR_H3O


class TestTheSecondaryChannels:
    def test_they_need_a_partner_and_stay_secondary_when_declared(self):
        """Which the shipped mode does: a reading through either stands only
        where the molecule it proposes is seen as itself."""
        channels = R.secondary_channels("PTR_H3O")
        assert [channel.notation for channel in channels] == list(
            P.PTR_H3O.secondary_adducts
        )
        for channel in channels:
            assert channel.needs_partner and channel.declared_stays_secondary

    @pytest.mark.parametrize(
        ("shown", "opened"),
        [
            (("H3O", 1), ["[M+H-H2O]+"]),
            (("H3[18O]", 1), ["[M+H-H2O]+"]),
            (("H5O2", 1), ["[M+H+H2O]+"]),
            (("H7O3", 1), ["[M+H+H2O]+"]),
            ((18.5, None), []),
        ],
    )
    def test_each_is_opened_by_its_own_evidence(self, shown, opened):
        where = shown if shown[1] else shown[0]
        mz, intensity = spectrum((where, 1.0e5), (16.0, 1.0e3), *_background())
        found = R.detect_channels(R.secondary_channels("PTR_H3O"), mz, intensity)
        assert [one.notation for one in found if one.present] == opened

    def test_a_window_above_the_reagent_leaves_them_on(self):
        mz, intensity = spectrum(*_background())
        found = R.detect_channels(R.secondary_channels("PTR_H3O"), mz, intensity)
        assert [(one.present, one.status) for one in found] == [
            (True, R.STATUS_UNOBSERVABLE)
        ] * 2


class TestTheElectionOfAHydrate:
    """Every oxygenated molecule is another one's hydrate, by formula."""

    @staticmethod
    def _reading(formula, mechanism, ion):
        return {
            "formula": formula,
            "ion": ion,
            "ionization_mechanism": mechanism,
            "neutral_mass": calculate_mass(formula=formula),
            "unsaturation": None,
        }

    def test_acetone_is_acetone(self):
        acetone = self._reading("C3H6O", "[M+H]+", "C3H7O+")
        hydrate = self._reading("C3H4", "[M+H+H2O]+", "C3H7O+")
        glycol = self._reading("C3H8O2", "[M+H-H2O]+", "C3H7O+")
        for order in (
            [acetone, hydrate, glycol],
            [glycol, hydrate, acetone],
            [hydrate, acetone, glycol],
        ):
            (elected,) = elect_same_ion_families(order)
            assert elected["formula"] == "C3H6O"
            assert [one["formula"] for one in elected[SAME_ION_ALTERNATIVES]] == [
                "C3H8O2",
                "C3H4",
            ]

    def test_any_other_adduct_still_wins_by_its_mass(self):
        ammonium = self._reading("C3H6O", "[M+NH4]+", "C3H10NO+")
        proton = self._reading("C3H9NO", "[M+H]+", "C3H10NO+")
        (elected,) = elect_same_ion_families([proton, ammonium])
        assert elected["ionization_mechanism"] == "[M+NH4]+"

    def test_a_radical_is_still_the_last_resort(self):
        """Closed shell comes before the water."""
        radical = self._reading("C3H7", "[M+CH3]+", "C4H10+")
        hydrate = self._reading("C2H2", "[M+H+H2O]+", "C4H10+")
        (elected,) = elect_same_ion_families([radical, hydrate])
        assert elected["formula"] == "C2H2"

    @pytest.mark.parametrize(
        ("notation", "expected"),
        [
            ("[M+H+H2O]+", True),
            ("[M+(H2O)2+H]+", True),
            ("[M+H3O]+", True),
            ("[M+H2O+Na]+", True),
            ("[M+H]+", False),
            ("[M+H-H2O]+", False),
            ("[M-H-H2O]-", False),
            ("[M-H3O]-", False),
            ("[M+CH4N2O+H]+", False),
            ("[M+H2O2+H]+", False),
            ("[M]+.", False),
        ],
    )
    def test_what_adds_water(self, notation, expected):
        assert parse_mechanism(notation).adds_water is expected


class TestTheSpectrumsCall:
    def test_the_briefs_list_is_a_ptr(self):
        found = detect(drift_tube())
        assert (found.decision, found.profile) == (DECISION_PROFILE, "PTR_H3O")

    def test_it_competes_on_a_tof_alone(self):
        names = {p.name for p in candidate_profiles("+", "tof")}
        assert "PTR_H3O" in names
        for instrument_type in ("orbi", None):
            names = {p.name for p in candidate_profiles("+", instrument_type)}
            assert "PTR_H3O" not in names
        assert not detect(drift_tube(), "orbi").called

    def test_the_18o_form_speaks_for_a_hydronium_not_recorded(self):
        """A method that starts above m/z 19, its hydrates a quarter of what
        the 18O line says hydronium is."""
        mz, intensity = drift_tube(1.0e6, 2.5e5)
        kept = mz > 20.0
        found = detect((mz[kept], intensity[kept]))
        assert found.profile == "PTR_H3O"

    def test_the_airs_own_water_is_no_call(self):
        """At atmospheric pressure the hydrates out-weigh the bare ion."""
        found = detect(drift_tube(1.0e5, 1.0e6))
        assert found.decision == DECISION_NONE
        assert _score(found, "PTR_H3O") > DetectionRules().min_score
        assert "its hydrates out-weigh the bare ion" in " ".join(found.reasons)

    def test_the_bare_ion_need_only_match_its_hydrates(self):
        assert detect(drift_tube(1.0e6, 0.999e6)).called
        assert not detect(drift_tube(1.0e6, 1.001e6)).called

    def test_a_hydrate_past_the_anchors_counts_too(self):
        """The third hydrate the brightest: water clustered further still."""
        found = detect(drift_tube(1.0e5, 5.0e4, (("H9O4", 1), 1.0e6)))
        assert found.decision == DECISION_NONE

    def test_hydrates_without_the_bare_ion_are_no_call(self):
        mz, intensity = drift_tube()
        kept = mz > 30.0
        found = detect((mz[kept], intensity[kept]))
        assert found.decision == DECISION_NONE
        assert "the bare ion is not in the spectrum" in " ".join(found.reasons)

    @staticmethod
    def _uronium(height: float):
        urea = (("CH5N2O", 1), height), (("C2H9N4O2", 1), height / 2)
        return drift_tube(1.0e6, 1.5e5, *urea)

    def test_a_uronium_source_keeps_its_call_over_its_water(self):
        """Protonated water brighter than the urea would else share the field
        and make the call ambiguous."""
        found = detect(self._uronium(4.0e5))
        scores = _score(found, "PTR_H3O"), _score(found, "UR")
        assert scores[0] > scores[1] >= DetectionRules().min_score
        assert (found.decision, found.profile) == (DECISION_PROFILE, "UR")
        assert any("UR over PTR_H3O" in reason for reason in found.reasons)

    def test_a_urea_too_weak_to_be_called_does_not_take_it(self):
        found = detect(self._uronium(1.5e5))
        assert 0 < _score(found, "UR") < DetectionRules().min_score
        assert found.profile == "PTR_H3O"

    def test_a_urea_within_the_margin_leaves_it_open(self):
        found = detect(self._uronium(1.5e5), rules=DetectionRules(margin=10.0))
        assert found.decision == DECISION_AMBIGUOUS
