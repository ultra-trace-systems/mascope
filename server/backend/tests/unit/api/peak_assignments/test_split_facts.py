"""The split's decompositions recorded as facts (MAS-1702).

A committed row's own (``split_facts.record_splits``, under
``peak_facts.SPLIT``) and a batch peak's, in its level record
(``split_facts.BATCH_SPLIT``). Nothing reads them yet; no level moves.
"""

from __future__ import annotations

from types import SimpleNamespace

from mascope_backend.api.new.peak_assignments.batch_level import (
    BatchFacts,
    MemberLevel,
    batch_level,
    read_levels,
)
from mascope_backend.api.new.peak_assignments.peak_facts import PEAK_FACTS, SPLIT
from mascope_backend.api.new.peak_assignments.split_facts import (
    BATCH_SPLIT,
    batch_grid,
    batch_split,
    committed_channels,
    label_inputs,
    record_splits,
)
from mascope_tools.composition import profiles as P


AIR = P.get_chemistry_context("ambient-air")
NOTATIONS = {
    "m-no3": "[M+NO3]-",
    "m-15no3": "[M+^NO3]-",
    "m-h": "[M-H]-",
    "m-co3": "[M+CO3]-",
}


def resolved(profile=P.NO3, context=AIR) -> SimpleNamespace:
    return SimpleNamespace(
        profile=profile,
        context=context,
        element_ranges=P.resolve_element_ranges(profile, context),
        nox_skeleton=False,
    )


def row(
    formula: str,
    ion: str,
    mechanism: str = "m-no3",
    *,
    facts: bool = True,
    role: str = "M0",
) -> dict:
    return {
        "role": role,
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
        "provenance": {PEAK_FACTS: {}} if facts else {},
    }


def readings(record: dict) -> dict[str, dict]:
    return {entry["mechanism"]: entry for entry in record["readings"]}


