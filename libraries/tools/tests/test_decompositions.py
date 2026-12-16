"""The split's decompositions over the reference's grid (MAS-1702).

Peaky's contract, §6.1 to §6.3: the grid and its locked side channels, a
plausible decomposition and the test it fails, and the context window's
verdict on a reading outside it alone.
"""

from __future__ import annotations

import pytest

from mascope_tools.composition import profiles as P
from mascope_tools.composition.decompositions import (
    TEST_DBE_NEGATIVE,
    TEST_ELEMENT_SPACE,
    TEST_EMPTY,
    TEST_LABELLED_ATOM,
    TEST_NEGATIVE_COUNT,
    TEST_ODD_ELECTRON,
    TEST_OXYGEN_CAP,
    TEST_SENIOR_CAP,
    WINDOW_ISOBAR,
    WINDOW_ONLY,
    SplitSpace,
    _channel,
    decompositions,
    failed_test,
    is_ion_only,
    is_uronium,
    locked_channel,
    profile_channels,
    reagent_isobar,
    split_grid,
    windows_outside,
)
from mascope_tools.composition.utils import (
    combine_counts_and_ionization,
    parse_composition,
    parse_ionization,
)


AIR = P.get_chemistry_context("ambient-air")


def _space(profile: str, context=AIR) -> SplitSpace:
    reagent = P.get_reagent_profile(profile)
    return SplitSpace(
        element_ranges=P.resolve_element_ranges(reagent, context),
        windows=context.ratio_windows(),
        profile=reagent.name,
        context=context.name,
    )


def _ion(formula: str, notation: str) -> str:
    return combine_counts_and_ionization(
        dict(parse_composition(formula)), parse_ionization(notation)
    )


def _by_mechanism(readings: list[dict]) -> dict[str, dict]:
    return {entry["mechanism"]: entry for entry in readings}


def _split(formula, own, committed, profile, **kwargs):
    reagent = P.get_reagent_profile(profile)
    grid, locked = split_grid(
        reagent.detection, committed, own, uronium=is_uronium(reagent)
    )
    return decompositions(
        _ion(formula, own), own, grid, locked, kwargs.get("space") or _space(profile)
    )


class TestTheGrid:
    def test_the_profile_the_committed_channels_and_the_own_one_each_once(self):
        grid, locked = split_grid(
            ["[M+NO3]-"], ["[M+NO3]-", "[M-H]-", "[M+NO3]-"], "[M-H]-"
        )
        assert grid == ["[M+NO3]-", "[M-H]-"]
        assert "[M+HCOO]-" in locked

    def test_a_secondary_adduct_joins_only_where_the_run_committed_through_it(self):
        # The profile's secondary_adducts are no grid channel by themselves;
        # carbonate is a locked one either way.
        grid, locked = split_grid(P.NO3.detection, ["[M+NO3]-"], "[M+NO3]-")
        assert grid == ["[M+NO3]-"]
        grid, locked = split_grid(P.NO3.detection, ["[M+NO3]-", "[M+CO3]-"], "[M+NO3]-")
        assert grid == ["[M+NO3]-"]
        assert "[M+CO3]-" in locked

    def test_nh4_beside_h_is_locked_but_on_a_uronium_run(self):
        grid, locked = split_grid(P.ESI_POS.detection, ["[M+H]+"], "[M+H]+")
        assert "[M+NH4]+" not in grid
        assert "[M+NH4]+" in locked
        grid, locked = split_grid(
            P.UR.detection, ["[M+H]+"], "[M+H]+", uronium=is_uronium(P.UR)
        )
        assert "[M+NH4]+" in grid
        assert "[M+NH4]+" not in locked
        assert "[M+Na]+" in locked

    def test_nh4_joins_beside_the_own_h_channel_alone(self):
        grid, _ = split_grid((), (), "[M+H]+", uronium=True)
        assert grid == ["[M+NH4]+", "[M+H]+"]

    def test_the_own_channel_is_read_even_where_it_is_locked(self):
        grid, locked = split_grid(["[M+NO3]-"], ["[M+NO3]-"], "[M+HCOO]-")
        assert grid == ["[M+NO3]-", "[M+HCOO]-"]
        assert "[M+HCOO]-" not in locked

    def test_an_ion_only_channel_is_no_grid_channel(self):
        grid, _ = split_grid(["[M]-."], ["[M]-.", "[M-H]-"], "[M]-.")
        assert grid == ["[M-H]-"]
        assert is_ion_only("[M]-.")
        assert not is_ion_only("[M]+.")

    def test_a_locked_channel_is_known_by_what_it_adds_not_its_spelling(self):
        assert locked_channel("[M+HCOO]-") == "formate"
        assert locked_channel("[M+CHO2]-") == "formate"
        assert locked_channel("[M+C2H3O2]-") == "acetate"
        assert locked_channel("[M+Cl]-") == "chloride"
        assert locked_channel("[M+NH4]+") == "NH4+"
        assert locked_channel("[M+NH4]+", uronium=True) is None
        assert locked_channel("[M+NO3]-") is None
        assert locked_channel("not a channel") is None


