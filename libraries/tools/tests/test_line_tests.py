"""The isotope line model and peaky's tests a, b, c and k (``line_tests``)."""

from __future__ import annotations

import pytest

from mascope_tools.composition.batch_vetoes import R13C
from mascope_tools.composition.line_tests import (
    ABS,
    ABSENT,
    B_FACTOR,
    CARBON_PER_FILE,
    DET_X,
    DET_X_MINOR,
    FREE,
    HI,
    LO,
    NMIN_FILES,
    NMIN_ONE_FILE,
    NO_CARBON_TOF,
    OCC,
    OCCUPIED,
    OFFSCAN,
    OK,
    REAGENT_14N,
    SHADOWED,
    Candidate,
    CarbonFile,
    CarbonObserved,
    FileLines,
    Line,
    Seen,
    TwinFile,
    contradiction_a,
    contradiction_b,
    contradiction_c,
    contradiction_k,
    efficiency,
    file_entry,
    height_gate,
    judge_line,
    judge_lines,
    lines_of,
    matched,
    no_carbon,
    outcome,
    per_file_carbon,
    split_elements,
    substitutions,
    twin_ratio,
)


def line(label, ratio, offset, *, elements=None, det_x=DET_X, mode="full", fact=True):
    isotopes = {} if mode == REAGENT_14N else substitutions(label)
    if elements is None:
        elements = tuple(
            sorted(
                {"13C": "C", "81Br": "Br", "37Cl": "Cl", "18O": "O", "34S": "S"}[i]
                for i in isotopes
            )
        )
    return Line(
        label,
        isotopes,
        tuple(elements),
        ratio,
        offset,
        int(round(offset)),
        mode=mode,
        det_x=det_x,
        fact=fact,
    )


C13 = line("13C", 0.11, 1.00336)


def file(sample, seen, *, height=1e5, gate=100.0, snr=500.0, fwhm=0.003, tol=0.001):
    return FileLines(sample, height, snr, gate, fwhm, tol, seen)


def at(height, offset=1.00336, state=FREE, **kw):
    return Seen(state, height, offset, **kw)


# --- The lines ----------------------------------------------------------------------


def test_substitutions_read_mascope_labels():
    assert substitutions("13C2+81Br") == {"13C": 2, "81Br": 1}
    assert substitutions("37Cl2") == {"37Cl": 2}
    assert substitutions("M0") is None


def test_lines_of_marks_what_can_test():
    mzs = [100.0, 101.00336, 102.00671, 102.0042, 101.0063, 98.997]
    shares = [1.0, 0.11, 0.006, 0.004, 0.002, 0.02]
    labels = ["M0", "13C", "13C2", "18O", "2H", "14N"]
    found = {x.label: x for x in lines_of(mzs, shares, labels, {"C": 10, "^N": 1})}
    assert found["13C"].testable and found["13C"].det_x == DET_X
    assert found["13C2"].testable and found["13C2"].det_x == DET_X_MINOR
    assert found["18O"].det_x == DET_X_MINOR
    assert not found["2H"].testable
    assert found["14N"].mode == REAGENT_14N and not found["14N"].fact


def test_an_18o_line_of_a_halogen_ion_tests_nothing():
    found = lines_of([100.0, 102.0042], [1.0, 0.004], ["M0", "18O"], {"C": 5, "Cl": 1})
    assert not found[0].testable


def test_a_tof_tests_its_heavy_lines_only():
    mzs = [100.0, 101.00336, 101.997, 103.0]
    labels = ["M0", "13C", "37Cl", "13C+37Cl"]
    found = {
        x.label: x
        for x in lines_of(
            mzs, [1.0, 0.11, 0.32, 0.035], labels, {"C": 10, "Cl": 1}, tof=True
        )
    }
    assert not found["13C"].testable
    assert found["37Cl"].testable and found["37Cl"].fact
    assert found["13C+37Cl"].testable and not found["13C+37Cl"].fact


def test_height_gate_is_the_first_percentile():
    assert height_gate(list(range(1, 102))) == pytest.approx(2.0)
    assert height_gate([0.0, float("nan")]) is None


