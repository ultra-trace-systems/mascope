"""A reading's isotope lines over its files and peaky's tests a, b, c and k
(``isotope_line_facts``), recorded as facts (MAS-1699).

The spectra are stated: a filler of faint peaks sets each sample's height
gate, and each line stands where its reading's envelope predicts it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    BATCH_CHECKS_KEY,
    CALIBRATED_WINDOW_KEY,
    VETOES_KEY,
)
from mascope_backend.api.new.peak_assignments.batch_vetoes import CARBON_COUNT
from mascope_backend.api.new.peak_assignments.isotope_line_facts import (
    ISOTOPE_LINES,
    LineCache,
    Member,
    batch_competitor_ions,
    batch_line_tests,
    candidate_lines,
    labelled_nitrate,
    peak_roles,
    record_isotope_lines,
    rule_c_count,
    sample_twin_ratio,
)
from mascope_backend.api.new.peak_assignments.line_facts import predicted_envelope
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    COMPETITORS,
    PEAK_FACTS,
)
from mascope_tools.composition.line_tests import (
    FREE,
    NMIN_ONE_FILE,
    OCCUPIED,
    OFFSCAN,
    SHADOWED,
    Candidate,
    FileLines,
    Line,
    Seen,
    contradiction_b,
    judge_lines,
)
from mascope_tools.composition.profiles import get_reagent_profile


#: The committed reading: a CHO acid's [M-H]- ion, its peak's height and S/N.
NEUTRAL = "C10H16O3"
ION = "C10H15O3-"
HEIGHT = 1.0e5
SNR = 1000.0

#: Every sample's match window.
MATCH_PPM = 3.0

#: A resolving power, for the lines' widths.
RESOLUTION = 100_000.0


def resolution(_mz: float) -> float:
    return RESOLUTION


def envelope(ion: str) -> dict[str, tuple[float, float]]:
    """An ion's lines by label: m/z and share of its own line."""
    mzs, shares, labels = predicted_envelope(ion, 1e-4, resolution)
    return {
        str(label): (float(mz), float(share))
        for mz, share, label in zip(mzs, shares, labels)
    }


def own_mz(ion: str) -> float:
    return envelope(ion)["M0"][0]


class Sample:
    """A sample's peaks, stated one by one over a faint filler."""

    def __init__(
        self,
        name: str,
        *,
        span: tuple[float, float] = (50.0, 600.0),
        filler: float = 400.0,
        resolving=resolution,
    ):
        self.name = name
        self.span = span
        self.resolving = resolving
        # The filler: 300 faint peaks far from every line the tests read, from
        # ``filler`` on, so the height gate (their 1st percentile) is about 100.
        self.peaks: list[tuple[str, float, float, float]] = [
            (f"{name}-f{i}", filler + 0.37 * i, 100.0 + i, 10.0) for i in range(300)
        ]

    def add(self, peak_id: str, mz: float, height: float, snr: float | None = None):
        self.peaks.append(
            (peak_id, mz, height, SNR * height / HEIGHT if snr is None else snr)
        )
        return peak_id

    def spectrum(self) -> SpectrumLines:
        ids, mzs, heights, snrs = zip(*self.peaks)
        return SpectrumLines(ids, mzs, heights, snrs, self.resolving, self.span)

    def heights(self) -> list[float]:
        return [height for _, _, height, _ in self.peaks]


def committed(row_id: str, peak: str, formula: str = NEUTRAL, ion: str = ION) -> dict:
    return {
        "peak_assignment_id": row_id,
        "sample_peak_id": peak,
        "sample_peak_intensity": HEIGHT,
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": "im-1",
        "mz_error_ppm": 0.0,
        "provenance": {PEAK_FACTS: {}},
    }


def sample_with(
    name: str,
    lines: dict[str, float],
    *,
    ion: str = ION,
    formula: str = NEUTRAL,
    span=(50.0, 600.0),
    filler: float = 400.0,
) -> tuple[Sample, dict]:
    """A sample holding the reading's own peak and the lines named, each at
    the share of its prediction given."""
    sample = Sample(name, span=span, filler=filler)
    lines_of = envelope(ion)
    peak = sample.add(f"{name}-own", lines_of["M0"][0], HEIGHT)
    for label, factor in lines.items():
        mz, share = lines_of[label]
        sample.add(f"{name}-{label}", mz, HEIGHT * share * factor)
    return sample, committed(f"{name}-row", peak, formula, ion)


def record(sample: Sample, rows: list[dict], **kw) -> dict:
    return record_isotope_lines(
        rows,
        spectrum=sample.spectrum(),
        heights=sample.heights(),
        mz_tolerance_ppm=MATCH_PPM,
        notation_by_id=kw.pop("notation_by_id", {"im-1": "[M-H]-"}),
        resolution=resolution,
        sample=sample.name,
        **kw,
    )


def fact(row: dict) -> dict:
    return row["provenance"][PEAK_FACTS][ISOTOPE_LINES]


def line_of(row: dict, label: str) -> dict:
    return next(entry for entry in fact(row)["lines"] if entry["label"] == label)


# --- One sample --------------------------------------------------------------------


def test_a_line_in_band_is_recorded_with_its_ratio():
    sample, row = sample_with("s", {"13C": 1.0})
    run = record(sample, [row])
    assert run["read"] and run["rows"] == 1 and 90 < run["gate"] < 110
    c13 = line_of(row, "13C")
    assert c13["state"] == FREE and c13["testable"] is True
    assert c13["seen_over_predicted"] == pytest.approx(1.0, abs=0.01)
    assert c13["in_band"] is True and c13["outcome"] == "ok"
    assert fact(row)["source"]["matched"] == {
        "neutral": ["C"],
        "adduct": [],
        "lines": ["13C"],
    }
    assert fact(row)["source"]["contradicted"] is False


def test_a_line_too_low_in_its_one_file_contradicts_the_one_file_source():
    sample, row = sample_with("s", {"13C": 0.3})
    record(sample, [row])
    c13 = line_of(row, "13C")
    assert c13["outcome"] == "lo" and c13["in_band"] is False
    source = fact(row)["source"]
    assert source["nmin"] == 1 and source["contradicted"] is True
    assert source["a"][0]["line"] == "13C" and source["a"][0]["what"] == "too low"


