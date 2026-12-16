"""Unit tests for the batch's isotope vetoes and its 13C carbon count as
facts (``batch_vetoes.py``), read by "Read batch checks".

No DB: which lines each check finds for a batch peak, what each records, the
lists of vetoes under the contract's names (the handed SAT and WD included),
what the write keeps, and that the record served leaves the vetoes out. The
rules are the library's (``libraries/tools/tests/test_batch_veto_rules.py``).
"""

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments import batch_isotopologues
from mascope_backend.api.new.peak_assignments.batch_checks import (
    merged_needs,
    plan_batch,
    read_batch,
    snr_of,
    still_read,
    with_vetoes,
)
from mascope_backend.api.new.peak_assignments.batch_isotopologues import Member
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    BATCH_CHECKS_KEY,
    DIAGNOSTIC_ISOTOPOLOGUES_KEY,
    MERGED_ISOTOPOLOGUE_OF_KEY,
    STAMPED_ISOTOPOLOGUE_OF_KEY,
    compute_consensus,
    resolution_adaptive_tol_ppm,
    resolution_from_tol_ppm,
    standing_batch_checks_record,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import VETOES_KEY
from mascope_backend.api.new.peak_assignments.batch_vetoes import (
    CARBON_COUNT,
    ISO_VETO,
    LABEL_LINE,
    LABEL_VETO,
    LINE_TOO_HIGH,
    REQUIRED_LINE,
    PeakValue,
    handed_stands,
    handed_vetoes,
    needed_peaks,
    plan_vetoes,
    read_vetoes,
    standing_vetoes,
    still_named,
)
from mascope_tools.composition.batch_vetoes import (
    D13C,
    DELTA_15N,
    HIGH_OFFSETS,
    R13C,
    SHADOW_DMZ,
)


ORBI_TOL = resolution_adaptive_tol_ppm(200.0, 250000.0)
TOF_TOL = resolution_adaptive_tol_ppm(200.0, 8000.0)
NOTATIONS = {
    "mech-h": "[M-H]-",
    "mech-ln": "[M+^NO3]-",
    "mech-n": "[M+NO3]-",
    "mech-r": "[^NO3]-",
}
R17O = 0.00038 / 0.99757
TWIN_RATIO = 0.02 / 0.98


def samples(n):
    return [f"s{i:02d}" for i in range(n)]


def anchor(key, mz, formula=None, ion=None, mechanism=None, **extra):
    fields = dict(
        batch_peak_id=key,
        mz=mz,
        mz_tol_ppm=ORBI_TOL,
        ionization_mode_id="mode-1",
        intensity_variable="sum_peak_heights",
        consensus_formula=formula,
        consensus_ion_formula=ion,
        ionization_mechanism_id=mechanism,
        consensus_tier="assigned" if formula else "unassigned",
        consensus_role=None,
        isotopologue_of=None,
        provenance=None,
    )
    fields.update(extra)
    return SimpleNamespace(**fields)


def trace(key, mz, heights, **member):
    return {
        f"s{i:02d}": Member(sample_peak_id=f"{key}-{i}", intensity=h, mz=mz, **member)
        for i, h in enumerate(heights)
        if h is not None
    }


class Batch:
    """Anchors, their members and their peak lists' values, built up."""

    def __init__(self, n):
        self.n = n
        self.anchors = []
        self.members = {}
        self.values = {sample: {} for sample in samples(n)}

    def add(self, a, heights, snr=None, areas=None, **member):
        self.anchors.append(a)
        self.members[a.batch_peak_id] = trace(a.batch_peak_id, a.mz, heights, **member)
        for i, h in enumerate(heights):
            if h is None:
                continue
            self.values[f"s{i:02d}"][f"{a.batch_peak_id}-{i}"] = PeakValue(
                snr=snr[i] if snr else None,
                area=areas[i] if areas else 2 * h,
            )
        return a

    def read(self, purity=None):
        plan = plan_batch(self.anchors, self.members, NOTATIONS, {"mode-1": purity})
        snr = snr_of(self.values)
        records, summary = read_batch(plan, NOTATIONS, {}, snr, batch_peak_run_id="r")
        vetoes = plan_vetoes(plan.traces, NOTATIONS)
        by_id = {a.batch_peak_id: a for a in self.anchors}
        twins = {k: r["label_twin"] for k, r in records.items() if "label_twin" in r}
        found, counts = read_vetoes(vetoes, self.values, {}, twins, by_id)
        with_vetoes(records, found, plan, NOTATIONS, "r")
        return records, counts, vetoes


PARENT = [1e5 * (1 + i) for i in range(24)]