# --- One file -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "seen,expected",
    [
        (at(1.0e4), (OK, True)),
        (at(3.0e4), (None, False)),  # too high on a peak the run did not hang on it
        (at(3.0e4, own_line=True), (HI, False)),
        (at(4.0e3), (LO, False)),
        (Seen(ABSENT), (ABS, False)),
        (at(1.0e4, state=OCCUPIED), (OCC, False)),
        (at(3.0e4, state=OCCUPIED), (None, False)),
        (Seen(SHADOWED), (None, False)),
        (Seen(OFFSCAN), (None, False)),
    ],
)
def test_outcome_of_one_file(seen, expected):
    assert outcome(C13, seen, 1.1e4) == expected


def test_a_minor_line_tests_by_its_absence_only():
    faint = line("18O", 0.004, 2.0042, det_x=DET_X_MINOR)
    assert outcome(faint, at(100.0, 2.0042), 400.0) == (None, False)
    assert outcome(faint, Seen(ABSENT), 400.0)[0] == "abs"


def test_the_14n_line_is_matched_only_on_the_readings_own_line():
    n14 = line("14N", 0.02, -0.997, elements=("^N",), mode=REAGENT_14N, fact=False)
    assert outcome(n14, at(150.0, -0.997, own_line=True), 200.0) == (OK, True)
    assert outcome(n14, at(150.0, -0.997), 200.0) == (OCC, False)
    assert outcome(n14, at(50.0, -0.997), 200.0) == (LO, False)


# --- Test (a) -----------------------------------------------------------------------


def test_a_line_too_low_in_four_of_five_testable_samples_contradicts():
    files = [file(f"s{i}", {"13C": at(3.0e3)}) for i in range(4)]
    files.append(file("s4", {"13C": at(1.1e4)}))
    record = judge_line(C13, files, {})
    assert record.n_test == 5 and record.n_bad == 4
    found = contradiction_a([record], NMIN_FILES)
    assert found == [
        {"line": "13C", "ratio": 0.11, "what": "too low", "bad": 4, "tested": 5}
    ]


def test_a_line_too_low_in_three_of_five_holds():
    files = [file(f"s{i}", {"13C": at(3.0e3)}) for i in range(3)]
    files += [file(f"s{i}", {"13C": at(1.1e4)}) for i in (3, 4)]
    assert contradiction_a([judge_line(C13, files, {})], NMIN_FILES) == []


def test_a_needs_its_testable_files():
    files = [file(f"s{i}", {"13C": Seen(ABSENT)}) for i in range(2)]
    record = judge_line(C13, files, {})
    assert contradiction_a([record], NMIN_FILES) == []
    assert contradiction_a([record], 2)[0]["what"] == "absent"


def test_a_file_under_the_snr_cannot_contradict():
    # 13C predicted at S/N 5: testable at the gate, not for a contradiction.
    files = [file(f"s{i}", {"13C": Seen(ABSENT)}, snr=50.0) for i in range(3)]
    record = judge_line(C13, files, {})
    assert record.n_det == 0 and contradiction_a([record], NMIN_FILES) == []


# --- The scan's edge ----------------------------------------------------------------


def test_a_line_at_the_scan_edge_is_untestable_neither_absent_nor_matched():
    files = [file(f"s{i}", {"13C": Seen(OFFSCAN)}) for i in range(5)]
    record = judge_line(C13, files, {})
    assert record.n_test == 0 and record.n_test_x == 0
    assert contradiction_a([record], NMIN_FILES) == []
    assert matched([record], NMIN_FILES) == (set(), [])
    entry = file_entry(C13, files[0], Seen(OFFSCAN), {})
    assert entry["testable"] is False and entry["why"] == OFFSCAN
    assert "outcome" not in entry and entry["in_band"] is False


# --- Matched elements ---------------------------------------------------------------


def test_a_line_in_band_in_half_its_files_matches_its_element():
    files = [file(f"s{i}", {"13C": at(1.1e4)}) for i in range(2)]
    files.append(file("s2", {"13C": Seen(ABSENT)}))
    files.append(file("s3", {"13C": at(3.0e3)}))
    assert matched([judge_line(C13, files, {})], NMIN_FILES) == ({"C"}, ["13C"])


def test_a_carbon_line_under_the_snr_is_untested_not_a_miss_on_an_orbitrap():
    files = [file(f"s{i}", {"13C": at(1.1e4)}) for i in range(3)]
    files += [file(f"m{i}", {"13C": Seen(ABSENT)}, snr=50.0) for i in range(3)]
    record = judge_line(C13, files, {})
    assert (record.n_test_x, record.n_ok_x) == (3, 3)
    tof = judge_line(C13, files, {}, orbitrap=False)
    assert (tof.n_test_x, tof.n_ok_x) == (6, 3)