def test_a_line_at_the_scan_edge_is_untestable_neither_absent_nor_matched():
    # The scan ends a quarter unit above the reading's 13C line.
    top = envelope(ION)["13C"][0] + 0.25
    sample, row = sample_with("s", {}, span=(50.0, top), filler=60.0)
    record(sample, [row])
    c13 = line_of(row, "13C")
    assert c13["state"] == OFFSCAN and c13["testable"] is False
    assert c13["why"] == OFFSCAN and "outcome" not in c13
    # Its 13C slot is off the scan with it, so no carbon count is read.
    assert "c13_slot" not in fact(row) and "c" not in fact(row)["source"]
    source = fact(row)["source"]
    assert source["a"] == [] and source["matched"]["lines"] == []
    assert source["contradicted"] is False


def test_a_line_only_an_artifact_holds_is_shadowed():
    # The artifact is under half the line's height: it shadows the line as
    # the only peak in its window, not as a tall neighbour.
    sample, row = sample_with("s", {"13C": 0.3})
    record(sample, [row], artifact_peak_ids={"s-13C"})
    assert line_of(row, "13C")["state"] == SHADOWED
    # Nor is it the 13C slot: no carbon count is read off it.
    assert "c13_slot" not in fact(row)
    assert fact(row)["source"]["contradicted"] is False


def test_another_readings_line_occupies_it_the_readings_own_line_does_not():
    sample, row = sample_with("s", {"13C": 1.0})
    other = committed("other", "s-13C", "C9H12O4", "C9H11O4-")
    record(sample, [row, other])
    assert line_of(row, "13C")["state"] == OCCUPIED
    sample, row = sample_with("s", {"13C": 1.0})
    child = {
        "peak_assignment_id": "child",
        "sample_peak_id": "s-13C",
        "role": "iso_child",
        "owner_peak_assignment_id": row["peak_assignment_id"],
        "assigned_formula": NEUTRAL,
    }
    record(sample, [row, child])
    entry = line_of(row, "13C")
    assert entry["state"] == FREE and entry["own_line"] is True


def test_a_reagents_peak_occupies_a_line():
    sample, row = sample_with("s", {"13C": 1.0})
    reagent = {"peak_assignment_id": "r", "sample_peak_id": "s-13C", "role": "reagent"}
    record(sample, [row, reagent])
    assert line_of(row, "13C")["state"] == OCCUPIED


@pytest.mark.parametrize("error_ppm", [0.0, 2.5, -2.5])
def test_a_line_is_read_about_the_place_the_rows_own_peak_gives_it(error_ppm):
    # The row's peak, and so its line, sit where its mass error puts them:
    # the line is not moved by that error again. A peak 4 ppm past the line,
    # on either side, is outside the 3 ppm window whatever the row's error.
    # Each peak is under half the line's height, so it shadows nothing.
    mz, share = envelope(ION)["13C"]
    for side, state in ((1, "absent"), (-1, "absent"), (0.5, FREE)):
        sample, row = sample_with("s", {})
        sample.add("s-past", mz * (1 + side * 4e-6), 0.3 * HEIGHT * share)
        row["mz_error_ppm"] = error_ppm
        record(sample, [row])
        assert line_of(row, "13C")["state"] == state


def test_peak_roles_rank_an_artifact_first():
    roles = peak_roles(
        [
            {
                "sample_peak_id": "p",
                "role": "iso_child",
                "owner_peak_assignment_id": "x",
            },
            {
                "sample_peak_id": "p",
                "role": "M0",
                "assigned_formula": "C",
                "peak_assignment_id": "y",
            },
        ],
        {"q"},
    )
    assert roles["p"].kind == "M0" and roles["q"].kind == "artifact"


#: CHO acids' [M-H]- readings, each with its ion.
ACIDS = [
    ("C10H16O3", "C10H15O3-"),
    ("C9H14O4", "C9H13O4-"),
    ("C8H12O5", "C8H11O5-"),
    ("C11H18O2", "C11H17O2-"),
]


def test_the_runs_efficiency_corrects_every_rows_prediction():
    rows, sample = [], Sample("s")
    for index, (neutral, ion) in enumerate(ACIDS):
        lines_of = envelope(ion)
        peak = sample.add(f"own{index}", lines_of["M0"][0], HEIGHT)
        sample.add(f"c{index}", lines_of["13C"][0], HEIGHT * lines_of["13C"][1] * 0.7)
        rows.append(committed(f"r{index}", peak, neutral, ion))
    run = record(sample, rows)
    assert run["efficiency"]["C"]["efficiency"] == pytest.approx(0.7, abs=0.01)
    assert run["efficiency"]["C"]["readings"] == 4
    for row in rows:
        c13 = line_of(row, "13C")
        assert c13["seen_over_predicted"] == pytest.approx(1.0, abs=0.02)
        assert c13["in_band"] is True


#: A bromine reading's lines, each in band.
BROMIDE_LINES = {"13C": 1.0, "81Br": 1.0, "13C+81Br": 1.0}


def test_a_competitor_predicting_under_a_quarter_of_an_in_band_line_is_excluded():
    # A bromide [M-H]- reading whose 81Br line is in band, and a Br-free
    # competitor in its window whose M+2 line is a fraction of it.
    ion = "C6H4BrO-"
    sample, row = sample_with("s", BROMIDE_LINES, ion=ion, formula="C6H5BrO")
    row["provenance"][PEAK_FACTS][COMPETITORS] = {
        "competitors": [
            {
                "ion": "C7H7O2S-",
                "readings": [{"formula": "C7H8O2S", "mechanism": "[M-H]-"}],
            },
            {
                "ion": "C5H3BrNO-",
                "readings": [{"formula": "C5H4BrNO", "mechanism": "[M-H]-"}],
            },
        ],
        "not_counted": [],
    }
    record(sample, [row])
    source = fact(row)["source"]
    outcomes = {entry["ion"]: entry for entry in source["excluded"]}
    assert source["competitors_tested"] == 2 and "C5H3BrNO-" not in outcomes
    assert outcomes["C7H7O2S-"]["b"][0]["line"] == "81Br"
    assert outcomes["C7H7O2S-"]["files"] == 1