class TestTheProfilesChannels:
    @pytest.mark.parametrize(
        ("profile", "channels"),
        [
            (P.NO3, ["[M+NO3]-", "[M-H]-"]),
            (P.NO3_15N, ["[M+^NO3]-", "[M-H]-"]),
            (P.BR, ["[M+Br]-", "[M-H]-", "[M+Br+HBr]-"]),
            (P.IODIDE, ["[M+I]-", "[M-H]-", "[M+I2]-"]),
            (P.UR, ["[M+H]+", "[M+CH4N2O+H]+"]),
            (P.EASYIC_POS, ["[M]+.", "[M-H]+", "[M-CH3]+", "[M+H]+"]),
        ],
    )
    def test_the_references_adducts_not_the_detection_fingerprint(
        self, profile, channels
    ):
        assert profile_channels(profile) == channels
        # Each is a channel the grid can read, of the profile's charge.
        sign = 1 if profile.polarity == "+" else -1
        assert all(_channel(notation).charge == sign for notation in channels)

    def test_a_profile_the_reference_has_none_of_gives_its_detection(self):
        assert profile_channels(P.EASYIC_NEG) == ["[M]-."]
        assert profile_channels(P.ESI_POS) == []
        assert profile_channels(None) == []

    def test_a_nitrate_runs_grid_holds_the_deprotonated_channel_unasked(self):
        grid, _ = split_grid(profile_channels(P.NO3), [], "[M+NO3]-")
        assert grid == ["[M+NO3]-", "[M-H]-"]


class TestPlausible:
    @pytest.mark.parametrize(
        "counts, test",
        [
            ({"C": 2, "H": -1}, TEST_NEGATIVE_COUNT),
            ({}, TEST_EMPTY),
            ({"C": 5, "H": 8, "^N": 1, "O": 3}, TEST_LABELLED_ATOM),
            ({"C": 2, "H": 7, "Br": 1}, TEST_DBE_NEGATIVE),
            ({"C": 5, "H": 9, "O": 2}, TEST_ODD_ELECTRON),
            ({"C": 1, "H": 0, "P": 4}, TEST_SENIOR_CAP),
            ({"C": 1, "H": 4, "O": 7}, TEST_OXYGEN_CAP),
            ({"C": 2, "H": 4, "Br": 2}, TEST_ELEMENT_SPACE),
            ({"C": 41, "H": 60, "O": 2}, TEST_ELEMENT_SPACE),
            ({"C": 10, "H": 16, "O": 5}, None),
        ],
    )
    def test_the_first_test_a_neutral_fails_is_named(self, counts, test):
        ranges = "C0-40 H0-80 N0-3 O0-18 S0-2 P0-4"
        assert failed_test(counts, ranges) == test

    def test_senior_cap_counts_silicon_and_nitrogen(self):
        # DBE over C + Si + N/2 + 1 only where the hydrogens are fewer than
        # the phosphorus: silicon and nitrogen each raise the cap with the DBE.
        ranges = "C0-40 H0-80 N0-3 O0-18 Si0-2 P0-4"
        assert failed_test({"C": 1, "Si": 1}, ranges) is None
        assert failed_test({"C": 1, "N": 2}, ranges) is None
        assert failed_test({"C": 1, "P": 2}, ranges) == TEST_SENIOR_CAP

    def test_a_count_under_an_elements_floor_is_outside_the_space(self):
        assert failed_test({"H": 2, "O": 2}, "C1-40 H0-80 O0-18") == (
            TEST_ELEMENT_SPACE
        )
        assert failed_test({"C": 1, "H": 2, "O": 2}, "C1-40 H0-80 O0-18") is None

    def test_a_multimer_whose_ion_is_no_whole_number_of_neutrals(self):
        # C5H9O2+ through the protonated dimer would be two and a half carbons
        # each: no neutral, and the reading says so.
        record = decompositions(
            "C5H9O2+", "[M+H]+", ["[M+H]+", "[2M+H]+"], [], _space("ESI_POS")
        )
        dimer = _by_mechanism(record["readings"])["[2M+H]+"]
        assert dimer == {
            "mechanism": "[2M+H]+",
            "formula": None,
            "plausible": False,
            "fails": TEST_NEGATIVE_COUNT,
        }

    def test_the_oxygen_cap_counts_the_skeleton_atoms(self):
        # 2 (C + N + S + P) + 4: an inorganic acid passes, HNO3 among them.
        ranges = "C0-40 H0-80 N0-3 O0-18 S0-2"
        assert failed_test({"H": 1, "N": 1, "O": 3}, ranges) is None
        assert failed_test({"H": 2, "S": 1, "O": 4}, ranges) is None
        assert failed_test({"C": 1, "H": 4, "O": 6}, ranges) is None
        # Each skeleton atom bonds two: sulfur's and nitrogen's let six and
        # five oxygens on where four is the cap with none.
        assert failed_test({"H": 2, "S": 1, "O": 6}, ranges) is None
        assert failed_test({"H": 1, "N": 1, "O": 5}, ranges) is None
        assert failed_test({"H": 2, "O": 5}, ranges) == TEST_OXYGEN_CAP

    def test_a_reading_with_a_negative_dbe_is_recorded_not_plausible(self):
        # C2H6 through bromide is the ion C2H6Br-; read as deprotonated, the
        # neutral C2H7Br has more atoms than can be bonded.
        record = _split("C2H6", "[M+Br]-", ["[M+Br]-", "[M-H]-"], "BR")
        reading = _by_mechanism(record["readings"])["[M-H]-"]
        assert reading == {
            "mechanism": "[M-H]-",
            "formula": "C2H7Br",
            "plausible": False,
            "fails": TEST_DBE_NEGATIVE,
        }

    def test_a_count_below_zero_names_no_formula(self):
        record = _split("C10H16O5", "[M-H]-", ["[M+Br]-", "[M-H]-"], "BR")
        reading = _by_mechanism(record["readings"])["[M+Br]-"]
        assert reading["formula"] is None
        assert reading["fails"] == TEST_NEGATIVE_COUNT