class TestTheRowsFact:
    def test_a_committed_rows_split_is_recorded_over_the_runs_grid(self):
        cluster = row("C5H8O6", "C5H8NO9-")
        # A row that carries no facts record records nothing, but the channel
        # it committed through is the run's, so it joins the grid.
        acid = row("C3H4O4", "C3H3O4-", "m-h", facts=False)
        line = row("C5H8O6", "C4[13C]H8NO9-", role="iso_child")

        recorded = record_splits(
            [cluster, acid, line], notation_by_id=NOTATIONS, resolved=resolved()
        )

        assert recorded == 1
        split = cluster["provenance"][PEAK_FACTS][SPLIT]
        assert split["ion"] == "C5H8NO9-"
        assert split["channel"] == "[M+NO3]-"
        assert split["grid"] == ["[M+NO3]-", "[M-H]-"]
        assert readings(split)["[M-H]-"]["window"] == "window_isobar"
        assert split["space"] == {
            "profile": "NO3",
            "context": "ambient-air",
            "element_ranges": P.resolve_element_ranges(P.NO3, AIR),
            "nox_skeleton": False,
        }
        assert SPLIT not in acid["provenance"].get(PEAK_FACTS, {})
        assert "provenance" not in line or SPLIT not in line["provenance"].get(
            PEAK_FACTS, {}
        )

    def test_a_channel_only_committed_on_an_isotope_line_is_no_run_channel(self):
        line = row("C3H4O4", "C2[13C]H3O4-", "m-h", role="iso_child")
        assert committed_channels([line], NOTATIONS) == []

    def test_a_locked_channel_the_run_committed_through_stays_locked(self):
        cluster = row("C10H16O5", "C10H16NO8-")
        carbonate = row("C9H14O3", "C10H14O6-", "m-co3")

        record_splits(
            [cluster, carbonate], notation_by_id=NOTATIONS, resolved=resolved()
        )

        split = cluster["provenance"][PEAK_FACTS][SPLIT]
        assert split["grid"] == ["[M+NO3]-", "[M-H]-"]
        locked = {entry["channel"] for entry in split["locked"]}
        assert {"formate", "acetate"} <= locked
        # The carbonate row's own reading is read through its own channel.
        own = carbonate["provenance"][PEAK_FACTS][SPLIT]
        assert own["grid"] == ["[M+NO3]-", "[M-H]-", "[M+CO3]-"]
        assert readings(own)["[M+CO3]-"]["committed"] is True

    def test_the_profiles_own_channel_is_in_the_grid_with_no_reading_through_it(
        self,
    ):
        acid = row("C5H8O6", "C5H7O6-", "m-h")
        record_splits([acid], notation_by_id=NOTATIONS, resolved=resolved())
        assert acid["provenance"][PEAK_FACTS][SPLIT]["grid"] == [
            "[M+NO3]-",
            "[M-H]-",
        ]

    def test_a_clusters_only_run_reads_the_profiles_deprotonated_channel(self):
        # The run searched [M-H]- and committed nothing through it: the grid
        # holds it all the same, as the nitrate profile's own channel, so the
        # cluster's X + HNO3 reading is recorded and its split reads open.
        cluster = row("C5H8O6", "C5H8NO9-")

        record_splits([cluster], notation_by_id=NOTATIONS, resolved=resolved())

        split = cluster["provenance"][PEAK_FACTS][SPLIT]
        assert split["grid"] == ["[M+NO3]-", "[M-H]-"]
        isobar = readings(split)["[M-H]-"]
        assert isobar["formula"] == "C5H9NO9"
        assert isobar["window"] == "window_isobar"
        assert isobar["reagent"] == "HNO3"

    def test_a_uronium_cluster_reads_the_profiles_protonated_channel(self):
        # Nothing committed through [M+H]+: the uronium profile's own channel
        # holds it in the grid, and NH4+ beside it.
        cluster = row("C2H6O", "C3H11N2O2+", "m-ur")

        record_splits(
            [cluster], notation_by_id={"m-ur": "[M+CH4N2O+H]+"}, resolved=resolved(P.UR)
        )

        split = cluster["provenance"][PEAK_FACTS][SPLIT]
        assert split["grid"] == ["[M+H]+", "[M+CH4N2O+H]+", "[M+NH4]+"]
        assert readings(split)["[M+H]+"]["formula"] == "C3H10N2O2"

    def test_a_uronium_runs_nh4_reading_is_in_its_grid(self):
        protonated = row("C3H9NO", "C3H10NO+", "m-ph")
        notations = {"m-ph": "[M+H]+"}

        record_splits([protonated], notation_by_id=notations, resolved=resolved(P.UR))
        split = protonated["provenance"][PEAK_FACTS][SPLIT]
        assert "[M+NH4]+" in split["grid"]
        assert readings(split)["[M+NH4]+"]["formula"] == "C3H6O"

        record_splits(
            [protonated], notation_by_id=notations, resolved=resolved(P.ESI_POS)
        )
        split = protonated["provenance"][PEAK_FACTS][SPLIT]
        assert "[M+NH4]+" not in split["grid"]
        assert {entry["channel"] for entry in split["locked"]} == {"NH4+"}

    def test_no_row_with_facts_reads_nothing_of_the_run(self):
        # The run's chemistry is not asked where nothing is recorded.
        assert record_splits([], notation_by_id={}, resolved=None) == 0

    def test_a_labelled_channel_whose_neutral_carries_the_label_records_it(self):
        labelled = row("C5H8O5^N", "C5H8O8^N2-", "m-15no3")
        plain = row("C10H16O5", "C10H16O8^N-", "m-15no3")

        record_splits(
            [labelled, plain],
            notation_by_id=NOTATIONS,
            resolved=resolved(P.NO3_15N),
        )

        assert labelled["provenance"][PEAK_FACTS][SPLIT]["label"] == {
            "adduct": True,
            "ion": True,
            "neutral": True,
        }
        assert plain["provenance"][PEAK_FACTS][SPLIT]["label"] == {
            "adduct": True,
            "ion": True,
            "neutral": False,
        }

    def test_an_unlabelled_reading_records_no_label(self):
        cluster = row("C10H16O5", "C10H16NO8-")
        record_splits([cluster], notation_by_id=NOTATIONS, resolved=resolved())
        assert "label" not in cluster["provenance"][PEAK_FACTS][SPLIT]

    def test_the_label_inputs_one_by_one(self):
        assert label_inputs("[M-H]-", "C5H7O8^N-", "C5H8O5^N") == {
            "adduct": False,
            "ion": True,
            "neutral": True,
        }
        assert label_inputs("[M+NO3]-", "C10H16NO8-", "C10H16O5") is None


def member_split(channel: str, grid: list[str], ion: str) -> dict:
    return {
        "ion": ion,
        "channel": channel,
        "grid": grid,
        "space": {
            "profile": "NO3",
            "context": "ambient-air",
            "element_ranges": P.resolve_element_ranges(P.NO3, AIR),
            "nox_skeleton": False,
        },
    }