def test_a_competitors_line_however_faint_stands_against_anothers_line():
    # A row at five times its sample's gate. One competitor's 13C line is in
    # band there at about the gate. Another competitor, and the committed
    # reading, of seven carbons each, predict a 13C line there at under a
    # tenth of their own line, yet four times that is more than the line:
    # (b) excludes neither. Predicted only to a tenth, they would predict
    # nothing there, and (b) would exclude them.
    ion, neutral = "C7H11O3-", "C7H12O3"
    sample = Sample("s")
    peak = sample.add("s-own", own_mz(ion), 500.0)
    ten = envelope("C10H15O3-")["13C"]
    sample.add("s-13C", own_mz(ion) + ten[0] - own_mz("C10H15O3-"), 107.0)
    row = committed("s-row", peak, neutral, ion)
    row["provenance"][PEAK_FACTS][COMPETITORS] = {
        "competitors": [
            {
                "ion": "C10H15O3-",
                "readings": [{"formula": "C10H16O3", "mechanism": "[M-H]-"}],
            },
            {
                "ion": "C7H11NO2-",
                "readings": [{"formula": "C7H12NO2", "mechanism": "[M-H]-"}],
            },
        ],
    }
    run = record(sample, [row])
    # The line is in band for the first competitor, and over the gate.
    assert 2.0 * 500.0 * ten[1] > 107.0 > run["gate"]
    assert 0.05 < envelope(ion)["13C"][1] < 0.1
    source = fact(row)["source"]
    assert source["competitors_tested"] == 2
    assert source["excluded"] == [] and source["b"] == []


def test_b_reads_a_competitors_line_at_under_a_hundredth_of_its_own():
    # A row at 50 times the gate. A competitor's 15N line is predicted at
    # 0.0073 of its own line: 36.6 counts, and four times that is 146.
    # Another candidate's line stands there in band at 1.2 times the gate.
    # The competitor stands; predicted only to a hundredth, it would predict
    # nothing there, and (b) would exclude it.
    gate, height = 100.0, 5000.0
    competitor = candidate_lines("H5N2+", resolution, tof=False)
    (n15,) = [line for line in competitor if line.label == "15N"]
    assert 0.007 < n15.ratio < 0.0075
    stated = Line("15N", {"15N": 1}, ("N",), 0.045, n15.offset, 1)
    seen = {"15N": Seen(FREE, 1.2 * gate, n15.offset)}
    files = [FileLines("s", height, None, gate, 4e-4, 2e-4, seen)]
    other = Candidate("other", [stated], judge_lines([stated], files, {}))
    against = Candidate("H5N2+", competitor, [])
    contradiction_b([other, against], {}, NMIN_ONE_FILE)
    assert other.records[0].per[0][2] is True and against.b == []


def test_a_line_under_half_the_gate_is_not_read_but_the_14n_line_is():
    # A labelled cluster at 20 times the gate: its 18O line is predicted
    # under half the gate, and the peak there is not read. Its reagent's 14N
    # line, as faint, is read: test (b) reads that line at any height.
    ion, neutral = "C5H8O4^NO3-", "C5H8O4"
    lines = envelope(ion)
    sample = Sample("s")
    peak = sample.add("s-own", lines["M0"][0], 2000.0)
    for label in ("18O", "14N"):
        mz, share = lines[label]
        sample.add(f"s-{label}", mz, 2000.0 * share)
    row = committed("s-row", peak, neutral, ion)
    run = record(sample, [row])
    assert 2000.0 * max(lines["18O"][1], lines["14N"][1]) < 0.5 * run["gate"]
    read = {entry["label"]: entry for entry in fact(row)["lines"]}
    assert "18O" not in read and read["14N"]["state"] == FREE


def test_a_line_predicted_over_half_the_gate_and_seen_over_it_counts_in_b():
    # A row at 20 times the gate: its 13C line is predicted at 0.85 of the
    # gate and seen in band at 1.5 times it, over the gate, where (b) reads
    # an in-band line. A one-carbon competitor predicts a fifth of the gate
    # there: (b) excludes it. Read only from the gate up, the line would go
    # unread, and the competitor would stand.
    ion, neutral = "C4H5O4-", "C4H6O4"
    lines = envelope(ion)
    sample = Sample("s")
    peak = sample.add("s-own", lines["M0"][0], 2000.0)
    sample.add("s-13C", lines["13C"][0], 150.0)
    row = committed("s-row", peak, neutral, ion)
    row["provenance"][PEAK_FACTS][COMPETITORS] = {
        "competitors": [
            {
                "ion": "CH3N2O5-",
                "readings": [{"formula": "CH4N2O5", "mechanism": "[M-H]-"}],
            }
        ]
    }
    run = record(sample, [row])
    assert 0.5 * run["gate"] < 2000.0 * lines["13C"][1] < run["gate"] < 150.0
    (line,) = fact(row)["lines"]
    assert line["label"] == "13C" and line["in_band"] is True
    (outcome,) = fact(row)["source"]["excluded"]
    assert outcome["ion"] == "CH3N2O5-" and outcome["b"][0]["line"] == "13C"


def test_the_line_cache_keeps_a_tofs_lines_apart():
    cache = LineCache(resolution)
    orbitrap = cache("C6H4BrO-", tof=False)
    tof = cache("C6H4BrO-", tof=True)
    assert [line.testable for line in orbitrap] != [line.testable for line in tof]
    assert cache("C6H4BrO-", tof=False) is orbitrap


def test_a_line_in_band_for_the_committed_reading_excludes_at_twice():
    # The committed bromide's 81Br line is in band. A chloride competitor
    # predicts its 37Cl line there, a third of the 81Br one: four times that
    # is more than the line, twice it is less. On the committed reading's
    # line, twice is the bar.
    ion = "C6H4BrO-"
    sample, row = sample_with("s", BROMIDE_LINES, ion=ion, formula="C6H5BrO")
    row["provenance"][PEAK_FACTS][COMPETITORS] = {
        "competitors": [
            {
                "ion": "C6H4ClO-",
                "readings": [{"formula": "C6H5ClO", "mechanism": "[M-H]-"}],
            }
        ],
    }
    record(sample, [row])
    (outcome,) = fact(row)["source"]["excluded"]
    assert outcome["ion"] == "C6H4ClO-" and set(outcome) == {
        "ion",
        "list",
        "files",
        "b",
    }
    assert outcome["b"][0]["line"] == "81Br"
    assert outcome["b"][0]["over_committed_band"] == 1