def add_c13(b, key, mz, formula, ion, carbons, n, snr13=10.0):
    """A committed reading, and the 13C line its spectra show for
    ``carbons`` carbons, predicted at S/N ``snr13`` for its own count."""
    asked = int(ion.split("H")[0][1:])
    share = carbons * R13C + 4 * R17O
    width = ((mz + 1.0) / mz) ** 1.5
    heights = PARENT[:n]
    b.add(
        anchor(key, mz, formula, ion, "mech-h"),
        heights,
        snr=[snr13 / (asked * R13C) * 1.000001] * n,
        areas=[2 * h for h in heights],
    )
    b.add(
        anchor(f"{key}13", mz + D13C),
        [h * share for h in heights],
        areas=[2 * h * share * width for h in heights],
    )


def c13_batch(formula="C13H18O4", ion="C13H17O4-", n=8, snr13=10.0, carbons=13):
    """The reading under test (``p``, its 13C line ``c13``) beside three
    readings whose 13C lines count their carbons, which set the batch's bias
    at none."""
    b = Batch(n)
    b.add(anchor("low", 100.0), [1e3] * n)
    add_c13(b, "p", 249.1132, formula, ion, carbons, n, snr13)
    b.anchors[-1].batch_peak_id = "c13"
    b.members["c13"] = b.members.pop("p13")
    for k, count in enumerate((8, 10, 12)):
        add_c13(
            b, f"k{k}", 300.0 + 30 * k, f"C{count}H10O4", f"C{count}H9O4-", count, n
        )
    return b


class TestRuleC:
    def test_a_c13_series_over_8_samples_records_13_carbons_and_the_fact(self):
        records, counts, _ = c13_batch().read()
        fact = records["p"][VETOES_KEY][CARBON_COUNT]
        assert fact["c_area"] == pytest.approx(13.0, abs=1e-3)
        assert fact["c_height"] == pytest.approx(13.0, abs=1e-3)
        assert (fact["n_used"], fact["verdict"], fact["fact"]) == (8, "agree", True)
        assert fact["batch_peak_id"] == "c13"
        assert fact["carbon_range"] == "12-14"
        assert ISO_VETO not in records["p"][VETOES_KEY]
        assert (counts["carbon_read"], counts["carbon_fact"]) == (4, 4)

    def test_a_c15_reading_of_it_is_no_fact(self):
        records, _, _ = c13_batch("C15H22O4", "C15H21O4-").read()
        fact = records["p"][VETOES_KEY][CARBON_COUNT]
        assert fact["verdict"] == "agree" and not fact["fact"]
        assert fact["carbon_range"] == "12-14"

    def test_a_c20_reading_is_vetoed_under_the_contract_s_name(self):
        records, counts, _ = c13_batch("C20H32O4", "C20H31O4-").read()
        vetoes = records["p"][VETOES_KEY]
        assert vetoes[CARBON_COUNT]["veto"]
        assert vetoes[ISO_VETO] == [{"check": "C", "record": CARBON_COUNT}]
        assert counts["carbon_contradict"] == 1

    def test_seven_samples_cannot_tell(self):
        records, _, _ = c13_batch(n=7).read()
        assert records["p"][VETOES_KEY][CARBON_COUNT]["verdict"] == "untestable"

    def test_a_tof_reads_no_carbon_count(self):
        b = c13_batch()
        for a in b.anchors:
            a.intensity_variable = "sum_peak_areas"
            a.mz_tol_ppm = TOF_TOL
        records, _, vetoes = b.read()
        assert CARBON_COUNT not in records.get("p", {}).get(VETOES_KEY, {})
        assert vetoes.parents[0].c13 is None

    def test_under_the_partition_s_lowest_mz_plus_one_is_its_scan_edge(self):
        b = c13_batch()
        b.anchors[0].mz = 249.0
        b.members["low"] = trace("low", 249.0, [1e3] * 8)
        records, _, _ = b.read()
        assert records["p"][VETOES_KEY][CARBON_COUNT]["verdict"] == "scan_edge"

    def test_a_halide_adduct_of_a_cho_neutral_sets_the_bias(self):
        # The batch reads 10 % too many carbons. Its calibrators are bromide
        # adducts: Br on the ion, none on the neutral.
        b = Batch(8)
        b.add(anchor("low", 100.0), [1e3] * 8)
        add_c13(b, "p", 249.1132, "C13H17ClO4", "C13H16ClO4-", 14.3, 8)
        for k, count in enumerate((8, 10, 12)):
            add_c13(
                b,
                f"k{k}",
                300.0 + 30 * k,
                f"C{count}H10O4",
                f"C{count}H10BrO4-",
                count * 1.1,
                8,
            )
        records, _, _ = b.read()
        fact = records["p"][VETOES_KEY][CARBON_COUNT]
        assert fact["bias_area"] == pytest.approx(0.1, abs=1e-3)
        assert fact["c_area"] == pytest.approx(13.0, abs=1e-2)

    def test_a_scan_edge_reading_leaves_the_bias(self):
        b = Batch(8)
        b.add(anchor("low", 100.0), [1e3] * 8)
        add_c13(b, "p", 249.1132, "C13H18O4", "C13H17O4-", 13, 8)
        # Under the lowest m/z plus 1 Da, reading twice its carbons.
        add_c13(b, "edge", 100.5, "C4H6O4", "C4H5O4-", 8, 8)
        records, _, _ = b.read()
        assert records["edge"][VETOES_KEY][CARBON_COUNT]["verdict"] == "scan_edge"
        fact = records["p"][VETOES_KEY][CARBON_COUNT]
        assert fact["bias_area"] == pytest.approx(0.0, abs=1e-3)

    def test_the_13c_slot_another_reading_holds_is_occupied(self):
        b = c13_batch(carbons=20)
        line = next(a for a in b.anchors if a.batch_peak_id == "c13")
        line.consensus_formula = "C9H8O6"
        line.consensus_ion_formula = "C9H7O6-"
        line.ionization_mechanism_id = "mech-h"
        line.consensus_tier = "assigned"
        b.members["c13"] = {
            s: Member(m.sample_peak_id, m.intensity, m.mz, role="M0")
            for s, m in b.members["c13"].items()
        }
        records, _, _ = b.read()
        fact = records["p"][VETOES_KEY][CARBON_COUNT]
        assert (fact["verdict"], fact["occupied"]) == ("untestable", 1.0)