class TestTheWindow:
    def test_a_nitrate_clusters_acid_reading_outside_the_window_alone_is_the_isobar(
        self,
    ):
        # C5H8O6 clustered with nitrate is the same ion as C5H9NO9 - H+, the
        # deprotonated X + HNO3: inside every test, outside the ambient O/C
        # window alone. The window does not exclude the isobar.
        record = _split("C5H8O6", "[M+NO3]-", ["[M+NO3]-", "[M-H]-"], "NO3")
        readings = _by_mechanism(record["readings"])
        assert readings["[M+NO3]-"] == {
            "mechanism": "[M+NO3]-",
            "formula": "C5H8O6",
            "plausible": True,
            "committed": True,
        }
        assert readings["[M-H]-"] == {
            "mechanism": "[M-H]-",
            "formula": "C5H9NO9",
            "plausible": True,
            "outside": ["O/C"],
            "window": WINDOW_ISOBAR,
            "reagent": "HNO3",
        }

    def test_the_reverse_reading_is_the_window_alone(self):
        # Nitrophenol deprotonated read as a cluster of C6H4: X - HNO3, no
        # isobar of the committed reading, so the window alone keeps it out.
        record = _split("C6H5NO3", "[M-H]-", ["[M+NO3]-", "[M-H]-"], "NO3")
        reading = _by_mechanism(record["readings"])["[M+NO3]-"]
        assert reading["formula"] == "C6H4"
        assert reading["plausible"] is True
        assert reading["outside"] == ["H/C", "DBE/C"]
        assert reading["window"] == WINDOW_ONLY
        assert "reagent" not in reading

    def test_a_reading_inside_the_window_carries_no_verdict(self):
        record = _split("C10H16O5", "[M+NO3]-", ["[M+NO3]-", "[M-H]-"], "NO3")
        reading = _by_mechanism(record["readings"])["[M-H]-"]
        assert reading == {
            "mechanism": "[M-H]-",
            "formula": "C10H17NO8",
            "plausible": True,
        }

    def test_the_committed_reading_names_its_windows_and_no_verdict(self):
        record = _split("C4H4O7", "[M+NO3]-", ["[M+NO3]-"], "NO3")
        reading = _by_mechanism(record["readings"])["[M+NO3]-"]
        assert reading["committed"] is True
        assert reading["outside"] == ["O/C"]
        assert "window" not in reading

    def test_a_reading_that_fails_a_test_carries_no_window(self):
        record = _split("C2H6", "[M+Br]-", ["[M+Br]-", "[M-H]-"], "BR")
        reading = _by_mechanism(record["readings"])["[M-H]-"]
        assert "outside" not in reading and "window" not in reading

    def test_no_windows_none_outside(self):
        none = P.get_chemistry_context("none")
        space = _space("NO3", none)
        record = _split(
            "C5H8O6", "[M+NO3]-", ["[M+NO3]-", "[M-H]-"], "NO3", space=space
        )
        assert all("outside" not in entry for entry in record["readings"])

    def test_the_windows_are_named_one_by_one(self):
        windows = AIR.ratio_windows()
        assert windows_outside({"C": 6, "H": 4}, windows) == ["H/C", "DBE/C"]
        assert windows_outside({"C": 5, "H": 9, "N": 1, "O": 9}, windows) == ["O/C"]
        assert windows_outside({"C": 10, "H": 16, "O": 5}, windows) == []

    def test_outside_the_windows_together_and_no_one_alone_names_them_all(self):
        # Read with its organonitrate skeleton, C3H8N2O3 is outside the
        # windows as a whole while each window alone lets one of its readings
        # in: the record names every window.
        windows = AIR.ratio_windows()
        counts = {"C": 3, "H": 8, "N": 2, "O": 3}
        assert windows_outside(counts, windows, nox_skeleton=True) == [
            "H/C",
            "O/C",
            "N/C",
            "DBE/C",
        ]

    def test_the_isobar_reagents_per_polarity(self):
        assert reagent_isobar("[M+NO3]-", "[M-H]-", "-") == "HNO3"
        assert reagent_isobar("[M+^NO3]-", "[M-H]-", "-") == "H^NO3"
        assert reagent_isobar("[M+Br]-", "[M-H]-", "-") == "HBr"
        assert reagent_isobar("[M+CH4N2O+H]+", "[M+H]+", "+") == "urea"
        # The reverse direction, and a channel no reagent molecule parts.
        assert reagent_isobar("[M-H]-", "[M+NO3]-", "-") is None
        assert reagent_isobar("[M+NO3]-", "[M+HCOO]-", "-") is None
        assert reagent_isobar("[M+NO3]-", "[M-H]-", "+") is None


