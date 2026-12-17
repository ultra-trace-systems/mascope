"""The amine gate's inputs and the NH4 admissibility rule's (MAS-1703).

``mascope_tools.composition.amine_gate`` reads, with no verdict, what peaky's
contract §6.5 asks of a uronium run's ``[M+NH4]+`` reading: Y's class and its
amine's valence, Y's uronium parents in the run, and the NH4 trace against
the parents' in two-hour bins.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from mascope_tools.composition.amine_gate import (
    AMINE_MIN_BINS,
    BIN_SECONDS,
    CLASS_MULTIFUNCTIONAL,
    CLASS_WEAK,
    PROTONATED,
    UREA_CLUSTER,
    admissible,
    binned_trace,
    ion_index,
    neutral_facts,
    track,
    tracking,
    uronium_parents,
)
from mascope_tools.composition.decompositions import (
    TEST_DBE_NEGATIVE,
    TEST_ODD_ELECTRON,
    TEST_SENIOR_CAP,
    valence_test,
)


T0 = datetime(2026, 6, 1, tzinfo=timezone.utc)


class TestY:
    @pytest.mark.parametrize(
        ("formula", "cls"),
        [
            ("C5H8O2", CLASS_MULTIFUNCTIONAL),  # 2 O on 5 C: the boundary
            ("C4H6O2", CLASS_WEAK),  # 4 C
            ("C8H16O", CLASS_WEAK),  # 1 O
            ("C10H16O4", CLASS_MULTIFUNCTIONAL),
            ("C7H8", CLASS_WEAK),  # a hydrocarbon
        ],
    )
    def test_its_class_is_weak_or_multifunctional(self, formula, cls):
        assert neutral_facts(formula)["class"] == cls

    def test_it_records_si_and_its_counts(self):
        facts = neutral_facts("C6H18O3Si3")
        assert facts["si"] is True
        assert (facts["carbon"], facts["oxygen"]) == (6, 3)
        assert neutral_facts("C6H10O3")["si"] is False

    def test_its_amine_is_y_plus_ammonia_and_says_whether_it_is_possible(self):
        assert neutral_facts("C5H8O2")["amine"] == {
            "formula": "C5H11NO2",
            "possible": True,
        }
        # A saturated Y: its amine has a DBE below zero.
        assert neutral_facts("C3H8O")["amine"] == {
            "formula": "C3H11NO",
            "possible": False,
            "fails": TEST_DBE_NEGATIVE,
        }

    def test_an_unreadable_y_has_no_facts(self):
        assert neutral_facts("") is None
        assert neutral_facts(None) is None

    @pytest.mark.parametrize(
        ("counts", "test"),
        [
            ({"C": 2, "H": 6, "O": 1}, None),
            ({"C": 2, "H": 8}, TEST_DBE_NEGATIVE),
            ({"C": 2, "H": 5}, TEST_ODD_ELECTRON),
            # P counts in the DBE as N does, and Senior's cap counts no P.
            ({"C": 1, "P": 2}, TEST_SENIOR_CAP),
        ],
    )
    def test_the_valence_tests_are_the_decompositions_own(self, counts, test):
        assert valence_test(counts) == test


class TestTheParents:
    def test_each_parent_names_its_ion_mz_and_the_readings_it_is_committed_under(
        self,
    ):
        # Y's urea cluster is the ion of Y + urea, protonated.
        ions = ion_index([("C6H12N2O3", "[M+H]+", "C6H13N2O3+")])
        parents = uronium_parents("C5H8O2", ions, (50.0, 400.0))
        assert [p["mechanism"] for p in parents] == [PROTONATED, UREA_CLUSTER]
        protonated, cluster = parents
        assert protonated["ion"] == "C5H9O2+"
        assert protonated["mz"] == pytest.approx(101.059706, abs=1e-6)
        assert protonated["present_as"] == []
        assert cluster["ion"] == "C6H13N2O3+"
        assert cluster["present_as"] == [
            {"formula": "C6H12N2O3", "mechanism": "[M+H]+"}
        ]
        assert admissible(parents) is True

    def test_an_ion_spelled_otherwise_is_the_same_ion(self):
        ions = ion_index([("C5H8O2", "[M+H]+", "C5O2H9+")])
        parents = uronium_parents("C5H8O2", ions, None)
        assert parents[0]["present_as"] == [
            {"formula": "C5H8O2", "mechanism": "[M+H]+"}
        ]
        assert parents[0]["in_scan"] is True

    def test_y_with_no_uronium_ion_in_the_scan_is_inadmissible(self):
        ions = ion_index([("C5H8O2", "[M+NH4]+", "C5H12NO2+")])
        parents = uronium_parents("C5H8O2", ions, (50.0, 400.0))
        assert all(not p["present_as"] for p in parents)
        assert all(p["in_scan"] for p in parents)
        assert admissible(parents) is False

    def test_both_outside_the_scan_keep_y_admissible(self):
        parents = uronium_parents("C5H8O2", {}, (200.0, 400.0))
        assert [p["in_scan"] for p in parents] == [False, False]
        assert admissible(parents) is True

    def test_a_parent_above_the_scan_is_outside_it(self):
        parents = uronium_parents("C5H8O2", {}, (50.0, 150.0))
        assert [p["in_scan"] for p in parents] == [True, False]
        assert admissible(parents) is False

    def test_one_parent_in_the_scan_and_absent_is_enough_to_refuse(self):
        # The urea cluster (m/z 161) in the scan, absent; [M+H]+ (101) out.
        parents = uronium_parents("C5H8O2", {}, (150.0, 400.0))
        assert [p["in_scan"] for p in parents] == [False, True]
        assert admissible(parents) is False

    def test_a_reading_with_no_mechanism_is_not_indexed(self):
        assert (
            ion_index([("C5H8O2", None, "C5H9O2+"), (None, "[M+H]+", "C5H9O2+")]) == {}
        )


def heights(values, *, step_hours: float = 2.0) -> tuple[dict, dict]:
    """One sample per bin: sample -> height, sample -> time."""
    samples = {f"s{i}": value for i, value in enumerate(values)}
    times = {f"s{i}": T0 + timedelta(hours=step_hours * i) for i in range(len(values))}
    return samples, times


class TestTheTraces:
    def test_a_bin_is_the_median_of_the_samples_that_hold_the_peak(self):
        times = {
            "a": T0,
            "b": T0 + timedelta(minutes=30),
            "c": T0 + timedelta(minutes=90),
            "d": T0 + timedelta(hours=2),
            "e": T0 + timedelta(hours=2, minutes=10),
        }
        trace = binned_trace(
            {"a": 1.0, "b": 9.0, "c": 2.0, "d": 7.0, "e": 0.0, "f": 9.0}, times
        )
        start = int(T0.timestamp() // BIN_SECONDS)
        # The median, not the mean; e has no height above zero and f no
        # time: neither counts.
        assert trace == {start: 2.0, start + 1: 7.0}

    def test_under_the_bins_asked_for_no_r_is_read(self):
        nh4 = dict(enumerate([1.0, 2.0] * 6))
        parent = {key: value * 3 for key, value in nh4.items()}
        assert track(nh4, parent) == {"bins": 12, "r": 1.0, "shaped": True}
        short = {key: nh4[key] for key in range(AMINE_MIN_BINS - 1)}
        assert track(short, parent) == {
            "bins": AMINE_MIN_BINS - 1,
            "r": None,
            "shaped": None,
        }

    def test_r_is_read_on_the_log_heights_over_the_shared_bins(self):
        nh4 = {i: 10.0 ** (i % 4) for i in range(16)}
        # The parent holds 14 of the bins, and in log runs against the NH4.
        parent = {i: 10.0 ** (3 - i % 4) for i in range(2, 16)}
        result = track(nh4, parent)
        assert result["bins"] == 14
        assert result["r"] == pytest.approx(-1.0)

    def test_a_flat_parent_is_not_shaped(self):
        nh4 = {i: 100.0 + i for i in range(12)}
        parent = {i: 1000.0 + 10 * i for i in range(12)}
        result = track(nh4, parent)
        assert result["r"] == pytest.approx(1.0, abs=1e-3)
        assert result["shaped"] is False

    def test_a_constant_trace_has_no_r(self):
        nh4 = {i: 5.0 for i in range(12)}
        parent = {i: float(i + 1) for i in range(12)}
        assert track(nh4, parent)["r"] is None

    def test_the_best_parent_is_the_one_with_the_highest_r(self):
        samples, times = heights([1, 3, 2, 8, 5, 9, 4, 7, 6, 2, 3, 9, 1])
        nh4 = binned_trace(samples, times)
        good = binned_trace({s: v * 2 for s, v in samples.items()}, times)
        poor = binned_trace({s: 10 - v for s, v in samples.items()}, times)
        result = tracking(nh4, {PROTONATED: poor, UREA_CLUSTER: good})
        assert result["bins"] == 13
        assert [p["mechanism"] for p in result["parents"]] == [
            PROTONATED,
            UREA_CLUSTER,
        ]
        assert result["best"] == {"mechanism": UREA_CLUSTER, "r": 1.0, "bins": 13}

    def test_a_parent_with_no_trace_says_so(self):
        samples, times = heights([1, 2, 3])
        result = tracking(binned_trace(samples, times), {PROTONATED: None})
        assert result["parents"][0] == {
            "mechanism": PROTONATED,
            "trace": False,
            "bins": 0,
            "r": None,
            "shaped": None,
        }
        assert result["parents"][1]["trace"] is False
        assert result["best"] is None

    def test_no_nh4_trace_reads_nothing(self):
        samples, times = heights([1, 2, 3])
        result = tracking(None, {PROTONATED: binned_trace(samples, times)})
        assert result["bins"] == 0
        assert result["parents"][0]["trace"] is True
        assert result["parents"][0]["r"] is None
        assert result["best"] is None