def br_batch(line=True, n=6):
    mz = 186.9395
    b = Batch(n)
    b.add(
        anchor("br", mz, "C6H5BrO2", "C6H4BrO2-", "mech-h"), PARENT[:n], snr=[1e3] * n
    )
    if line:
        b.add(
            anchor("br81", mz + HIGH_OFFSETS["81Br"]),
            [h * 0.9728 for h in PARENT[:n]],
        )
    return b


class TestREQ:
    def test_a_missing_81br_line_along_a_br_reading_records_req(self):
        records, counts, _ = br_batch(line=False).read()
        vetoes = records["br"][VETOES_KEY]
        required = vetoes[REQUIRED_LINE]
        assert (required["verdict"], required["veto"]) == ("absent", True)
        (line,) = required["lines"]
        assert (line["label"], line["detectable"], line["present"]) == ("81Br", 6, 0)
        assert line["batch_peak_id"] is None
        assert {"check": "REQ", "record": REQUIRED_LINE} in vetoes[ISO_VETO]
        assert counts["required_absent"] == 1

    def test_the_line_standing_along_the_series_is_present(self):
        records, _, _ = br_batch().read()
        required = records["br"][VETOES_KEY][REQUIRED_LINE]
        assert (required["verdict"], required["veto"]) == ("present", False)
        assert required["lines"][0]["batch_peak_id"] == "br81"

    def test_the_batch_s_efficiency_is_read_from_its_own_lines(self):
        b = Batch(6)
        for k in range(3):
            mz = 150.0 + 20 * k
            b.add(
                anchor(f"cl{k}", mz, "C2H3ClO2", "C2H2ClO2-", "mech-h"),
                PARENT[:6],
                snr=[1e3] * 6,
            )
            b.add(
                anchor(f"l{k}", mz + HIGH_OFFSETS["37Cl"]),
                [h * 0.16 for h in PARENT[:6]],
            )
        records, _, _ = b.read()
        (line,) = records["cl0"][VETOES_KEY][REQUIRED_LINE]["lines"]
        assert line["efficiency"] == pytest.approx(0.5, abs=0.01)


def tof(b):
    for a in b.anchors:
        a.intensity_variable = "sum_peak_areas"
        a.mz_tol_ppm = TOF_TOL
    return b


class TestREQOnATof:
    def blended(self, n_blended, n=20):
        """A Br reading over ``n`` samples with no 81Br line, and in the first
        ``n_blended`` a taller peak 0.8 FWHM above where it would stand."""
        b = br_batch(line=False, n=n)
        target = b.anchors[0].mz + HIGH_OFFSETS["81Br"]
        fwhm = target / resolution_from_tol_ppm(TOF_TOL)
        b.add(
            anchor("near", target + 0.8 * fwhm),
            [h * 1.2 if i < n_blended else None for i, h in enumerate(PARENT[:n])],
        )
        return tof(b)

    def test_a_line_blended_into_a_taller_neighbour_is_untestable(self):
        records, counts, vetoes = self.blended(11).read()
        assert [
            t.anchor.batch_peak_id for t in vetoes.parents[0].blends["81Br"][1]
        ] == ["near"]
        required = records["br"][VETOES_KEY][REQUIRED_LINE]
        (line,) = required["lines"]
        assert (line["detectable"], line["blended"], line["present"]) == (20, 11, 0)
        assert (required["verdict"], required["veto"]) == ("untestable", False)
        assert counts["required_absent"] == 0

    def test_as_many_tested_as_blended_is_absent(self):
        records, _, _ = self.blended(10).read()
        required = records["br"][VETOES_KEY][REQUIRED_LINE]
        assert (required["lines"][0]["blended"], required["verdict"]) == (10, "absent")

    def test_a_peak_further_than_one_fwhm_is_no_blend(self):
        b = self.blended(11)
        target = b.anchors[0].mz + HIGH_OFFSETS["81Br"]
        fwhm = target / resolution_from_tol_ppm(TOF_TOL)
        near = next(a for a in b.anchors if a.batch_peak_id == "near")
        near.mz = target + 1.5 * fwhm
        b.members["near"] = trace("near", near.mz, [h * 1.2 for h in PARENT[:11]])
        # A batch peak in reach with no member in these samples.
        b.add(anchor("nearer", target - 0.8 * fwhm), [None] * 20)
        records, _, vetoes = tof(b).read()
        ((_, found),) = vetoes.parents[0].blends.items()
        assert {t.anchor.batch_peak_id for t in found[1]} == {"near", "nearer"}
        required = records["br"][VETOES_KEY][REQUIRED_LINE]
        assert (required["lines"][0]["blended"], required["verdict"]) == (0, "absent")

    def test_an_orbitrap_reads_no_blend(self):
        b = br_batch(line=False, n=20)
        records, _, vetoes = b.read()
        assert vetoes.parents[0].blends == {}
        assert records["br"][VETOES_KEY][REQUIRED_LINE]["lines"][0]["blended"] == 0