class TestTheLockedReadings:
    def test_a_formate_reading_is_listed_as_a_locked_channels(self):
        # C10H16O5 clustered with nitrate also reads as C9H15NO6 with formate:
        # formate is locked, so the reading is listed apart, named.
        record = _split("C10H16O5", "[M+NO3]-", ["[M+NO3]-"], "NO3")
        assert "[M+HCOO]-" not in _by_mechanism(record["readings"])
        locked = _by_mechanism(record["locked"])
        assert locked["[M+HCOO]-"] == {
            "mechanism": "[M+HCOO]-",
            "formula": "C9H15NO6",
            "plausible": True,
            "channel": "formate",
        }

    def test_only_plausible_locked_readings_are_listed(self):
        record = _split("C10H16O5", "[M+NO3]-", ["[M+NO3]-"], "NO3")
        locked = _by_mechanism(record["locked"])
        # Carbonate leaves an odd-electron neutral, chloride a negative count,
        # and a positive channel reads no anion at all.
        assert "[M+CO3]-" not in locked
        assert "[M+Cl]-" not in locked
        assert "[M+Na]+" not in locked

    def test_a_locked_reading_carries_its_window(self):
        record = _split("C5H8O6", "[M+NO3]-", ["[M+NO3]-"], "NO3")
        locked = _by_mechanism(record["locked"])
        assert locked["[M+HCOO]-"]["window"] == WINDOW_ONLY


class TestTheRecord:
    def test_an_ion_only_channel_says_so_and_reads_no_committed_reading(self):
        record = _split("C16H10", "[M]-.", ["[M]-."], "EASYIC_NEG")
        assert record["ion_only"] is True
        assert not any(entry.get("committed") for entry in record["readings"])

    def test_an_unread_ion(self):
        record = decompositions(None, "[M-H]-", ["[M-H]-"], [], _space("NO3"))
        assert record["unread"] is True
        assert "readings" not in record

    def test_a_channel_of_the_other_charge_reads_nothing(self):
        record = decompositions(
            _ion("C10H16O5", "[M+NO3]-"),
            "[M+NO3]-",
            ["[M+NO3]-", "[M+H]+"],
            [],
            _space("NO3"),
        )
        assert [entry["mechanism"] for entry in record["readings"]] == ["[M+NO3]-"]

    def test_a_labelled_reagents_neutral_on_an_unlabelled_channel_fails(self):
        # The labelled cluster's ion read as deprotonated leaves the label's
        # atom on the neutral: no plausible decomposition.
        record = _split("C10H16O5", "[M+^NO3]-", ["[M+^NO3]-", "[M-H]-"], "NO3_15N")
        reading = _by_mechanism(record["readings"])["[M-H]-"]
        assert reading["plausible"] is False
        assert reading["fails"] == TEST_LABELLED_ATOM

    def test_the_space_round_trips_by_the_contexts_name(self):
        space = _space("NO3")
        again = SplitSpace.from_json(space.to_json())
        assert again == space
        assert SplitSpace.from_json({"element_ranges": "C0-4", "context": "x"}) == (
            SplitSpace(element_ranges="C0-4", context="x")
        )
        assert SplitSpace.from_json(None) is None
