"""Unit tests for the route fact on the batch ledger (MAS-1704).

No DB: which batch peaks are read, what each records and the run's summary
keeps, which members' heights make a trace, and how the consensus keeps a
record. The rule itself is the library's
(``libraries/tools/tests/test_route_fact.py``). See ``route_facts.py``.
"""

import math
from types import SimpleNamespace

import numpy as np

from mascope_backend.api.new.peak_assignments.batch_coherence import (
    commits_reading,
    route_partitions,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROUTE_FACT_KEY,
    compute_consensus,
    is_stale,
    route_fact_record_of,
    standing_route_fact_record,
    tier_code,
)
from mascope_backend.api.new.peak_assignments.batch_staleness import (
    STAGE_OF_KEY,
    BatchStage,
)
from mascope_backend.api.new.peak_assignments.route_facts import (
    THRESHOLDS,
    partition_traces,
    profile_clusters,
    read_batch_route_facts,
)
from mascope_tools.composition.route_fact import (
    EXCLUDED_LABELLED,
    EXCLUDED_POSITIVE_TOF,
    EXCLUDED_TWIN,
    EXCLUDED_UNCALIBRATED_CLUSTER,
    REASON_LABELLED_PROFILE,
    REASON_NO_BAR,
    REASON_NO_ROUTE_CLUSTER,
    REASON_UNCALIBRATED_CLUSTER,
    ROUTE_FACT_MIN_SPECTRA,
    Reading,
)


NOTATIONS = {
    "mh": "[M-H]-",
    "no3": "[M+NO3]-",
    "no3-15n": "[M+^NO3]-",
    "i": "[M+I]-",
    "co3": "[M+CO3]-",
    "h": "[M+H]+",
    "urea": "[M+CH4N2O+H]+",
}
SAMPLES = [f"s{i:02d}" for i in range(30)]
CHO = ["C5H8O4", "C7H10O5", "C9H14O6", "C11H16O7", "C13H20O8"]
FILLER = [f"C{n}H{2 * n}O2" for n in range(20, 30)]


def anchor(key, formula, mechanism, **extra):
    """A batch peak as the reading reads one."""
    fields = dict(
        batch_peak_id=key,
        ionization_mode_id="mode-1",
        intensity_variable="sum_peak_areas",
        consensus_formula=formula,
        consensus_ion_formula=None,
        ionization_mechanism_id=mechanism,
        consensus_tier="assigned",
        consensus_role=None,
        isotopologue_of=None,
        provenance=None,
        candidates=[
            {
                "formula": formula,
                "ion_formula": None,
                "ionization_mechanism_id": mechanism,
            }
        ],
    )
    fields.update(extra)
    return SimpleNamespace(**fields)


def _batch(neutrals, *, base="mh", cluster="no3", filler="co3", seed=7, extra=()):
    """Anchors and their committed traces: each neutral on ``base`` and
    ``cluster`` following one abundance of its own, filler beside them, every
    trace following the run's common trend."""
    rng = np.random.default_rng(seed)
    trend = np.cumsum(rng.normal(0, 0.4, len(SAMPLES)))
    anchors, committed = [], {}

    def add(key, formula, mechanism, signal, **fields):
        anchors.append(anchor(key, formula, mechanism, **fields))
        committed[key] = {
            s: math.exp(5 + t + x + rng.normal(0, 0.25))
            for s, t, x in zip(SAMPLES, trend, signal)
        }

    for formula in [*neutrals, *extra]:
        signal = rng.normal(0, 1, len(SAMPLES))
        add(f"{formula}-{base}", formula, base, signal)
        add(f"{formula}-{cluster}", formula, cluster, signal)
    for formula in FILLER:
        add(f"{formula}-{filler}", formula, filler, rng.normal(0, 1, len(SAMPLES)))
    return anchors, committed


def _read(anchors, committed, profile="NO3", run_id="run-1"):
    return read_batch_route_facts(
        route_partitions(anchors, NOTATIONS),
        committed,
        profile_by_sample={s: profile for s in SAMPLES} if profile else {},
        batch_peak_run_id=run_id,
    )