class TestHIGH:
    def test_a_co_varying_line_too_tall_for_the_formula_is_vetoed(self):
        mz = 199.0976
        b = Batch(8)
        heights = [1e5 * (1 + i) ** 1.5 for i in range(8)]
        b.add(anchor("p", mz, "C10H16O4", "C10H15O4-", "mech-h"), heights)
        b.add(anchor("o18", mz + HIGH_OFFSETS["18O"]), [0.5 * h for h in heights])
        records, counts, _ = b.read()
        high = records["p"][VETOES_KEY][LINE_TOO_HIGH]
        assert (high["verdict"], high["veto"]) == ("too_high", True)
        assert (high["line"]["label"], high["line"]["batch_peak_id"]) == ("18O", "o18")
        assert {"check": "HIGH", "record": LINE_TOO_HIGH} in records["p"][VETOES_KEY][
            ISO_VETO
        ]
        assert counts["high_too_high"] == 1

    def test_a_line_off_the_spacing_is_not_read(self):
        mz = 199.0976
        b = Batch(8)
        heights = [1e5 * (1 + i) ** 1.5 for i in range(8)]
        b.add(anchor("p", mz, "C10H16O4", "C10H15O4-", "mech-h"), heights)
        b.add(
            anchor("o18", mz + HIGH_OFFSETS["18O"] + 2e-6 * mz, mz_tol_ppm=5.0),
            [0.5 * h for h in heights],
        )
        records, _, vetoes = b.read()
        assert vetoes.parents[0].high["18O"] is None
        assert records["p"][VETOES_KEY][LINE_TOO_HIGH]["verdict"] == "consistent"


#: The batch's cluster ratio in the label's tests: ambient 14N nitrate puts
#: every cluster's 14N line far above the reagent's impurity.
K = 0.3


def add_reference(b, key, mz, formula, k=K, snr=1e3, n=None):
    """A CHO neutral committed on the labelled nitrate, and its 14N line at
    ``k`` of it: one of the batch's cluster references."""
    n = n or b.n
    heights = PARENT[:n]
    b.add(
        anchor(key, mz, formula, f"{formula}^NO3-", "mech-ln"), heights, snr=[snr] * n
    )
    b.add(anchor(f"{key}14", mz - DELTA_15N), [h * k for h in heights])


def label_batch(n=6, twin_x=1.0, twin_samples=None, purity=None, refs=3, k=K):
    """The reagent's ion and its 14N core, the pair under test (``x`` on the
    labelled nitrate, ``x14`` its 14N line at ``twin_x`` times the cluster
    ratio, committed on the 14N one), and ``refs`` cluster references."""
    core, analyte = 62.9854, 263.0903
    b = Batch(n)
    b.add(
        anchor("core", core, None, "^NO3-", "mech-r", consensus_role="reagent"),
        [1e7] * n,
        snr=[1e4] * n,
    )
    b.add(
        anchor(
            "core14",
            core - DELTA_15N,
            None,
            "NO3-",
            "mech-r",
            consensus_role="reagent",
            isotopologue_of="core",
        ),
        [1e7 * TWIN_RATIO] * n,
        snr=[1e4 * TWIN_RATIO] * n,
    )
    b.add(
        anchor("x", analyte, "C10H16O4", "C10H16O4^NO3-", "mech-ln"),
        PARENT[:n],
        snr=[1e3] * n,
    )
    b.add(
        anchor("x14", analyte - DELTA_15N, "C10H16O4", "C10H16NO7-", "mech-n"),
        [
            h * k * twin_x if twin_samples is None or i in twin_samples else None
            for i, h in enumerate(PARENT[:n])
        ],
        snr=[1e3 * k] * n,
    )
    for j in range(refs):
        add_reference(b, f"r{j}", 300.0 + 20 * j, f"C{12 + j}H20O5", k)
    return b