def test_the_81br_line_of_a_bromide_cluster_is_no_element_of_a_br_free_neutral():
    br81 = line("81Br", 0.97, 1.998)
    files = [file(f"s{i}", {"81Br": at(9.7e4, 1.998)}) for i in range(3)]
    elements, labels = matched([judge_line(br81, files, {})], NMIN_FILES)
    assert elements == {"Br"} and labels == ["81Br"]
    assert split_elements(elements, {"C": 6, "H": 6, "O": 1}) == {
        "neutral": [],
        "adduct": ["Br"],
    }
    assert split_elements(elements, {"C": 6, "H": 5, "Br": 1, "O": 1}) == {
        "neutral": ["Br"],
        "adduct": [],
    }


# --- The efficiency -----------------------------------------------------------------


def test_efficiency_is_the_median_seen_over_predicted_clipped():
    readings = []
    for share in (0.6, 0.7, 0.8):
        readings.append(([C13], [file("s", {"13C": at(share * 1.1e4)})]))
    found = efficiency(readings, NMIN_ONE_FILE)
    assert found["C"][0] == pytest.approx(0.7) and found["C"][1] == 3
    readings = [([C13], [file("s", {"13C": at(0.1 * 1.1e4)})])] * 3
    assert efficiency(readings, NMIN_ONE_FILE)["C"][0] == 0.25


def test_efficiency_needs_three_readings():
    readings = [([C13], [file("s", {"13C": at(0.7 * 1.1e4)})])] * 2
    assert efficiency(readings, NMIN_ONE_FILE) == {}


def test_the_efficiency_lowers_a_lines_prediction():
    seen = {"13C": at(0.4 * 1.1e4)}
    assert judge_line(C13, [file("s", seen)], {}).counts[LO] == 1
    assert judge_line(C13, [file("s", seen)], {"C": 0.7}).counts[OK] == 1


# --- Test (b) -----------------------------------------------------------------------


def test_b_a_competitor_predicting_under_a_quarter_of_an_in_band_line_is_excluded():
    br81 = line("81Br", 0.97, 1.998)
    files = [file(f"s{i}", {"81Br": at(9.7e4, 1.998)}) for i in range(3)]
    committed = Candidate(
        "C6H5BrO-", [br81], judge_lines([br81], files, {}), committed=True
    )
    # A Br-free competitor predicts 0.2 at the M+2 line: under a quarter.
    weak = Candidate("C7H9O2S-", [line("34S", 0.2, 1.9958)], [])
    near = Candidate("C5H4BrNO-", [line("81Br", 0.9, 1.998)], [])
    contradiction_b([committed, weak, near], {}, NMIN_FILES)
    assert [entry["line"] for entry in weak.b] == ["81Br"]
    assert weak.b[0]["of"] == "C6H5BrO-" and weak.b[0]["over"] == 3
    assert near.b == []


def test_b_on_the_committed_reading_a_line_twice_a_competitors_excludes_it():
    br81 = line("81Br", 0.97, 1.998)
    files = [file(f"s{i}", {"81Br": at(9.7e4, 1.998)}) for i in range(3)]
    competitor = Candidate("X-", [line("34S", 0.4, 1.9958)], [])
    committed = Candidate(
        "C6H5BrO-", [br81], judge_lines([br81], files, {}), committed=True
    )
    contradiction_b([committed, competitor], {}, NMIN_FILES)
    assert competitor.b and competitor.b[0]["over_committed_band"] == 3
    # The same line, vouched for by a competitor, asks B_FACTOR.
    other = Candidate("C6H5BrO-", [br81], judge_lines([br81], files, {}))
    committed = Candidate("X-", [line("34S", 0.4, 1.9958)], [], committed=True)
    contradiction_b([other, committed], {}, NMIN_FILES)
    assert committed.b == [] and 0.97 < B_FACTOR * 0.4


def test_b_a_reading_its_own_lines_refute_vouches_for_nothing():
    br81 = line("81Br", 0.97, 1.998)
    files = [file(f"s{i}", {"81Br": at(9.7e4, 1.998)}) for i in range(3)]
    refuted = Candidate("Y-", [br81], judge_lines([br81], files, {}), refuted=True)
    competitor = Candidate("X-", [], [])
    contradiction_b([refuted, competitor], {}, NMIN_FILES)
    assert competitor.b == []