class TestTheBatchPeaksFact:
    def test_the_batchs_grid_pools_its_members_channels(self):
        assert batch_grid(
            [
                member_split("[M+NO3]-", ["[M+NO3]-"], "x"),
                None,
                member_split("[M-H]-", ["[M+NO3]-", "[M-H]-"], "y"),
                member_split("[M]-.", ["[M+NO3]-"], "z"),
            ]
        ) == ["[M+NO3]-", "[M-H]-"]

    def test_the_consensus_ion_is_read_over_the_batchs_grid(self):
        split = batch_split(
            "C5H8NO9-",
            "C5H8O6",
            [None, member_split("[M+NO3]-", ["[M+NO3]-"], "C5H8NO9-")],
            ["[M+NO3]-", "[M-H]-"],
        )

        assert split["channel"] == "[M+NO3]-"
        assert split["grid"] == ["[M+NO3]-", "[M-H]-"]
        assert readings(split)["[M+NO3]-"]["committed"] is True
        assert readings(split)["[M-H]-"]["window"] == "window_isobar"
        assert split["space"]["context"] == "ambient-air"

    def test_the_channel_is_a_members_that_reads_the_consensus_ion(self):
        split = batch_split(
            "C5H8NO9-",
            "C5H8O6",
            [
                member_split("[M-H]-", ["[M-H]-"], "C5H7O6-"),
                member_split("[M+NO3]-", ["[M+NO3]-"], "C5H8NO9-"),
            ],
            ["[M+NO3]-", "[M-H]-"],
        )
        assert split["channel"] == "[M+NO3]-"
        # None reads it: the space alone, no committed reading.
        split = batch_split(
            "C5H8NO9-",
            "C5H8O6",
            [member_split("[M-H]-", ["[M-H]-"], "C5H7O6-")],
            ["[M+NO3]-", "[M-H]-"],
        )
        assert split["channel"] is None
        assert not any(entry.get("committed") for entry in split["readings"])

    def test_a_uronium_batch_keeps_nh4_in_its_grid(self):
        member = member_split("[M+H]+", ["[M+CH4N2O+H]+", "[M+H]+"], "C3H10NO+")
        member["space"]["profile"] = "UR"
        split = batch_split("C3H10NO+", "C3H9NO", [member], ["[M+CH4N2O+H]+", "[M+H]+"])
        assert "[M+NH4]+" in split["grid"]
        member["space"]["profile"] = "ESI_POS"
        split = batch_split("C3H10NO+", "C3H9NO", [member], ["[M+CH4N2O+H]+", "[M+H]+"])
        assert "[M+NH4]+" not in split["grid"]

    def test_no_member_record_no_batch_split(self):
        assert batch_split("C5H8NO9-", "C5H8O6", [None], ["[M+NO3]-"]) is None
        assert batch_split("C5H8NO9-", "C5H8O6", [{"channel": "[M+NO3]-"}], []) is None

    def test_the_level_record_holds_it_over_the_grid_it_is_handed(self):
        anchor = SimpleNamespace(
            batch_peak_id="bp-1",
            consensus_formula="C5H8O6",
            consensus_ion_formula="C5H8NO9-",
            ionization_mechanism_id="m-no3",
            consensus_role=None,
            isotopologue_of=None,
            provenance={},
        )
        other = SimpleNamespace(
            batch_peak_id="bp-2",
            consensus_formula="C3H4O4",
            consensus_ion_formula="C3H3O4-",
            ionization_mechanism_id="m-h",
            consensus_role=None,
            isotopologue_of=None,
            provenance={},
        )
        level = {"level": "4a", "evidence": "pinned", "lift": "L"}
        members = {
            "bp-1": [
                MemberLevel(
                    "s-1",
                    "4a",
                    level,
                    "C5H8NO9-",
                    1.0,
                    split=member_split("[M+NO3]-", ["[M+NO3]-"], "C5H8NO9-"),
                )
            ],
            # Another batch peak's member read through deprotonation: the
            # batch committed through it, so it is in the batch's grid.
            "bp-2": [
                MemberLevel(
                    "s-2",
                    "4a",
                    level,
                    "C3H3O4-",
                    1.0,
                    split=member_split("[M-H]-", ["[M-H]-"], "C3H3O4-"),
                )
            ],
        }

        records = read_levels(
            [anchor],
            members,
            {"bp-1": anchor, "bp-2": other},
            batch_grid(member.split for held in members.values() for member in held),
        )

        split = records["bp-1"][BATCH_SPLIT]
        assert split["grid"] == ["[M+NO3]-", "[M-H]-"]
        assert readings(split)["[M-H]-"]["window"] == "window_isobar"
        # Nothing reads it: the level is the members'.
        assert records["bp-1"]["level"] == "4a"

    def test_members_from_before_record_no_batch_split(self):
        anchor = SimpleNamespace(
            batch_peak_id="bp-1",
            consensus_formula="C5H8O6",
            consensus_ion_formula="C5H8NO9-",
            ionization_mechanism_id="m-no3",
            consensus_role=None,
            isotopologue_of=None,
            provenance={},
        )
        record = batch_level(
            anchor,
            [MemberLevel("s-1", "4a", {"level": "4a"}, "C5H8NO9-", 1.0)],
            BatchFacts(),
        )
        assert BATCH_SPLIT not in record