class TestTheLabel:
    def test_a_14n_line_at_3x_the_cluster_ratio_records_excess(self):
        records, counts, _ = label_batch(twin_x=3.0).read()
        line = records["x14"][VETOES_KEY][LABEL_LINE]
        assert line["state"] == "excess" and line["refuted"]
        assert line["excess"] == pytest.approx(3.0, rel=1e-3)
        assert line["cluster_ratio"] == pytest.approx(K)
        assert (line["n_references"], line["n_ratio"]) == (3, 6)
        assert line["partner_batch_peak_id"] == "x"
        assert not line["alien"]
        assert records["x14"][VETOES_KEY][LABEL_VETO] == [
            {"state": "excess", "record": LABEL_LINE}
        ]
        assert (counts["label_lines"], counts["label_refuted"]) == (1, 1)

    def test_at_the_cluster_ratio_far_above_the_impurity_it_is_consistent(self):
        records, counts, _ = label_batch().read()
        assert records["x"]["label_twin"]["read_ratio"] < K / 10
        line = records["x14"][VETOES_KEY][LABEL_LINE]
        assert line["state"] == "consistent" and not line["refuted"]
        assert not line["alien"]
        assert LABEL_VETO not in records["x14"][VETOES_KEY]
        assert counts["label_refuted"] == 0

    def test_the_pair_under_test_is_left_out_of_the_ratio(self):
        # With x in the pool, the median of K and 3 K would read 1.5: consistent.
        records, _, _ = label_batch(twin_x=3.0, refs=1).read()
        line = records["x14"][VETOES_KEY][LABEL_LINE]
        assert (line["n_references"], line["state"]) == (1, "excess")

    def test_without_a_reference_the_line_is_untestable(self):
        records, _, _ = label_batch(refs=0).read()
        line = records["x14"][VETOES_KEY][LABEL_LINE]
        assert (line["n_references"], line["state"], line["alien"]) == (
            0,
            "untestable",
            True,
        )

    def test_what_is_no_reference(self):
        b = label_batch(refs=0)
        add_reference(b, "nitro", 300.0, "C12H19NO7")  # not CHO
        add_reference(b, "dim", 320.0, "C13H20O5", snr=10.0)  # impurity unseen
        add_reference(b, "other", 360.0, "C15H20O5")
        b.anchors[-2].ionization_mechanism_id = "mech-h"  # not on the label
        add_reference(b, "short", 340.0, "C14H20O5")
        b.members["short14"] = {
            s: m for s, m in b.members["short14"].items() if s in ("s00", "s01")
        }
        records, _, _ = b.read()
        assert records["dim"]["label_twin"]["judged"] < 3
        assert records["x14"][VETOES_KEY][LABEL_LINE]["n_references"] == 0

    def test_a_14n_reading_with_no_labelled_twin_gets_the_ratio_too(self):
        b = label_batch(refs=3)
        # A 14N reading whose 15N partner is read as nothing: no twin of a
        # labelled ion, found by its spacing.
        y14 = b.add(
            anchor("y14", 400.0, "C11H18O4", "C11H18NO7-", "mech-n"),
            [h * K * 3 for h in PARENT[:6]],
        )
        b.add(anchor("y15", y14.mz + DELTA_15N), PARENT[:6])
        records, _, _ = b.read()
        line = records["y14"][VETOES_KEY][LABEL_LINE]
        assert line["partner_batch_peak_id"] == "y15"
        # x is no pair of y14's: it counts.
        assert (line["n_references"], line["state"]) == (4, "excess")

    def test_a_shadow_leaves_the_references(self):
        n = 50
        b = label_batch(n=n, refs=1)
        # A second reference whose 14N line, committed on the 14N nitrate, is
        # the 13C shadow of the ion above it, and runs far above the ratio.
        ref14 = 262.0932 + 40
        heights = [1e6 * (1 + (i % 7)) for i in range(n)]
        p = b.add(
            anchor("P", ref14 + SHADOW_DMZ - D13C, "C11H18O7", "C11H17O7-", "mech-h"),
            heights,
        )
        b.add(anchor("P13", p.mz + D13C), [h * 11 * R13C for h in heights])
        shadow = [
            0.1 * h * 11 * R13C * (1 + 0.01 * (i % 3)) for i, h in enumerate(heights)
        ]
        b.add(anchor("s14", ref14, "C10H16O4", "C10H16NO7-", "mech-n"), shadow)
        b.add(
            anchor("s", ref14 + DELTA_15N, "C10H16O4", "C10H16O4^NO3-", "mech-ln"),
            [h / (50 * K) * (1 + 0.5 * (i % 2)) for i, h in enumerate(shadow)],
            snr=[1e3] * n,
        )
        records, _, _ = b.read()
        assert records["s14"][VETOES_KEY][LABEL_LINE]["state"] == "shadow"
        line = records["x14"][VETOES_KEY][LABEL_LINE]
        # With s in the pool, the median of K and its ratio would read ~6 K.
        assert line["n_references"] == 1
        assert line["cluster_ratio"] == pytest.approx(K)

    def test_rule_c_leaves_the_14n_cluster_of_a_labelled_batch(self):
        records, _, vetoes = label_batch(n=8).read()
        assert records["x14"][VETOES_KEY][CARBON_COUNT]["verdict"] == "exempt_14N"
        (x,) = [p for p in vetoes.parents if p.trace.anchor.batch_peak_id == "x"]
        assert not x.exempt

    def test_a_15n_reading_without_its_14n_twin_records_no_twin(self):
        records, counts, _ = label_batch(twin_samples=(0,)).read()
        assert records["x"]["label_twin"]["verdict"] == "absent"
        assert records["x"][VETOES_KEY][LABEL_VETO] == [
            {"state": "no_twin", "record": "batch_checks.label_twin"}
        ]
        assert counts["no_twin"] == 1

    def test_a_14n_line_without_its_15n_partner_is_absent_and_alien(self):
        b = Batch(10)
        b.add(
            anchor("core", 62.9854, None, "^NO3-", "mech-r", consensus_role="reagent"),
            [1e7] * 10,
        )
        b.add(anchor("y14", 250.0, "C9H14O4", "C9H14NO7-", "mech-n"), PARENT[:10])
        records, counts, _ = b.read()
        line = records["y14"][VETOES_KEY][LABEL_LINE]
        assert (line["state"], line["alien"], line["n14"]) == ("absent", True, 10)
        assert line["partner_batch_peak_id"] is None
        assert counts["alien"] == 1

    def test_no_label_line_on_an_unlabelled_batch(self):
        b = Batch(6)
        b.add(anchor("y14", 250.0, "C9H14O4", "C9H14NO7-", "mech-n"), PARENT[:6])
        records, _, vetoes = b.read()
        assert vetoes.labels == []
        assert LABEL_LINE not in records.get("y14", {}).get(VETOES_KEY, {})

    def test_the_13c_shadow_of_the_ion_above(self):
        n = 50
        b = Batch(n)
        b.add(
            anchor("core", 62.9854, None, "^NO3-", "mech-r", consensus_role="reagent"),
            [1e7] * n,
        )
        line14 = 262.0932
        heights = [1e6 * (1 + (i % 7)) for i in range(n)]
        p = b.add(
            anchor("P", line14 + SHADOW_DMZ - D13C, "C11H18O7", "C11H17O7-", "mech-h"),
            heights,
        )
        b.add(anchor("P13", p.mz + D13C), [h * 11 * R13C for h in heights])
        b.add(
            anchor("y14", line14, "C10H16O4", "C10H16NO7-", "mech-n"),
            [0.1 * h * 11 * R13C * (1 + 0.01 * (i % 3)) for i, h in enumerate(heights)],
        )
        records, _, _ = b.read()
        line = records["y14"][VETOES_KEY][LABEL_LINE]
        assert line["shadow_batch_peak_id"] == "P"
        assert line["shadow"]["n"] == n
        assert (line["state"], line["alien"]) == ("shadow", True)