class TestTheRecord:
    def test_five_neutrals_record_the_fact_on_both_routes(self):
        anchors, committed = _batch(CHO)
        records, summary = _read(anchors, committed)
        record = records[f"{CHO[0]}-mh"]
        assert record["formula"] == CHO[0]
        assert record["ionization_mechanism_id"] == "mh"
        assert record["adduct"] == "[M-H]-"
        assert record["fact"] is True and record["two_routes"] is True
        assert record["exclusions"] == []
        assert record["polarity"] == "-"
        assert record["min_spectra"] == ROUTE_FACT_MIN_SPECTRA
        assert record["batch_peak_run_id"] == "run-1"
        (route,) = record["routes"]
        assert route["partner_id"] == f"{CHO[0]}-no3"
        assert route["partner_adduct"] == "[M+NO3]-"
        assert route["r"] >= 0.8 and route["n_spectra"] == len(SAMPLES)
        assert route["bar"] is not None and route["bar"] <= 0.8
        assert route["clears"] is True
        assert route["n_files_together"] == len(SAMPLES)
        assert records[f"{CHO[0]}-no3"]["fact"] is True
        # The filler sits on no route pair: no record.
        assert f"{FILLER[0]}-co3" not in records
        assert summary["rows_with_fact"] == 10

    def test_four_neutrals_record_no_fact_and_why(self):
        anchors, committed = _batch(CHO[:4])
        records, summary = _read(anchors, committed)
        record = records[f"{CHO[0]}-mh"]
        assert record["fact"] is False
        route = record["routes"][0]
        assert route["bar"] is None and route["clears"] is False
        assert route["calibration"]["reason"] == REASON_NO_BAR
        assert summary["rows_with_fact"] == 0
        (part,) = summary["partitions"]
        assert part["bars"][0]["reason"] == REASON_NO_BAR

    def test_an_n_neutral_records_no_route_fact_with_the_reason(self):
        anchors, committed = _batch(CHO, extra=["C4H7NO5"])
        records, _ = _read(anchors, committed)
        record = records["C4H7NO5-mh"]
        assert record["routes"][0]["clears"] is True
        assert record["fact"] is False
        assert record["exclusions"] == [{"kind": EXCLUDED_TWIN, "elements": ["N"]}]

    def test_the_summary_keeps_each_bar_with_its_counts(self):
        anchors, committed = _batch(CHO)
        _, summary = _read(anchors, committed)
        assert summary["thresholds"] == THRESHOLDS
        (part,) = summary["partitions"]
        assert part["ionization_mode_id"] == "mode-1"
        assert part["instrument_type"] == "tof"
        assert part["profiles"] == ["NO3"]
        assert part["clusters"] == ["[M+NO3]-"]
        (bar,) = part["bars"]
        assert (bar["base"], bar["cluster"]) == ("[M-H]-", "[M+NO3]-")
        assert bar["n_neutrals"] == bar["n_own_read"] == len(CHO)
        assert bar["n_decoys"]["+CH2"] == 0  # the batch holds no neighbour
        assert "neutrals" not in bar and "decoys" not in bar
        assert len(bar["rows"]) == 10
        assert part["files"] == len(SAMPLES)
        assert summary["rows_read"] == 10 and summary["rows_two_routes"] == 10

    def test_a_partition_without_runs_reads_no_cluster(self):
        anchors, committed = _batch(CHO)
        records, summary = _read(anchors, committed, profile=None)
        assert records == {}
        assert summary["partitions"][0]["reason"] == REASON_NO_ROUTE_CLUSTER

    def test_a_labelled_profile_excludes(self):
        anchors, committed = _batch(CHO, cluster="no3-15n")
        records, summary = _read(anchors, committed, profile="NO3_15N")
        record = records[f"{CHO[0]}-mh"]
        assert record["fact"] is False
        assert record["exclusions"] == [{"kind": EXCLUDED_LABELLED}]
        assert summary["partitions"][0]["reason"] == REASON_LABELLED_PROFILE

    def test_an_iodide_profile_records_two_routes_and_no_fact(self):
        anchors, committed = _batch(CHO, cluster="i")
        records, summary = _read(anchors, committed, profile="IODIDE")
        assert len(records) == 2 * len(CHO)
        record = records[f"{CHO[0]}-mh"]
        assert record["fact"] is False and record["two_routes"] is True
        assert record["exclusions"] == [{"kind": EXCLUDED_UNCALIBRATED_CLUSTER}]
        (route,) = record["routes"]
        assert route["partner_id"] == f"{CHO[0]}-i"
        assert route["bar"] is None
        assert route["n_files_together"] == len(SAMPLES)
        assert records[f"{CHO[0]}-i"]["two_routes"] is True
        part = summary["partitions"][0]
        assert part["reason"] == REASON_UNCALIBRATED_CLUSTER
        assert part["bars"] == []
        assert summary["rows_two_routes"] == 2 * len(CHO)

    def test_a_positive_tof_reads_none(self):
        anchors, committed = _batch(CHO, base="h", cluster="urea", filler="h")
        records, _ = _read(anchors, committed, profile="UR")
        record = records[f"{CHO[0]}-h"]
        assert record["fact"] is False
        assert record["exclusions"] == [{"kind": EXCLUDED_POSITIVE_TOF}]

    def test_a_positive_orbitrap_reads_its_pair(self):
        anchors, committed = _batch(CHO, base="h", cluster="urea", filler="h")
        for one in anchors:
            one.intensity_variable = "sum_peak_heights"
        records, summary = _read(anchors, committed, profile="UR")
        assert records[f"{CHO[0]}-h"]["fact"] is True
        assert records[f"{CHO[0]}-urea"]["fact"] is True
        assert len(summary["partitions"][0]["bars"]) == 2

    def test_partitions_are_read_apart(self):
        anchors, committed = _batch(CHO)
        for one in anchors:
            if one.consensus_formula == CHO[0]:
                one.ionization_mode_id = "mode-2"
        records, summary = _read(anchors, committed)
        assert len(summary["partitions"]) == 2
        # Alone in its mode, the neutral has no bar to clear.
        assert records[f"{CHO[0]}-mh"]["fact"] is False