def test_a_37cl_line_is_shadowed_by_a_neighbour_within_one_width_only():
    # A chloride's 37Cl line, its window empty, a tall peak 1.25 widths off:
    # a 37Cl line reads its neighbours within one width, so it is absent; a
    # 13C line with the same neighbour is shadowed (1.5 widths).
    ion = "C6H4ClO-"
    lines_of = envelope(ion)
    sample, row = sample_with("s", {}, ion=ion, formula="C6H5ClO")
    for label in ("37Cl", "13C"):
        mz = lines_of[label][0]
        sample.add(f"s-by-{label}", mz + 1.25 * mz / RESOLUTION, HEIGHT)
    record(sample, [row])
    assert line_of(row, "37Cl")["state"] == "absent"
    assert line_of(row, "13C")["state"] == SHADOWED


def test_the_81br_line_of_a_bromide_cluster_is_the_adducts():
    ion = "C6H6OBr-"
    sample, row = sample_with("s", BROMIDE_LINES, ion=ion, formula="C6H6O")
    record(sample, [row])
    matched = fact(row)["source"]["matched"]
    assert "81Br" in matched["lines"]
    assert matched["adduct"] == ["Br"] and "Br" not in matched["neutral"]


def test_a_run_without_its_match_window_reads_nothing():
    sample, row = sample_with("s", {"13C": 1.0})
    found = record_isotope_lines(
        [row],
        spectrum=sample.spectrum(),
        heights=sample.heights(),
        mz_tolerance_ppm=None,
        notation_by_id={},
    )
    assert found == {"read": False, "why": "no_match_window"}
    assert ISOTOPE_LINES not in row["provenance"][PEAK_FACTS]


def test_a_labelled_nitrate_profile_reads_the_twin():
    assert labelled_nitrate(get_reagent_profile("NO3_15N"))
    assert not labelled_nitrate(get_reagent_profile("NO3"))


def test_candidate_lines_keep_one_line_per_name():
    lines = candidate_lines(ION, resolution, tof=False)
    labels = [line.label for line in lines]
    assert len(labels) == len(set(labels)) and "13C" in labels


# --- A batch -----------------------------------------------------------------------


def anchor(peak_id: str = "bp", *, provenance=None, ion=ION, formula=NEUTRAL):
    return SimpleNamespace(
        batch_peak_id=peak_id,
        ionization_mode_id="mode-1",
        consensus_ion_formula=ion,
        consensus_formula=formula,
        ionization_mechanism_id="im-1",
        mz=own_mz(ion),
        provenance=provenance or {},
    )


def members_of(factors: list[float], *, also=None, run=None, **kw) -> list[Member]:
    """One member per sample, its 13C line at each factor of its prediction
    and the lines ``also`` names at theirs, each run recorded with ``run``'s
    arguments."""
    out = []
    for index, factor in enumerate(factors):
        sample, row = sample_with(f"s{index}", {"13C": factor, **(also or {})}, **kw)
        record(sample, [row], **(run or {}))
        out.append(Member(f"s{index}", HEIGHT, fact(row)))
    return out


def test_a_line_too_low_in_four_of_five_samples_contradicts_the_batch_peak():
    members = members_of([0.3, 0.3, 0.3, 0.3, 1.0])
    found, run = batch_line_tests([anchor()], {"bp": members})
    peak = found["bp"]
    assert peak["nmin"] == 3 and peak["files"] == 5
    assert peak["contradicted"] is True
    assert peak["a"] == [
        {
            "line": "13C",
            "ratio": peak["a"][0]["ratio"],
            "what": "too low",
            "bad": 4,
            "tested": 5,
        }
    ]
    assert run["contradicted"] == 1 and run["modes"][0]["nmin"] == 3


def test_three_of_five_too_low_holds_and_the_line_does_not_match():
    members = members_of([0.3, 0.3, 0.3, 1.0, 1.0])
    peak = batch_line_tests([anchor()], {"bp": members})[0]["bp"]
    assert peak["contradicted"] is False
    assert peak["matched"]["lines"] == []


def test_a_batch_of_one_sample_is_a_one_file_source():
    peak = batch_line_tests([anchor()], {"bp": members_of([0.3])})[0]["bp"]
    assert peak["nmin"] == 1 and peak["contradicted"] is True


def test_a_sample_whose_run_recorded_no_lines_is_still_one_of_the_files():
    # One sample's run recorded its lines, nineteen others' runs none: a batch
    # of twenty samples, its one testable file deciding nothing.
    recorded = members_of([0.3])
    unrecorded = [Member(f"old{index}", HEIGHT, None) for index in range(19)]
    found, run = batch_line_tests([anchor()], {"bp": recorded + unrecorded})
    peak = found["bp"]
    assert peak["nmin"] == 3 and peak["files"] == 1
    assert peak["contradicted"] is False and peak["a"] == []
    assert run["modes"][0]["nmin"] == 3 and run["modes"][0]["samples"] == 20


def test_a_batch_peak_none_of_whose_members_recorded_counts_its_samples():
    # Another batch peak of the mode has members only in samples whose runs
    # recorded no lines: they are still the mode's files.
    others = [Member(f"old{index}", HEIGHT, None) for index in range(2)]
    found, run = batch_line_tests(
        [anchor(), anchor("other")], {"bp": members_of([0.3]), "other": others}
    )
    assert set(found) == {"bp"}
    assert found["bp"]["nmin"] == 3 and found["bp"]["contradicted"] is False
    assert run["modes"][0]["samples"] == 3


def test_the_brightest_member_of_a_sample_stands_for_it():
    good, bad = members_of([1.0])[0], members_of([0.3])[0]
    members = [Member("s0", 1.0, bad.fact), Member("s0", 2.0, good.fact)]
    peak = batch_line_tests([anchor()], {"bp": members})[0]["bp"]
    assert peak["files"] == 1 and peak["contradicted"] is False


def checks_record(carbon: dict) -> dict:
    return {
        BATCH_CHECKS_KEY: {
            "ion_formula": ION,
            "formula": NEUTRAL,
            "ionization_mechanism_id": "im-1",
            VETOES_KEY: {CARBON_COUNT: carbon},
        }
    }