class TestTheHandedVetoes:
    def test_a_stripped_row_stands_for_sat(self):
        row = anchor(
            "row",
            201.0,
            "C9H12O5",
            "C9H11O5-",
            "mech-h",
            isotopologue_of="parent",
            provenance={
                MERGED_ISOTOPOLOGUE_OF_KEY: {
                    "batch_peak_id": "parent",
                    "label": "13C",
                    "displaced": {"formula": "C8H8O6", "ion_formula": "C8H7O6-"},
                }
            },
        )
        (sat,) = handed_vetoes(row, {"row": row})
        assert sat == {
            "check": "SAT",
            "record": "merged_isotopologue_of",
            "label": "13C",
            "parent_batch_peak_id": "parent",
            "formula": "C8H8O6",
            "ion_formula": "C8H7O6-",
        }
        row.isotopologue_of = None
        assert handed_vetoes(row, {"row": row}) == []

    def stamped(self, line_ion):
        """A bromine parent whose 81Br line the stamping stamped on a batch
        peak that reads ``line_ion``."""
        mz = 186.9395
        parent = anchor("p", mz, "C6H5BrO2", "C6H4BrO2-", "mech-h")
        line = anchor("line", mz + HIGH_OFFSETS["81Br"], "C6H7O5", line_ion, "mech-h")
        anchors = [parent, line]
        members = {
            "p": trace("p", parent.mz, PARENT[:6]),
            "line": trace("line", line.mz, [h * 0.9728 for h in PARENT[:6]]),
        }
        parents, lines, _ = batch_isotopologues.read_batch(
            batch_isotopologues.plan_batch(anchors, members),
            {},
            {},
            batch_peak_run_id="s",
        )
        parent.provenance = {DIAGNOSTIC_ISOTOPOLOGUES_KEY: parents["p"]}
        line.provenance = {STAMPED_ISOTOPOLOGUE_OF_KEY: lines["line"]}
        return {"p": parent, "line": line}

    def test_a_reading_stamped_as_a_bromine_line_it_cannot_make_stands_for_wd(self):
        by_id = self.stamped("C6H6O5-")
        (wd,) = handed_vetoes(by_id["line"], by_id)
        assert (wd["check"], wd["record"], wd["label"]) == ("WD", "stamped_as", "81Br")
        assert wd["parent_batch_peak_id"] == "p"
        assert handed_vetoes(by_id["p"], by_id) == []

    def test_a_line_that_reads_no_formula_is_no_wd(self):
        by_id = self.stamped("C6H6O5-")
        by_id["line"].consensus_formula = None
        assert handed_vetoes(by_id["line"], by_id) == []

    def test_a_reading_holding_bromine_is_no_wd(self):
        by_id = self.stamped("C2H2BrO2-")
        assert handed_vetoes(by_id["line"], by_id) == []

    def test_the_handed_vetoes_reach_the_record(self):
        by_id = self.stamped("C6H6O5-")
        b = Batch(6)
        for key in ("p", "line"):
            b.add(
                by_id[key], [h * (0.9728 if key == "line" else 1) for h in PARENT[:6]]
            )
        records, counts, _ = b.read()
        wd = records["line"][VETOES_KEY][ISO_VETO][-1]
        assert (wd["check"], wd["batch_peak_run_id"]) == ("WD", "s")
        assert counts["wd"] == 1

    def served(self, by_id):
        """The line's vetoes as the level reads them, after a checks run."""
        b = Batch(6)
        for key in ("p", "line"):
            b.add(
                by_id[key], [h * (0.9728 if key == "line" else 1) for h in PARENT[:6]]
            )
        records, _, _ = b.read()
        line = by_id["line"]
        line.provenance = {
            **line.provenance,
            BATCH_CHECKS_KEY: still_read(b.anchors, records)["line"],
        }
        return line

    def test_a_wd_is_served_while_its_stamp_stands(self):
        line = self.served(self.stamped("C6H6O5-"))
        assert [v["check"] for v in standing_vetoes(line)[ISO_VETO]] == ["WD"]
        stamp = line.provenance[STAMPED_ISOTOPOLOGUE_OF_KEY]
        # Stamped again by a later run: the WD read on the old stamp goes.
        line.provenance[STAMPED_ISOTOPOLOGUE_OF_KEY] = {
            **stamp,
            "batch_peak_run_id": "later",
        }
        assert ISO_VETO not in (standing_vetoes(line) or {})
        # Unstamped: it goes too.
        del line.provenance[STAMPED_ISOTOPOLOGUE_OF_KEY]
        assert ISO_VETO not in (standing_vetoes(line) or {})
        line.provenance[STAMPED_ISOTOPOLOGUE_OF_KEY] = stamp
        assert standing_vetoes(line)[ISO_VETO][0]["check"] == "WD"

    def test_a_sat_is_served_while_its_strip_stands(self):
        strip = {
            "batch_peak_id": "parent",
            "label": "13C",
            "displaced": {"formula": "C8H8O6", "ion_formula": "C8H7O6-"},
        }
        row = anchor(
            "row",
            201.0,
            "C9H12O5",
            "C9H11O5-",
            "mech-h",
            isotopologue_of="parent",
            provenance={MERGED_ISOTOPOLOGUE_OF_KEY: strip},
        )
        b = Batch(6)
        b.add(row, PARENT[:6])
        records, counts, _ = b.read()
        assert counts["sat"] == 1
        row.provenance[BATCH_CHECKS_KEY] = still_read(b.anchors, records)["row"]
        assert [v["check"] for v in standing_vetoes(row)[ISO_VETO]] == ["SAT"]
        row.provenance[MERGED_ISOTOPOLOGUE_OF_KEY] = {**strip, "label": "34S"}
        assert ISO_VETO not in (standing_vetoes(row) or {})
        row.provenance[MERGED_ISOTOPOLOGUE_OF_KEY] = strip
        row.isotopologue_of = None  # the strip released
        assert ISO_VETO not in (standing_vetoes(row) or {})

    def test_the_vetoes_read_here_always_stand(self):
        assert handed_stands({"check": "C"}, anchor("a", 100.0))
        assert not handed_stands(
            {"check": "WD", "parent_batch_peak_id": "p"}, anchor("a", 100.0)
        )