class TestWhichPeaksAndHeights:
    def test_isotope_lines_claimed_and_unassigned_peaks_are_not_read(self):
        anchors, committed = _batch(CHO)
        anchors[0].consensus_tier = "unassigned"
        anchors[2].isotopologue_of = "x"
        anchors[4].consensus_role = "reagent"
        parts = route_partitions(anchors, NOTATIONS)
        ids = {c.batch_peak_id for cs in parts.values() for c in cs}
        assert anchors[0].batch_peak_id not in ids
        assert anchors[2].batch_peak_id not in ids
        assert anchors[4].batch_peak_id not in ids
        assert anchors[6].batch_peak_id in ids

    def test_a_trace_is_the_tallest_peak_of_its_reading(self):
        readings = [
            Reading("a", "C2H4O2", "[M-H]-"),
            Reading("b", "C2H4O2", "[M-H]-"),
        ]
        traces = partition_traces(
            readings,
            {
                "a": {"s1": 1.0, "s2": 5.0, "s4": 7.0},
                "b": {"s1": 3.0, "s3": None, "s4": 2.0},
            },
        )
        # The taller wins whichever is read first: s1 is b's, s4 a's.
        assert traces == {("C2H4O2", "[M-H]-"): {"s1": 3.0, "s2": 5.0, "s4": 7.0}}

    def test_profile_clusters(self):
        assert profile_clusters(["NO3", "BR", "nope"]) == ["[M+Br]-", "[M+NO3]-"]


class TestCommitsReading:
    def _anchor(self):
        return anchor(
            "a",
            "C5H8O4",
            "mh",
            candidates=[
                {"formula": "C5H8O4", "ionization_mechanism_id": "mh"},
                {"formula": "C5H8O4", "ionization_mechanism_id": "no3"},
                {"formula": "C6H10O4", "ionization_mechanism_id": "mh"},
                {"formula": "C5H8O4", "ionization_mechanism_id": "mh"},
            ],
        )

    def test_the_member_s_entry_is_the_consensus_reading(self):
        bp = self._anchor()
        assigned = tier_code("assigned")
        assert commits_reading(bp, 0, assigned)
        assert commits_reading(bp, 0, tier_code("candidate"))
        assert not commits_reading(bp, 1, assigned)
        assert not commits_reading(bp, 2, assigned)
        assert not commits_reading(bp, None, assigned)
        assert not commits_reading(bp, 0, tier_code("unassigned"))
        assert not commits_reading(bp, 0, None)

    def test_spelled_another_way(self):
        bp = self._anchor()
        bp.candidates[3] = {"formula": "C5H8O4", "ionization_mechanism_id": "mh"}
        bp.consensus_formula = "C5O4H8"
        assert commits_reading(bp, 3, tier_code("assigned"))

    def test_an_anchor_with_no_reading(self):
        bp = self._anchor()
        bp.consensus_formula = None
        assert not commits_reading(bp, 0, tier_code("assigned"))


class TestTheConsensusKeepsTheRecord:
    def _members(self, formula="C5H8O4", mechanism="mh"):
        return [
            dict(
                sample_item_id=f"s{i}",
                assigned_formula=formula,
                ion_formula="C5H7O4-",
                ionization_mechanism_id=mechanism,
                tier="assigned",
                fit_score=0.9,
                intensity=1.0,
                role="M0",
            )
            for i in range(3)
        ]

    def test_it_stands_while_the_reading_does(self):
        record = {"formula": "C5H8O4", "ionization_mechanism_id": "mh", "fact": True}
        consensus = compute_consensus(self._members(), route_fact=record)
        assert consensus.provenance[ROUTE_FACT_KEY] == record

    def test_another_reading_marks_it_stale(self):
        record = {"formula": "C5H8O4", "ionization_mechanism_id": "mh", "fact": True}
        consensus = compute_consensus(self._members(mechanism="no3"), route_fact=record)
        kept = consensus.provenance[ROUTE_FACT_KEY]
        assert is_stale(kept)
        bp = SimpleNamespace(
            provenance={ROUTE_FACT_KEY: kept},
            consensus_formula="C5H8O4",
            ionization_mechanism_id="no3",
        )
        assert route_fact_record_of(bp) is None
        assert route_fact_record_of(bp, stale=True) == kept
        assert standing_route_fact_record(bp) is None

    def test_standing_record(self):
        record = {"formula": "C5H8O4", "ionization_mechanism_id": "mh"}
        bp = SimpleNamespace(
            provenance={ROUTE_FACT_KEY: record},
            consensus_formula="C5H8O4",
            ionization_mechanism_id="mh",
        )
        assert standing_route_fact_record(bp) == record
        bp.ionization_mechanism_id = "no3"
        assert standing_route_fact_record(bp) is None
        assert (
            route_fact_record_of(SimpleNamespace(provenance={ROUTE_FACT_KEY: {}}))
            is None
        )
        assert route_fact_record_of(SimpleNamespace(provenance=None)) is None

    def test_the_co_variation_stage_writes_it(self):
        assert STAGE_OF_KEY[ROUTE_FACT_KEY] is BatchStage.CO_VARIATION