def test_c_reads_rule_c_where_the_batch_read_it():
    carbon = {
        "verdict": "agree",
        "c_area": 14.0,
        "se_area": 0.2,
        "n_used": 9,
        "occupied": 0.0,
    }
    found = anchor(provenance=checks_record(carbon))
    observed, _bias, unreadable = rule_c_count(found)
    assert observed.count == 14.0 and observed.source == "rule_c" and not unreadable
    peak = batch_line_tests([found], {"bp": members_of([1.0] * 3)})[0]["bp"]
    assert peak["c"]["verdict"] == "contradicts" and peak["c"]["source"] == "rule_c"
    assert peak["contradicted"] is True


def test_c_falls_back_to_the_members_13c_lines():
    carbon = {"verdict": "untestable", "reason": "no_area", "c_area": None, "n_used": 9}
    found = anchor(provenance=checks_record(carbon))
    assert rule_c_count(found)[0] is None
    peak = batch_line_tests([found], {"bp": members_of([1.0] * 3)})[0]["bp"]
    assert peak["carbon"]["source"] == "per_file" and peak["carbon"]["n"] == 3
    assert peak["c"]["verdict"] == "agrees"


@pytest.mark.parametrize("verdict", ["scan_edge", "exempt_14N"])
def test_c_reads_no_count_at_the_scan_edge_nor_of_an_exempt_14n_cluster(verdict):
    # Rule C says the count cannot be read: (c) reads none, not the members'
    # own 13C lines either.
    found = anchor(provenance=checks_record({"verdict": verdict}))
    assert rule_c_count(found)[2] is True
    peak = batch_line_tests([found], {"bp": members_of([1.0] * 3)})[0]["bp"]
    assert "carbon" not in peak and "c" not in peak


def test_c_reads_no_count_on_a_tof():
    # At R 5000 an N4 ion's M+1 line merges 15N into 13C, 19 ppm under the
    # 13C slot: the slot reads empty, and the count, 0 carbons, contradicts
    # the reading. The contract reads no carbon count on a TOF, whose 13C
    # line is blended with the +H homologue: there (c) tests nothing.
    ion, neutral = "C2H9N4O2+", "C2H8N4O2"
    mzs, shares, labels = predicted_envelope(ion, 1e-4, lambda _mz: 5000.0)
    lines = {str(label): (mz, share) for mz, share, label in zip(mzs, shares, labels)}
    sources = {}
    for instrument in ("orbitrap", "tof"):
        sample = Sample("s", resolving=lambda _mz: 5000.0)
        peak = sample.add("s-own", lines["M0"][0], HEIGHT)
        sample.add("s-13C", lines["13C"][0], HEIGHT * lines["13C"][1])
        row = committed("s-row", peak, neutral, ion)
        record_isotope_lines(
            [row],
            spectrum=sample.spectrum(),
            heights=sample.heights(),
            mz_tolerance_ppm=MATCH_PPM,
            notation_by_id={"im-1": "[M+H]+"},
            resolution=sample.resolving,
            instrument_type=instrument,
            sample="s",
        )
        sources[instrument] = (fact(row), fact(row)["source"])
    found, source = sources["orbitrap"]
    assert found["c13_slot"] == {"slot": 0.0} and "c13_exempt" not in found
    assert source["c"]["verdict"] == "contradicts" and source["contradicted"]
    found, source = sources["tof"]
    assert found["c13_exempt"] == "tof" and "c13_slot" not in found
    assert source["carbon"] == {
        "count": None,
        "se": None,
        "n": 0,
        "source": "per_file",
        "why": "tof",
    }
    assert "c" not in source and source["contradicted"] is False


@pytest.mark.parametrize(
    "channel,labelled,exempt",
    [
        ("[M-H]-", False, None),
        ("[M]-.", False, "ion_only"),
        ("[M+HNO3+NO3]-", False, "ion_only"),
        ("[M+NO3]-", True, "exempt_14N"),
        ("[M+NO3]-", False, None),
        ("[M-H]-", True, None),
    ],
)
def test_c_reads_no_count_of_an_ion_only_pair_nor_a_14n_cluster_beside_its_label(
    channel, labelled, exempt
):
    # The contract reads no count of an ion-only pair, outside rule C's
    # scope, nor of the 14N nitrate cluster on a run that also clusters on
    # the labelled nitrate: its 13C slot sits by the taller 15N sibling.
    sample, row = sample_with("s", {"13C": 1.0})
    record(sample, [row], notation_by_id={"im-1": channel}, labelled=labelled)
    found, source = fact(row), fact(row)["source"]
    if exempt is None:
        assert "c13_exempt" not in found and "c13_slot" in found
        assert source["c"]["verdict"] == "agrees"
    else:
        assert found["c13_exempt"] == exempt and "c13_slot" not in found
        assert source["carbon"]["why"] == exempt and "c" not in source


#: Rule C's count off the reading's carbons, which (c) would read.
RULE_C_OFF = {"verdict": "contradict", "c_area": 4.0, "se_area": 0.2, "n_used": 9}


@pytest.mark.parametrize("run", [{"instrument_type": "tof"}, None])
def test_c_reads_no_count_of_a_tof_batch_peak_not_rule_cs_either(run):
    # A TOF batch peak reads no count, rule C's included. A mode reads a TOF
    # where a member's file is one, also where its record predates the
    # exemption.
    members = members_of([1.0] * 3, run=run)
    if run is None:
        members = [
            Member(
                m.sample,
                m.intensity,
                {**m.fact, "file": {**m.fact["file"], "tof": True}},
            )
            for m in members
        ]
    found = anchor(provenance=checks_record(RULE_C_OFF))
    peak = batch_line_tests([found], {"bp": members})[0]["bp"]
    assert peak["carbon"]["why"] == "tof" and "c" not in peak


def test_c_reads_no_count_of_an_ion_only_batch_peak_not_rule_cs_either():
    # Its members' runs say the pair is ion-only; rule C's count, which the
    # contract's rule C would not read, is not read either.
    run = {"notation_by_id": {"im-1": "[M]-."}}
    found = anchor(provenance=checks_record(RULE_C_OFF))
    peak = batch_line_tests([found], {"bp": members_of([1.0] * 3, run=run)})[0]["bp"]
    assert peak["carbon"]["why"] == "ion_only" and "c" not in peak
    plain = batch_line_tests([found], {"bp": members_of([1.0] * 3)})[0]["bp"]
    assert plain["c"]["verdict"] == "contradicts"