class TestTheRecord:
    def test_the_write_keeps_the_vetoes_and_what_they_name(self):
        b = c13_batch("C20H32O4", "C20H31O4-")
        records, _, _ = b.read()
        kept = still_read(b.anchors, records)
        assert kept["p"][VETOES_KEY][ISO_VETO][0]["check"] == "C"
        assert kept["p"]["ion_formula"] == "C20H31O4-"
        gone = [a for a in b.anchors if a.batch_peak_id != "c13"]
        left = still_read(gone, records)["p"][VETOES_KEY]
        assert CARBON_COUNT not in left and ISO_VETO not in left
        assert LINE_TOO_HIGH in left

    def test_still_named_drops_a_fact_and_its_veto_together(self):
        vetoes = {
            CARBON_COUNT: {"veto": True, "batch_peak_id": "gone"},
            REQUIRED_LINE: {"veto": True, "lines": [{"batch_peak_id": "here"}]},
            ISO_VETO: [
                {"check": "C", "record": CARBON_COUNT},
                {"check": "REQ", "record": REQUIRED_LINE},
                {"check": "SAT", "record": "merged_isotopologue_of"},
            ],
        }
        kept = still_named(vetoes, {"here": object()})
        assert CARBON_COUNT not in kept
        assert [v["check"] for v in kept[ISO_VETO]] == ["REQ", "SAT"]
        # HIGH names its line under ``line``.
        high = {"veto": True, "line": {"batch_peak_id": "gone"}}
        assert still_named({LINE_TOO_HIGH: high}, {}) is None
        kept = still_named({LINE_TOO_HIGH: high}, {"gone": object()})
        assert kept[ISO_VETO] == [{"check": "HIGH", "record": LINE_TOO_HIGH}]
        assert still_named({CARBON_COUNT: {"batch_peak_id": "gone"}}, {}) is None
        assert still_named(None, {}) is None

    def test_the_record_served_leaves_the_vetoes_out_and_the_level_reads_them(self):
        b = c13_batch("C20H32O4", "C20H31O4-")
        records, _, _ = b.read()
        p = next(a for a in b.anchors if a.batch_peak_id == "p")
        p.provenance = {BATCH_CHECKS_KEY: still_read(b.anchors, records)["p"]}
        assert standing_batch_checks_record(p) is None
        assert standing_vetoes(p)[CARBON_COUNT]["veto"]
        p.consensus_ion_formula = "C20H29O4-"
        assert standing_vetoes(p) is None

    def test_vetoes_naming_a_batch_peak_that_went_leave_the_other_facts(self):
        b = label_batch()
        x14 = next(a for a in b.anchors if a.batch_peak_id == "x14")
        record = {
            "formula": x14.consensus_formula,
            "ion_formula": x14.consensus_ion_formula,
            "ionization_mechanism_id": x14.ionization_mechanism_id,
            "label_twin": {"verdict": "present", "batch_peak_id": None},
            VETOES_KEY: {
                LABEL_LINE: {"state": "excess", "partner_batch_peak_id": "x"},
                LABEL_VETO: [{"state": "excess", "record": LABEL_LINE}],
            },
        }
        kept = still_read([x14], {"x14": record})
        assert "label_twin" in kept["x14"]
        assert VETOES_KEY not in kept["x14"]

    def test_a_record_with_a_fact_serves_the_fact_and_not_the_vetoes(self):
        b = label_batch(twin_samples=(0,))
        records, _, _ = b.read()
        x = next(a for a in b.anchors if a.batch_peak_id == "x")
        x.provenance = {BATCH_CHECKS_KEY: still_read(b.anchors, records)["x"]}
        served = standing_batch_checks_record(x)
        assert served["label_twin"]["verdict"] == "absent"
        assert VETOES_KEY not in served
        assert standing_vetoes(x)[LABEL_VETO][0]["state"] == "no_twin"

    def test_the_consensus_carries_them(self):
        b = c13_batch("C20H32O4", "C20H31O4-")
        records, _, _ = b.read()
        record = still_read(b.anchors, records)["p"]
        member = SimpleNamespace(
            sample_item_id="s00",
            assigned_formula="C20H32O4",
            ion_formula="C20H31O4-",
            ionization_mechanism_id="mech-h",
            tier="assigned",
            fit_score=0.9,
            intensity=1e5,
            role="M0",
            isotopologue_of=None,
            provenance=None,
        )
        consensus = compute_consensus([member], batch_peak_id="p", batch_checks=record)
        assert consensus.provenance[BATCH_CHECKS_KEY][VETOES_KEY] == record[VETOES_KEY]

    def test_every_line_s_peaks_are_read(self):
        b = c13_batch()
        plan = plan_batch(b.anchors, b.members, NOTATIONS, {"mode-1": None})
        need = needed_peaks(plan_vetoes(plan.traces, NOTATIONS))
        assert {"p-0", "p13-0"} <= need["s00"]
        assert merged_needs({"a": {"1"}}, {"a": {"2"}, "b": {"3"}}) == {
            "a": {"1", "2"},
            "b": {"3"},
        }
        assert snr_of({"a": {"1": PeakValue(5.0), "2": PeakValue()}}) == {
            "a": {"1": 5.0}
        }