def test_b_a_shoulder_says_nothing():
    br81 = line("81Br", 0.97, 1.998)
    files = [file(f"s{i}", {"81Br": at(9.7e4, 1.998, shoulder=True)}) for i in range(3)]
    k = Candidate("Y-", [br81], judge_lines([br81], files, {}), committed=True)
    j = Candidate("X-", [], [])
    contradiction_b([k, j], {}, NMIN_FILES)
    assert j.b == []


# --- Test (c) -----------------------------------------------------------------------


def test_c_holds_a_candidate_to_the_observed_count():
    observed = CarbonObserved(10.2, 0.3, 9, "rule_c")
    assert contradiction_c(observed, {"C": 10, "H": 16, "O": 3})[0] == "agrees"
    verdict, said = contradiction_c(observed, {"C": 14, "H": 20, "O": 2})
    assert verdict == "contradicts" and said["tolerance"] == 3.5
    assert contradiction_c(CarbonObserved(None, None, 0, "rule_c"), {"C": 10}) == (
        None,
        None,
    )


def test_c_skips_a_candidate_whose_plus_one_line_is_not_carbons():
    observed = CarbonObserved(2.0, None, 9, "rule_c")
    assert contradiction_c(observed, {"C": 1, "Si": 4, "O": 4, "H": 12}) == (None, None)
    assert (
        contradiction_c(observed, {"Si": 4, "O": 4, "H": 12, "Cl": 1})[0]
        == "contradicts"
    )


def test_per_file_carbon_reads_the_files_13c_lines():
    files = [
        CarbonFile(1e5, 1e5 * 10 * R13C, 400.0, 100.0),
        CarbonFile(2e5, 2e5 * 10 * R13C, 800.0, 100.0),
        CarbonFile(1.5e5, 1.5e5 * 10 * R13C, 600.0, 100.0),
    ]
    found = per_file_carbon(files, "C10H16O2-", 167.1, NMIN_FILES)
    assert found.source == CARBON_PER_FILE and found.n == 3
    assert found.count == pytest.approx(10.0 - 2 * 0.00038 / R13C, abs=0.05)
    assert per_file_carbon(files[:2], "C10H16O2-", 167.1, NMIN_FILES).why == "few_files"
    busy = [CarbonFile(f.height, f.slot, f.snr, f.gate, True) for f in files]
    assert per_file_carbon(busy, "C10H16O2-", 167.1, NMIN_FILES).why == "occupied"


# --- Test (k) -----------------------------------------------------------------------


def test_twin_ratio_needs_three_bright_pairs():
    pairs = [(1e4, 2e3), (2e4, 3e3), (5e4, 1e4)]
    assert twin_ratio(pairs, 100.0) == pytest.approx(0.16)
    assert twin_ratio(pairs[:2], 100.0) is None
    assert twin_ratio(pairs, 2000.0) is None


def test_k_a_missing_twin_in_four_of_five_files_refutes():
    twins = [TwinFile(1e5, 100.0, 0.15, Seen(ABSENT)) for _ in range(4)]
    twins.append(TwinFile(1e5, 100.0, 0.15, at(1.5e4, 0.997)))
    assert contradiction_k(twins, NMIN_FILES) == {"bad": 4, "tested": 5}
    twins[:2] = [TwinFile(1e5, 100.0, 0.15, at(1e4, 0.997, state=OCCUPIED))] * 2
    assert contradiction_k(twins, NMIN_FILES) is None


@pytest.mark.parametrize("state", [SHADOWED, OFFSCAN])
def test_k_a_shadowed_twin_or_one_off_the_scan_tests_nothing(state):
    twins = [TwinFile(1e5, 100.0, 0.15, Seen(state)) for _ in range(5)]
    assert contradiction_k(twins, NMIN_FILES) is None


# --- A record ----------------------------------------------------------------------


def test_a_kept_line_reads_back_apart_from_its_peak():
    kept = {**C13.to_json(), **at(1.1e4, 1.00341).to_json()}
    assert Line.from_json(kept) == C13
    seen = Seen.from_json(kept)
    assert seen.offset == pytest.approx(1.00341) and seen.height == pytest.approx(1.1e4)
    n14 = line("14N", 0.02, -0.997, elements=("^N",), mode=REAGENT_14N, fact=False)
    assert Line.from_json(n14.to_json()) == n14