def test_c_reads_rule_cs_count_of_a_14n_cluster_but_not_its_members_lines():
    # Of a 14N nitrate cluster on a labelled run the members' own 13C slots
    # read nothing; rule C's count, where it read one, stands, as the
    # contract keeps it.
    run = {"notation_by_id": {"im-1": "[M+NO3]-"}, "labelled": True}
    members = members_of([1.0] * 3, run=run)
    peak = batch_line_tests([anchor()], {"bp": members})[0]["bp"]
    assert peak["carbon"]["why"] == "exempt_14N" and "c" not in peak
    found = anchor(provenance=checks_record(RULE_C_OFF))
    peak = batch_line_tests([found], {"bp": members})[0]["bp"]
    assert peak["c"]["source"] == "rule_c" and peak["c"]["verdict"] == "contradicts"


def window_record(competitors: list[dict]) -> dict:
    return {
        CALIBRATED_WINDOW_KEY: {
            "ion_formula": "C6H4BrO-",
            "formula": "C6H5BrO",
            "ionization_mechanism_id": "im-1",
            "competitors": {"competitors": competitors, "not_counted": []},
        }
    }


def test_b_excludes_a_batch_competitor_against_its_window_record():
    ion, neutral = "C6H4BrO-", "C6H5BrO"
    competitor = {
        "ion": "C7H7O2S-",
        "readings": [{"formula": "C7H8O2S", "mechanism": "[M-H]-"}],
    }
    members = []
    for index in range(3):
        sample, row = sample_with(f"s{index}", BROMIDE_LINES, ion=ion, formula=neutral)
        record(sample, [row])
        members.append(Member(f"s{index}", HEIGHT, fact(row)))
    found = anchor(provenance=window_record([competitor]), ion=ion, formula=neutral)
    peak, run = batch_line_tests([found], {"bp": members})
    (outcome,) = peak["bp"]["excluded"]
    assert outcome["ion"] == "C7H7O2S-" and peak["bp"]["competitors_tested"] == 1
    assert outcome["b"][0]["line"] == "81Br" and outcome["b"][0]["over"] == 3
    assert run["competitors_excluded"] == 1


def test_the_batch_efficiency_is_the_modes():
    peaks, members = [], {}
    for index, (neutral, ion) in enumerate(ACIDS[:3]):
        peaks.append(anchor(f"bp{index}", ion=ion, formula=neutral))
        members[f"bp{index}"] = members_of(
            [0.85] * 3, also={"18O": 1.0}, ion=ion, formula=neutral
        )
    found, run = batch_line_tests(peaks, members)
    assert run["modes"][0]["efficiency"]["C"]["efficiency"] == pytest.approx(
        0.85, abs=0.02
    )
    assert all(not peak["contradicted"] for peak in found.values())


# --- More of one sample ------------------------------------------------------------


def test_a_tall_neighbour_beside_an_empty_window_shadows_the_line():
    sample, row = sample_with("s", {})
    mz = envelope(ION)["13C"][0]
    # Half a width off the line, outside the match window, taller than half
    # the line's prediction.
    sample.add("s-beside", mz + 0.5 * mz / RESOLUTION, 9.0e3)
    record(sample, [row])
    assert line_of(row, "13C")["state"] == SHADOWED
    sample, row = sample_with("s", {})
    sample.add("s-beside", mz + 0.5 * mz / RESOLUTION, 1.0e3)
    record(sample, [row])
    assert line_of(row, "13C")["state"] == "absent"


def test_a_line_beside_a_far_taller_peak_is_a_shoulder():
    sample, row = sample_with("s", {"13C": 1.0})
    mz = envelope(ION)["13C"][0]
    sample.add("s-tall", mz + 1.5 * mz / RESOLUTION, 1.0e5)
    record(sample, [row])
    assert line_of(row, "13C")["shoulder"] is True


def test_the_13c_slot_records_another_readings_line_there():
    sample, row = sample_with("s", {"13C": 1.0})
    other = committed("other", "s-13C", "C9H12O4", "C9H11O4-")
    record(sample, [row, other])
    assert fact(row)["c13_slot"] == {
        "slot": pytest.approx(HEIGHT * envelope(ION)["13C"][1], rel=1e-3),
        "occupied": True,
    }


@pytest.mark.parametrize("own", [True, False])
def test_the_13c_slot_is_occupied_by_another_readings_isotope_line(own):
    sample, row = sample_with("s", {"13C": 1.0})
    child = {
        "peak_assignment_id": "child",
        "sample_peak_id": "s-13C",
        "role": "iso_child",
        "owner_peak_assignment_id": row["peak_assignment_id"] if own else "other",
        "assigned_formula": "C9H12O4",
    }
    record(sample, [row, child])
    assert fact(row)["c13_slot"].get("occupied", False) is not own


def test_a_kept_out_competitor_is_never_tested():
    sample, row = sample_with("s", {"13C": 1.0})
    row["provenance"][PEAK_FACTS][COMPETITORS] = {
        "competitors": [{"ion": "13C line of C9H11O4-", "readings": []}],
        "not_counted": [{"ion": "C9H11NO3-", "readings": []}],
        "kept_out": [{"ion": "C11H19O2-", "readings": []}],
    }
    record(sample, [row])
    assert [entry["ion"] for entry in fact(row)["competitors"]] == ["C9H11NO3-"]
    assert fact(row)["competitors"][0]["list"] == "not_counted"


#: A labelled-nitrate run's mechanisms.
NITRATES = {"im-14": "[M+NO3]-", "im-15": "[M+^NO3]-", "im-1": "[M-H]-"}


def nitrate_rows(sample: Sample) -> list[dict]:
    """Three neutrals committed on both nitrate clusters, their 15N twin at
    a fifth of the 14N one: the sample's twin ratio."""
    rows = []
    for index, neutral in enumerate(["C5H8O4", "C6H10O4", "C7H12O4"]):
        for mechanism, height in (("im-14", 1.0e5), ("im-15", 2.0e4)):
            peak = sample.add(
                f"n{index}{mechanism}", 300.0 + index + 0.1 * len(rows), height
            )
            rows.append(
                {
                    **committed(f"n{index}{mechanism}", peak, neutral, "X-"),
                    "ionization_mechanism_id": mechanism,
                    "sample_peak_intensity": height,
                    "provenance": {},
                }
            )
    return rows


