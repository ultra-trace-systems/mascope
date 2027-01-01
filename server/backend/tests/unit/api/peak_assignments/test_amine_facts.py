"""The amine gate's inputs and the NH4 admissibility rule's, recorded (MAS-1703).

On a uronium run X ``[M+H]+`` and Y = X - NH3 ``[M+NH4]+`` are one ion. A
committed row records what the two rules read of each ``[M+NH4]+`` reading of
its ion (``amine_facts.record_amine_facts``, under ``peak_facts.AMINE``), and
a batch peak the same with its trace (``amine_facts.amine_record``, in its
level record under ``amine_facts.BATCH_AMINE``). Nothing reads them yet.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

from mascope_backend.api.new.peak_assignments import (
    amine_facts,
    pipeline,
    sample_mechanisms,
)
from mascope_backend.api.new.peak_assignments.amine_facts import (
    PROTECTED_HAND,
    PROTECTED_REFERENCE_LIST,
    PROTECTED_TARGET_LIBRARY,
    AmineInputs,
    amine_record,
    nh4_readings,
    protections,
    record_amine_facts,
    uronium_split,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    AMINE,
    PEAK_FACTS,
    SPLIT,
)
from mascope_backend.api.new.peak_assignments.split_facts import (
    BATCH_SPLIT,
    record_splits,
)
from mascope_backend.api.new.peak_assignments.split_facts import (
    space_of as split_space_of,
)
from mascope_tools.composition import profiles as P
from mascope_tools.composition.amine_gate import (
    BIN_SECONDS,
    PROTONATED,
    UREA_CLUSTER,
    binned_trace,
    ion_index,
    uronium_parents,
)
from mascope_tools.composition.decompositions import (
    decompositions,
    profile_channels,
    split_grid,
)


URONIUM = P.get_chemistry_context("uronium")
AIR = P.get_chemistry_context("ambient-air")
NOTATIONS = {
    "m-h": "[M+H]+",
    "m-nh4": "[M+NH4]+",
    "m-ur": "[M+CH4N2O+H]+",
    "m-no3": "[M+NO3]-",
}
#: Y, a multifunctional oxygenate, and X = Y + NH3: one ion, C5H12NO2+.
Y, X, ION = "C5H8O2", "C5H11NO2", "C5H12NO2+"
#: Y + urea through [M+H]+: the ion of Y's urea cluster, another neutral's.
Y_UREA = "C6H12N2O3"


def resolved(profile=P.UR, context=URONIUM, ranges=None) -> SimpleNamespace:
    return SimpleNamespace(
        profile=profile,
        context=context,
        element_ranges=ranges or P.resolve_element_ranges(profile, context),
        nox_skeleton=False,
    )


def row(
    formula: str | None,
    ion: str | None,
    mechanism: str | None = "m-h",
    *,
    mz: float = 150.0,
    role: str = "M0",
    **fields,
) -> dict:
    return {
        "role": role,
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
        "sample_peak_mz": mz,
        "sample_peak_intensity": 1000.0,
        "provenance": {PEAK_FACTS: {}},
        **fields,
    }


def spectrum(*mzs: float, empty: tuple[float, ...] = ()) -> pd.DataFrame:
    """A run's peaks: one with a height at each m/z, one with none at each
    of ``empty``."""
    return pd.DataFrame(
        {
            "mz": [*mzs, *empty],
            "intensity": [1000.0] * len(mzs) + [0.0] * len(empty),
        }
    )


#: A spectrum from m/z 50 to 400: both of Y's uronium ions lie in it. The
#: rows the level stage reads are the committed ones alone: the unassigned
#: peaks are in the spectrum, not in the rows.
SPECTRUM = spectrum(50.0, 118.09, 400.0)


def recorded(
    rows: list[dict],
    profile=P.UR,
    context=URONIUM,
    ranges=None,
    peaks: pd.DataFrame = SPECTRUM,
) -> int:
    chemistry = resolved(profile, context, ranges)
    record_splits(rows, notation_by_id=NOTATIONS, resolved=chemistry)
    return record_amine_facts(
        rows, notation_by_id=NOTATIONS, resolved=chemistry, peaks=peaks
    )


def amine(row_: dict) -> dict | None:
    return row_["provenance"][PEAK_FACTS].get(AMINE)


def reading(record: dict, formula: str = Y) -> dict:
    [entry] = [e for e in record["readings"] if e["formula"] == formula]
    return entry


def parent(entry: dict, mechanism: str) -> dict:
    [found] = [p for p in entry["parents"] if p["mechanism"] == mechanism]
    return found


class TestTheRowsFacts:
    def test_y_whose_urea_cluster_ion_another_neutral_commits_is_admissible(self):
        protonated = row(X, ION, mz=118.09)
        other = row(Y_UREA, "C6H13N2O3+", mz=161.09)

        # Both rows' ions read an [M+NH4]+ way: each records its own.
        assert recorded([protonated, other]) == 2

        entry = reading(amine(protonated))
        assert entry["admissible"] is True
        # The record names the reading Y's urea-cluster ion is committed under.
        assert parent(entry, UREA_CLUSTER)["present_as"] == [
            {"formula": Y_UREA, "mechanism": "[M+H]+"}
        ]
        assert parent(entry, UREA_CLUSTER)["ion"] == "C6H13N2O3+"
        assert parent(entry, PROTONATED)["present_as"] == []
        assert amine(protonated)["scan"] == [50.0, 400.0]
        assert [e["formula"] for e in amine(other)["readings"]] == ["C6H9NO3"]

    def test_y_with_no_uronium_ion_in_the_run_is_inadmissible(self):
        protonated = row(X, ION, mz=118.09)
        # An isotope line commits no reading of its own, whatever its ion
        # reads; a peak with no height is no part of the scan.
        line = row(Y_UREA, "C6H13N2O3+", role="iso_child", mz=161.09)

        recorded(
            [protonated, line],
            peaks=spectrum(50.0, 118.09, 400.0, empty=(10.0, 900.0)),
        )

        entry = reading(amine(protonated))
        assert entry["admissible"] is False
        assert all(p["in_scan"] and not p["present_as"] for p in entry["parents"])
        assert amine(protonated)["scan"] == [50.0, 400.0]

    def test_y_whose_parents_lie_outside_the_scan_stays_admissible(self):
        protonated = row(X, ION, mz=118.09)

        # The committed rows lie in the scan whatever span they cover.
        far = row("C20H40O2", "C20H41O2+", mz=313.31)
        recorded([protonated, far], peaks=spectrum(110.0, 120.0))

        entry = reading(amine(protonated))
        assert [p["in_scan"] for p in entry["parents"]] == [False, False]
        assert entry["admissible"] is True

    def test_a_single_sample_records_si_protection_and_valence_and_no_trace(self):
        protonated = row(X, ION, mz=118.09)
        # A target library's row commits Y through the urea cluster.
        listed = row(
            Y,
            "C6H13N2O3+",
            "m-ur",
            mz=161.09,
            source="database",
            target_compound_id="tc-1",
        )

        recorded([protonated, listed])

        entry = reading(amine(protonated))
        assert entry["si"] is False
        assert entry["class"] == "multifunctional"
        assert (entry["carbon"], entry["oxygen"]) == (5, 2)
        assert entry["amine"] == {"formula": X, "possible": True}
        assert entry["protected"] == [
            {"by": PROTECTED_TARGET_LIBRARY, "mechanism": "[M+CH4N2O+H]+"}
        ]
        # Y's own urea cluster is in the run, under Y's own name.
        assert parent(entry, UREA_CLUSTER)["present_as"] == [
            {"formula": Y, "mechanism": "[M+CH4N2O+H]+"}
        ]
        assert "tracking" not in entry

    def test_a_committed_nh4_reading_is_recorded_without_the_admissibility_rule(
        self,
    ):
        adduct = row(Y, ION, "m-nh4", mz=118.09)

        recorded([adduct])

        entry = reading(amine(adduct))
        assert entry["committed"] is True
        assert "admissible" not in entry
        assert len(entry["parents"]) == 2

    def test_a_siloxane_y_records_its_silicon(self):
        # Y = C2H6O2Si, its NH4 ion C2H10NO2Si+, read as X [M+H]+ too.
        siloxane = row("C2H9NO2Si", "C2H10NO2Si+", mz=108.05)

        recorded([siloxane], ranges="C0-40 H0-90 N0-5 O0-15 Si0-4")

        entry = reading(amine(siloxane), "C2H6O2Si")
        assert entry["si"] is True
        assert entry["class"] == "weak"

    def test_a_valence_impossible_amine_is_recorded(self):
        # Y = C3H8O (propanol): its amine C3H11NO has a DBE below zero, so the
        # NH4 reading is the only one; it is a reading of the committed NH4
        # row.
        adduct = row("C3H8O", "C3H12NO+", "m-nh4", mz=78.09)

        recorded([adduct])

        entry = reading(amine(adduct), "C3H8O")
        assert entry["amine"] == {
            "formula": "C3H11NO",
            "possible": False,
            "fails": "dbe_negative",
        }

    def test_a_run_of_another_reagent_records_nothing(self):
        protonated = row(X, ION, mz=118.09)
        # Its split reads the [M+NH4]+ row's own channel, locked or not.
        adduct = row(Y, ION, "m-nh4", mz=118.09)
        rows = [protonated, adduct]
        assert recorded(rows, profile=P.NO3, context=AIR) == 0
        assert amine(protonated) is None
        assert adduct["provenance"][PEAK_FACTS][SPLIT]["readings"]
        assert amine(adduct) is None

    def test_a_row_without_its_split_records_nothing(self):
        protonated = row(X, ION, mz=118.09)
        bare = row(X, ION, mz=118.09)
        bare["provenance"] = {}
        assert (
            record_amine_facts(
                [protonated, bare],
                notation_by_id=NOTATIONS,
                resolved=resolved(),
                peaks=SPECTRUM,
            )
            == 0
        )
        assert amine(protonated) is None
        assert bare["provenance"] == {}

    def test_a_record_an_earlier_round_left_goes_when_no_reading_stays(self):
        acid = row("C3H4O4", "C3H5O4+", mz=105.02)
        record_splits([acid], notation_by_id=NOTATIONS, resolved=resolved())
        acid["provenance"][PEAK_FACTS][AMINE] = {"readings": ["stale"]}
        acid["provenance"][PEAK_FACTS][SPLIT]["readings"] = []

        record_amine_facts(
            [acid], notation_by_id=NOTATIONS, resolved=resolved(), peaks=SPECTRUM
        )

        assert AMINE not in acid["provenance"][PEAK_FACTS]


class TestTheReadings:
    def test_the_nh4_readings_a_level_may_hold_and_the_committed_one_are_read(self):
        split = {
            "readings": [
                {"mechanism": "[M+NH4]+", "formula": "A", "plausible": True},
                {"mechanism": "[M+NH4]+", "formula": "B", "plausible": False},
                {
                    "mechanism": "[M+NH4]+",
                    "formula": "C",
                    "plausible": False,
                    "committed": True,
                },
                {"mechanism": "[M+H]+", "formula": "D", "plausible": True},
                {"mechanism": "[M+NH4]+", "formula": None, "plausible": True},
                # Refused by the search grid's elements alone: the level's
                # space may hold them, so the gate reads it. A valence test's
                # failure is no reading in any space.
                {
                    "mechanism": "[M+NH4]+",
                    "formula": "E",
                    "plausible": False,
                    "fails": "element_space",
                },
                {
                    "mechanism": "[M+NH4]+",
                    "formula": "F",
                    "plausible": False,
                    "fails": "senior_cap",
                },
            ]
        }
        assert nh4_readings(split) == [("A", False), ("C", True), ("E", False)]
        assert nh4_readings(None) == []

    def test_protection_names_each_kind_and_its_channel(self):
        rows = [
            row(Y, "x", "m-ur", source="database", target_compound_id="t"),
            row(
                "C5H8O2",
                "x",
                "m-h",
                source="untargeted",
                provenance={"reference_identities": [{"name": "n"}]},
            ),
            row("C5H8O2", "x", "m-nh4", source="manual"),
            row("C5H8O2", "x", "m-h", source="untargeted"),
            row("C7H8", "x", "m-h", role="iso_child", source="manual"),
        ]
        assert protections(rows, NOTATIONS) == {
            "C5H8O2": [
                {"by": PROTECTED_HAND, "mechanism": "[M+NH4]+"},
                {"by": PROTECTED_REFERENCE_LIST, "mechanism": "[M+H]+"},
                {"by": PROTECTED_TARGET_LIBRARY, "mechanism": "[M+CH4N2O+H]+"},
            ]
        }


# --- the batch peak ---------------------------------------------------------------

T0 = datetime(2026, 6, 1, tzinfo=timezone.utc)


def batch_split(own: str = "[M+H]+") -> dict:
    space = split_space_of(resolved())
    grid, locked = split_grid(profile_channels(P.UR), [], own, uronium=True)
    record = decompositions(ION, own, grid, locked, space)
    record["space"] = space.to_json()
    return record


def trace(values) -> dict[int, float]:
    samples = {f"s{i}": v for i, v in enumerate(values)}
    times = {
        f"s{i}": T0 + timedelta(seconds=BIN_SECONDS * i) for i in range(len(values))
    }
    return binned_trace(samples, times)


class TestTheBatchPeaksFacts:
    def test_a_tracking_multifunctional_y_records_r_and_bins(self):
        values = [3, 5, 2, 8, 4, 9, 6, 7, 3, 5, 8, 2, 6, 4]
        inputs = AmineInputs(
            ions=ion_index([(Y, "[M+CH4N2O+H]+", "C6H13N2O3+")]),
            scan=(50.0, 400.0),
            protection={},
            traces={
                "nh4": trace(values),
                "urea": trace([v * 4 for v in values]),
                "h": trace([10 - v for v in values[:10]]),
            },
            peaks_by_mz=sorted(
                [(118.0863, "nh4"), (101.0597, "h"), (161.0921, "urea")]
            ),
        )

        record = amine_record(batch_split(), inputs, "nh4")

        entry = reading(record)
        assert entry["class"] == "multifunctional"
        assert entry["admissible"] is True
        tracked = entry["tracking"]
        assert tracked["bins"] == 14
        assert tracked["best"] == {"mechanism": UREA_CLUSTER, "r": 1.0, "bins": 14}
        by = {p["mechanism"]: p for p in tracked["parents"]}
        assert by[UREA_CLUSTER]["batch_peak_id"] == "urea"
        assert by[UREA_CLUSTER]["shaped"] is True
        # [M+H]+'s trace holds 10 bins, under the 12 r is read from.
        assert by[PROTONATED]["batch_peak_id"] == "h"
        assert (by[PROTONATED]["bins"], by[PROTONATED]["r"]) == (10, None)

    def test_a_parent_no_batch_peak_stands_for_reads_no_trace(self):
        inputs = AmineInputs(
            ions={},
            scan=(50.0, 400.0),
            protection={},
            traces={"nh4": trace(range(1, 15))},
            # 101.0597 is Y [M+H]+; a peak 10 ppm off it is none of its.
            peaks_by_mz=[(101.0607, "near"), (118.0863, "nh4")],
        )

        entry = reading(amine_record(batch_split(), inputs, "nh4"))

        by = {p["mechanism"]: p for p in entry["tracking"]["parents"]}
        assert by[PROTONATED]["batch_peak_id"] is None
        assert by[PROTONATED]["trace"] is False
        assert entry["tracking"]["best"] is None
        assert entry["admissible"] is False

    def test_the_peak_nearest_the_parents_ion_stands_for_it(self):
        inputs = AmineInputs(
            ions={},
            scan=None,
            protection={},
            peaks_by_mz=[(101.0594, "far"), (101.0598, "near"), (101.0606, "off")],
        )
        assert inputs.peak_at(101.059706) == "near"
        assert AmineInputs({}, None, {}).peak_at(101.0) is None

    def test_only_a_uronium_batch_peaks_split_with_an_nh4_reading_is_read(self):
        split = batch_split()
        assert uronium_split({BATCH_SPLIT: split}) is split
        nitrate = dict(split, space={**split["space"], "profile": "NO3"})
        assert uronium_split({BATCH_SPLIT: nitrate}) is None
        unknown = dict(split, space={**split["space"], "profile": "nope"})
        assert uronium_split({BATCH_SPLIT: unknown}) is None
        assert uronium_split({BATCH_SPLIT: dict(split, readings=[])}) is None
        assert uronium_split({}) is None


@pytest.mark.asyncio
async def test_the_batch_reads_its_ledger_beside_its_members_rows(monkeypatch):
    def anchor(peak_id, mz, formula=None, ion=None, mechanism=None, role=None):
        return SimpleNamespace(
            batch_peak_id=peak_id,
            mz=mz,
            consensus_formula=formula,
            consensus_ion_formula=ion,
            ionization_mechanism_id=mechanism,
            consensus_role=role,
        )

    anchors = [
        anchor("nh4", 118.0863, X, ION, "m-h"),
        # A reading only the ledger commits: Y's urea-cluster ion.
        anchor("urea", 161.0921, Y_UREA, "C6H13N2O3+", "m-h"),
        # A source ion's reading names no committed reading.
        anchor("h", 101.0597, Y, "C5H9O2+", "m-h", role="reagent"),
        anchor("far", 300.0),
    ]
    members = [row(X, ION, mz=118.09, source="manual")]
    seen = {}

    async def traces(_session, _batch, peak_ids):
        seen["traces"] = set(peak_ids)
        return {}

    monkeypatch.setattr(amine_facts, "_member_rows", AsyncMock(return_value=members))
    monkeypatch.setattr(amine_facts, "_notations", AsyncMock(return_value=NOTATIONS))
    monkeypatch.setattr(amine_facts, "_traces", traces)

    inputs = await amine_facts.batch_inputs(
        None, "batch", anchors, {"nh4": batch_split()}
    )

    present = {
        p["mechanism"]: p["present_as"]
        for p in uronium_parents(Y, inputs.ions, inputs.scan)
    }
    assert present[UREA_CLUSTER] == [{"formula": Y_UREA, "mechanism": "[M+H]+"}]
    assert present[PROTONATED] == []
    assert inputs.scan == (101.0597, 300.0)
    assert inputs.protection == {X: [{"by": PROTECTED_HAND, "mechanism": "[M+H]+"}]}
    # The peak itself and the peaks standing for its reading's parents.
    assert seen["traces"] == {"nh4", "h", "urea"}


@pytest.mark.asyncio
async def test_the_level_stage_records_the_amine_facts_after_the_split():
    protonated = row(X, ION, mz=118.09)
    ctx = SimpleNamespace(
        path=SimpleNamespace(rules=pipeline.Rules.RUN),
        sample=SimpleNamespace(sample_item_name="Sample One", sample_item_id="si-1"),
        # The committed rows alone, as the pipeline passes them: the scan is
        # the spectrum's, which the unassigned peaks are part of.
        judged=SimpleNamespace(rows=[protonated]),
        peaks_df=SPECTRUM,
        search=None,
        shortlist=None,
        searched_mechanisms=[],
        instrument_type="orbi",
        instrument_class=None,
        resolved_profile=resolved(),
        lines=None,
        tiering={},
        resolution=None,
        window=None,
        listed_formulas=frozenset(),
        scoring=None,
        artifact_peak_ids=set(),
    )
    seen = {}

    def levels(rows, **_kwargs):
        seen["amine"] = amine(rows[0])
        return {"level_rules_version": 1, "levels": {}, "rivals_not_measured": 0}

    with (
        patch.object(pipeline, "apply_levels", side_effect=levels),
        patch.object(
            pipeline.name_universe,
            "record_name_universe",
            AsyncMock(return_value=None),
        ),
        patch.object(sample_mechanisms, "_notation_by_id", return_value=NOTATIONS),
    ):
        await pipeline.level(ctx)

    # The level is stated on rows that already carry the fact, read against
    # the spectrum's scan and not the committed rows' span.
    assert reading(seen["amine"])["admissible"] is False
    assert seen["amine"]["scan"] == [50.0, 400.0]