# --- The rules one by one -----------------------------------------------------------


def test_a_line_of_three_13c_or_past_six_units_tests_nothing():
    mzs = [100.0, 103.0101, 107.99]
    labels = ["M0", "13C3", "37Cl2+81Br2"]
    found = lines_of(mzs, [1.0, 0.001, 0.05], labels, {"C": 30, "Cl": 2, "Br": 2})
    assert [x.testable for x in found] == [False, False]


def test_a_tof_tests_no_carbon_line_however_tall():
    found = lines_of(
        [100.0, 102.0067], [1.0, 0.05], ["M0", "13C2"], {"C": 40}, tof=True
    )
    assert not found[0].testable


def test_a_faint_occupant_under_the_band_tests_nothing():
    faint = line("18O", 0.004, 2.0042, det_x=DET_X_MINOR)
    assert outcome(faint, at(50.0, 2.0042, state=OCCUPIED), 400.0) == (None, False)


def test_a_line_that_may_not_be_a_fact_matches_its_label_not_its_element():
    no_fact = line("37Cl", 0.32, 1.997, fact=False)
    files = [file(f"s{i}", {"37Cl": at(3.2e4, 1.997)}) for i in range(3)]
    assert matched([judge_line(no_fact, files, {})], NMIN_FILES) == (set(), ["37Cl"])


def test_the_efficiency_reads_single_element_lines_free_in_half_their_files():
    composite = line("13C+81Br", 0.06, 3.0013, det_x=DET_X_MINOR)
    readings = [([composite], [file("s", {"13C+81Br": at(0.06 * 0.7e5, 3.0013)})])] * 3
    assert efficiency(readings, NMIN_ONE_FILE) == {}
    half = [file("a", {"13C": at(0.7 * 1.1e4)}), file("b", {"13C": Seen(ABSENT)})]
    assert efficiency([([C13], half)] * 3, NMIN_ONE_FILE)["C"][0] == pytest.approx(0.7)
    third = [*half, file("c", {"13C": Seen(ABSENT)})]
    assert efficiency([([C13], third)] * 3, NMIN_ONE_FILE) == {}


#: A 34S line, as a sulfur reading predicts it.
S34 = line("34S", 0.045, 1.9958)


def _sulfur_readings(**extra_files: Seen) -> list:
    """Three readings, each with its 34S line free at 0.6x its prediction in
    three files, and in each file ``extra_files`` names, what that holds."""
    seen = at(0.6 * 0.045e5, 1.9958)
    files = [file(f"s{i}", {"34S": seen}) for i in range(3)]
    files += [file(name, {"34S": held}) for name, held in extra_files.items()]
    return [([S34], files)] * 3


def test_the_efficiency_reads_no_file_the_line_lies_off_the_scan_of():
    assert efficiency(_sulfur_readings(), NMIN_FILES)["S"][0] == pytest.approx(0.6)
    off = {f"o{i}": Seen(OFFSCAN) for i in range(4)}
    assert efficiency(_sulfur_readings(**off), NMIN_FILES)["S"][0] == pytest.approx(0.6)
    # Nor is the line testable there for (a): it tests nothing off the scan.
    (record,) = judge_lines([S34], _sulfur_readings(**off)[0][1], {})
    assert record.n_det == 3 and record.n_test == 3


def test_the_efficiency_reads_no_file_another_reading_holds_the_line_in():
    held = {f"o{i}": at(0.2e5, 1.9958, state=OCCUPIED) for i in range(4)}
    assert efficiency(_sulfur_readings(**held), NMIN_FILES)["S"][0] == pytest.approx(
        0.6
    )


def _vouching(seen_by_file, k_line, *, nmin=NMIN_FILES, **file_kw):
    files = [
        file(f"s{i}", {k_line.label: s}, **file_kw) for i, s in enumerate(seen_by_file)
    ]
    k = Candidate("K-", [k_line], judge_lines([k_line], files, {}))
    j = Candidate("J-", [], [])
    contradiction_b([k, j], {}, nmin)
    return j.b


def test_b_a_faint_line_vouches_for_nothing():
    faint = line("13C2", 0.03, 2.0067, det_x=DET_X)
    assert _vouching([at(3.0e3, 2.0067)] * 3, faint) == []
    bright = line("13C2", 0.05, 2.0067, det_x=DET_X)
    assert _vouching([at(5.0e3, 2.0067)] * 3, bright) != []