def test_k_excludes_a_nitrate_cluster_whose_15n_twin_is_missing():
    sample, row = sample_with("s", {"13C": 1.0})
    row["provenance"][PEAK_FACTS][COMPETITORS] = {
        "competitors": [
            {
                "ion": "C9H11O4-",
                "readings": [{"formula": "C9H11NO", "mechanism": "[M+NO3]-"}],
            },
            {
                "ion": "C9H11O4-x",
                "readings": [
                    {"formula": "C9H11NO", "mechanism": "[M+NO3]-"},
                    {"formula": "C9H12O4", "mechanism": "[M-H]-"},
                ],
            },
        ],
        "not_counted": [],
    }
    # The second reading's ion is the first's, met as a covalent reading too.
    row["provenance"][PEAK_FACTS][COMPETITORS]["competitors"][1]["ion"] = "C9H11O4-"
    run = record(
        sample,
        [row, *nitrate_rows(sample)],
        labelled=True,
        notation_by_id=NITRATES,
    )
    assert run["twin_ratio"] == pytest.approx(0.2)
    assert fact(row)["twin"]["state"] == "absent" and fact(row)["twin_ratio"] == 0.2
    source = fact(row)["source"]
    # The ion met as a covalent reading too stands: (k) asks only a cluster.
    assert source["competitors_tested"] == 2
    (outcome,) = source["excluded"]
    assert outcome["k"] == {"bad": 1, "tested": 1}


def test_the_twin_ratio_reads_the_tallest_row_of_a_neutral_on_a_cluster():
    sample = Sample("s")
    rows = nitrate_rows(sample)
    # Fainter rows of the first neutral on the labelled cluster, before and
    # after its tallest: the ratio reads the tallest.
    faint = [
        {**rows[1], "peak_assignment_id": f"faint{i}", "sample_peak_intensity": 1.0e3}
        for i in range(2)
    ]
    rows = [faint[0], *rows, faint[1]]
    assert sample_twin_ratio(rows, NITRATES, 100.0) == pytest.approx(0.2)


def test_k_holds_where_the_twin_stands():
    sample, row = sample_with("s", {"13C": 1.0})
    sample.add("s-twin", own_mz(ION) + 0.99703, 0.25 * HEIGHT)
    row["provenance"][PEAK_FACTS][COMPETITORS] = {
        "competitors": [
            {
                "ion": "C9H11O4-",
                "readings": [{"formula": "C9H11NO", "mechanism": "[M+NO3]-"}],
            }
        ],
    }
    record(sample, [row, *nitrate_rows(sample)], labelled=True, notation_by_id=NITRATES)
    assert fact(row)["twin"]["state"] == FREE
    assert fact(row)["source"]["excluded"] == []


def test_the_twin_is_read_about_the_place_the_rows_own_peak_gives_it():
    # A peak 4 ppm past the twin's place, the side the row's own error leans
    # to, is not the twin: the twin is not moved by that error again. The
    # peak is under half the twin's height, so it shadows nothing.
    sample, row = sample_with("s", {"13C": 1.0})
    twin = own_mz(ION) + 0.99703
    sample.add("s-past", twin * (1 + 4e-6), 0.05 * HEIGHT)
    row["mz_error_ppm"] = 2.5
    record(sample, [row, *nitrate_rows(sample)], labelled=True, notation_by_id=NITRATES)
    assert fact(row)["twin"]["state"] == "absent"


# --- More of a batch ----------------------------------------------------------------


@pytest.mark.parametrize(
    "carbon,read",
    [
        ({"verdict": "contradict", "c_area": 6.0, "n_used": 8, "occupied": 0.2}, True),
        ({"verdict": "ambiguous", "c_area": 6.0, "n_used": 8}, True),
        ({"verdict": "agree", "c_area": 6.0, "n_used": 7}, False),
        ({"verdict": "agree", "c_area": 6.0, "n_used": 9, "occupied": 0.25}, False),
        ({"verdict": "agree", "c_area": None, "n_used": 9}, False),
    ],
)
def test_rule_c_is_read_where_the_contract_reads_it(carbon, read):
    observed, _bias, unreadable = rule_c_count(anchor(provenance=checks_record(carbon)))
    assert (observed is not None) is read and not unreadable


def test_rule_c_of_another_reading_is_not_read():
    record_of = checks_record({"verdict": "agree", "c_area": 10.0, "n_used": 9})
    record_of[BATCH_CHECKS_KEY]["formula"] = "C9H12O4"
    assert rule_c_count(anchor(provenance=record_of)) == (None, 0.0, False)


def test_a_batch_competitor_its_members_lines_refute_is_excluded_by_a():
    # Each member's row lists a competitor whose 81Br line its sample lacks,
    # of the reading's ten carbons, so (c) does not exclude it too.
    competitor = {
        "ion": "C10H14BrO-",
        "readings": [{"formula": "C10H15BrO", "mechanism": "[M-H]-"}],
    }
    members = []
    for index in range(3):
        sample, row = sample_with(f"s{index}", {"13C": 1.0})
        row["provenance"][PEAK_FACTS][COMPETITORS] = {"competitors": [competitor]}
        record(sample, [row])
        members.append(Member(f"s{index}", HEIGHT, fact(row)))
    window = window_record([competitor])
    window[CALIBRATED_WINDOW_KEY].update(ion_formula=ION, formula=NEUTRAL)
    peak = batch_line_tests([anchor(provenance=window)], {"bp": members})[0]["bp"]
    (outcome,) = peak["excluded"]
    assert outcome["files"] == 3
    assert any(entry["line"] == "81Br" for entry in outcome["a"])
    assert "c" not in outcome and "b" not in outcome