def test_b_a_file_under_the_gate_says_nothing():
    br81 = line("81Br", 0.97, 1.998)
    # The anchor under the file's gate, the line over it: a Br2 ion's M+2.
    br2 = line("81Br", 1.95, 1.998)
    under = dict(height=100.0, gate=150.0, snr=None)
    assert _vouching([at(195.0, 1.998)] * 3, br2, **under) == []
    assert _vouching([at(195.0, 1.998)] * 3, br2, **{**under, "gate": 90.0})
    # The line under the gate, its anchor over it.
    assert (
        _vouching([at(150.0, 1.998)] * 3, br81, height=160.0, gate=155.0, snr=None)
        == []
    )
    assert _vouching([at(970.0, 1.998)] * 3, br81, height=1000.0, gate=100.0, snr=None)


def test_b_the_14n_line_says_nothing_against_a_labelled_reading():
    n14 = line("14N", 0.05, -0.997, elements=("^N",), mode=REAGENT_14N, fact=False)
    files = [file(f"s{i}", {"14N": at(5.0e3, -0.997, own_line=True)}) for i in range(3)]
    k = Candidate("K-", [n14], judge_lines([n14], files, {}))
    labelled = Candidate("J^-", [], [], labelled=True)
    plain = Candidate("J-", [], [])
    contradiction_b([k, labelled, plain], {}, NMIN_FILES)
    assert labelled.b == [] and plain.b != []


def test_b_needs_the_line_in_band_in_most_of_its_files():
    br81 = line("81Br", 0.97, 1.998)
    seen = [at(9.7e4, 1.998)] * 3 + [Seen(ABSENT)] * 2
    assert _vouching(seen, br81) == []
    assert _vouching([at(9.7e4, 1.998)] * 4 + [Seen(ABSENT)], br81) != []


def test_b_needs_the_line_over_the_prediction_in_most_files():
    k_line = line("34S", 0.2, 1.9958)
    k = lambda seen: Candidate(  # noqa: E731
        "K-",
        [k_line],
        judge_lines(
            [k_line], [file(f"s{i}", {"34S": s}) for i, s in enumerate(seen)], {}
        ),
    )
    over, under = at(3.0e4, 1.9958), at(1.5e4, 1.9958)
    for seen, excluded in (
        ([over] * 3 + [under] * 2, False),
        ([over] * 4 + [under], True),
    ):
        j = Candidate("J-", [line("34S", 0.06, 1.9958)], [])
        contradiction_b([k(seen), j], {}, NMIN_FILES)
        assert bool(j.b) is excluded


def test_per_file_carbon_keeps_a_file_that_gives_no_snr():
    # The S/N condition binds only where the file gives the line's S/N: a
    # file with none counts, one whose 13C line is predicted under S/N 10
    # does not.
    files = [CarbonFile(1e5, 1e5 * 10 * R13C, None, 100.0) for _ in range(3)]
    found = per_file_carbon(files, "C10H16O2-", 167.1, NMIN_FILES)
    assert found.n == 3 and found.why is None
    assert found.count == pytest.approx(10.0 - 2 * 0.00038 / R13C, abs=0.05)
    dim = [CarbonFile(f.height, f.slot, 5.0, f.gate) for f in files]
    assert per_file_carbon(dim, "C10H16O2-", 167.1, NMIN_FILES).why == "few_files"


def test_no_carbon_is_a_count_c_tests_nothing_against():
    observed = no_carbon(NO_CARBON_TOF)
    assert observed.to_json() == {
        "count": None,
        "se": None,
        "n": 0,
        "source": CARBON_PER_FILE,
        "why": "tof",
    }
    assert contradiction_c(observed, {"C": 2, "H": 9, "N": 4, "O": 2}) == (None, None)


def test_per_file_carbon_reads_only_files_whose_13c_line_clears_the_gate():
    files = [
        CarbonFile(1e5, 1e5 * 10 * R13C, 400.0, gate) for gate in (100.0, 100.0, 3e3)
    ]
    assert per_file_carbon(files, "C10H16O2-", 167.1, NMIN_FILES).why == "few_files"


def test_k_reads_only_files_where_the_twin_clears_the_gate():
    twins = [TwinFile(1e4, 1e3, 0.15, Seen(ABSENT)) for _ in range(5)]
    assert contradiction_k(twins, NMIN_FILES) is None