def test_a_batch_peaks_isotope_line_competitor_is_never_tested():
    window = window_record(
        [
            {"ion": "13C line of C9H11O4-", "readings": []},
            {"ion": "C9H11NO3-", "readings": []},
        ]
    )
    window[CALIBRATED_WINDOW_KEY].update(ion_formula=ION, formula=NEUTRAL)
    found = anchor(provenance=window)
    assert [entry["ion"] for entry in batch_competitor_ions(found)] == ["C9H11NO3-"]
    peak = batch_line_tests([found], {"bp": members_of([1.0] * 3)})[0]["bp"]
    assert peak["competitors_tested"] == 1


def test_a_window_record_of_another_reading_gives_no_competitors():
    window = window_record([{"ion": "C7H7O2S-", "readings": []}])
    assert batch_competitor_ions(anchor(provenance=window)) == []
    window[CALIBRATED_WINDOW_KEY].update(ion_formula=ION, formula=NEUTRAL)
    assert [
        entry["ion"] for entry in batch_competitor_ions(anchor(provenance=window))
    ] == ["C7H7O2S-"]


def stated_member(sample: str, state: str, height: float, snr: float) -> Member:
    """A member whose run recorded its 13C line as stated, on a TOF."""
    return Member(
        sample,
        HEIGHT,
        {
            "file": {
                "gate": 100.0,
                "height": HEIGHT,
                "snr": snr,
                "tol_mz": 0.0006,
                "tof": True,
            },
            "lines": [
                {
                    "label": "13C",
                    "elements": ["C"],
                    "ratio": 0.11,
                    "offset": 1.00336,
                    "nominal": 1,
                    "det_x": 3.0,
                    "state": state,
                    "height": height,
                    "peak_offset": 1.00336,
                }
            ],
        },
    )


def test_a_tof_batch_counts_a_faint_carbon_lines_miss():
    # Three samples in band, four where the line is missing under S/N 10: on
    # an Orbitrap the misses are untested and the line matches; a member's
    # run that recorded a TOF makes them misses.
    seen = [stated_member(f"s{i}", FREE, 1.1e4, 1000.0) for i in range(3)]
    missed = [stated_member(f"m{i}", "absent", 0.0, 50.0) for i in range(4)]
    tof = batch_line_tests([anchor()], {"bp": seen + missed})[0]["bp"]
    assert tof["matched"]["lines"] == []
    orbitrap = [
        Member(
            m.sample, m.intensity, {**m.fact, "file": {**m.fact["file"], "tof": False}}
        )
        for m in seen + missed
    ]
    peak = batch_line_tests([anchor()], {"bp": orbitrap})[0]["bp"]
    assert peak["matched"]["lines"] == ["13C"]


def test_b_a_competitors_in_band_line_contradicts_the_committed_reading():
    # A bromide competitor's 81Br line stands in band where the committed CHO
    # reading predicts next to nothing: (b) refutes the committed reading.
    bromide = envelope("C9H7BrN-")
    competitor = {
        "ion": "C9H7BrN-",
        "readings": [{"formula": "C9H8BrN", "mechanism": "[M-H]-"}],
    }

    def sample_of(with_its_13c81br: bool):
        sample, row = sample_with("s", {"13C": 1.0, "18O": 1.0})
        own = own_mz(ION)
        for label in ("81Br", "13C+81Br") if with_its_13c81br else ("81Br",):
            mz, share = bromide[label]
            sample.add(f"s-{label}", own + (mz - bromide["M0"][0]), HEIGHT * share)
        row["provenance"][PEAK_FACTS][COMPETITORS] = {"competitors": [competitor]}
        record(sample, [row])
        return fact(row)["source"]

    source = sample_of(True)
    assert source["b"][0]["line"] == "81Br" and source["b"][0]["of"] == "C9H7BrN-"
    assert source["contradicted"] is True
    # Its own lines refute the competitor where its 13C+81Br line is missing,
    # and a reading its own lines refute vouches for no line.
    source = sample_of(False)
    assert source["excluded"][0]["a"] and source["b"] == []
    assert source["contradicted"] is False


def test_b_a_committed_reading_its_own_lines_refute_excludes_nobody():
    ion = "C6H4BrO-"
    competitor = {
        "ion": "C7H7O2S-",
        "readings": [{"formula": "C7H8O2S", "mechanism": "[M-H]-"}],
    }
    sample, row = sample_with(
        "s", {"13C": 1.0, "81Br": 1.0}, ion=ion, formula="C6H5BrO"
    )
    row["provenance"][PEAK_FACTS][COMPETITORS] = {"competitors": [competitor]}
    record(sample, [row])
    source = fact(row)["source"]
    assert source["a"][0]["line"] == "13C+81Br" and source["contradicted"] is True
    assert source["competitors_tested"] == 1 and source["excluded"] == []


def test_c_excludes_a_batch_competitor_off_the_observed_count():
    carbon = {"verdict": "agree", "c_area": 10.1, "se_area": 0.2, "n_used": 9}
    provenance = checks_record(carbon)
    provenance.update(
        window_record(
            [
                {
                    "ion": "C15H7O-",
                    "readings": [{"formula": "C15H8O", "mechanism": "[M-H]-"}],
                },
                {"ion": "C11H19O2-", "readings": []},
            ]
        )
    )
    provenance[CALIBRATED_WINDOW_KEY].update(ion_formula=ION, formula=NEUTRAL)
    peak = batch_line_tests(
        [anchor(provenance=provenance)], {"bp": members_of([1.0] * 3)}
    )[0]
    outcomes = {entry["ion"]: entry for entry in peak["bp"]["excluded"]}
    assert outcomes["C15H7O-"]["c"]["verdict"] == "contradicts"
    assert set(outcomes) == {"C15H7O-"} and peak["bp"]["competitors_tested"] == 2
    assert peak["bp"]["contradicted"] is False


def test_the_members_13c_lines_are_divided_by_rule_cs_bias_by_height():
    # The members' own 13C lines are read by height, so rule C's bias by
    # height divides them, not its bias by area.
    plain = {"verdict": "untestable", "c_area": None, "n_used": 9}
    biased = {**plain, "bias_area": 0.6, "bias_height": 0.25}
    counts = []
    for carbon in (plain, biased):
        peak = batch_line_tests(
            [anchor(provenance=checks_record(carbon))], {"bp": members_of([1.0] * 3)}
        )[0]["bp"]
        counts.append(peak["carbon"]["count"])
    assert counts[1] == pytest.approx(counts[0] / 1.25, rel=1e-3)
