"""The series line test and the 13C gate (``series_lines``).

The cases and their numbers follow the reference's own tests of the series
line test (peaky ``v0.11.0b1``, ``tests/test_levels_m10_series.py``) and of
the 13C gate (``tests/test_levels_c13_fact.py``), where they read the same
rule.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from mascope_tools.composition.line_tests import (
    ABSENT,
    FREE,
    MATCH_FRAC,
    OCCUPIED,
    OFFSCAN,
    REAGENT_14N,
    SHADOWED,
    FileLines,
    Line,
    Seen,
    substitutions,
)
from mascope_tools.composition.series_lines import (
    BAND_K,
    BAND_MIN_N,
    BAND_MIN_RSD,
    BINS,
    C13_OPEN,
    GATE_FIXED,
    GATE_OWN,
    MAD_SIGMA,
    SNR,
    SOURCE_BIN,
    SOURCE_FIXED,
    SOURCE_LABEL,
    WHY_FEW_FILES,
    WHY_NO_FILE_AT_SNR,
    WHY_NO_LINE,
    WHY_UNTESTABLE,
    Bands,
    SeriesPool,
    band_of,
    c13_gate,
    calibrate,
    carbon_range,
    gate_band,
    in_scope,
    judge,
    judging_band,
    line_entry,
    range_text,
    read_series,
    resolved,
    series_matched,
    snr_bin,
)


D13 = 1.003355
ELEMENT = {"13C": "C", "34S": "S", "81Br": "Br", "18O": "O", "15N": "N"}


def line(label="13C", ratio=0.11, offset=D13, *, mode="full", testable=True):
    isotopes = {} if mode == REAGENT_14N else substitutions(label)
    elements = tuple(sorted({ELEMENT[i] for i in isotopes})) or ("^N",)
    return Line(
        label,
        isotopes,
        elements,
        ratio,
        offset,
        int(round(offset)),
        mode=mode,
        testable=testable,
    )


C13 = line()


def free(height):
    return Seen(FREE, height)


def bands(entries):
    """Bands from (label, bin or 'all') -> (lo ratio, hi ratio, points)."""
    out = Bands()
    for (label, where), (lo, hi, n) in entries.items():
        band = band_of([math.log(lo), math.log(hi)])
        band = type(band)(math.log(lo), math.log(hi), n, band.median, band.rsd)
        if where == "all":
            out.by_label[label] = band
        else:
            out.by_bin[(label, where)] = band
    return out


def own(value, *where, label="13C"):
    """A band at the robust sd's floor about ``value``, for each place."""
    out = Bands()
    band = band_of([math.log(value)] * 20)
    for at in where:
        if at == "all":
            out.by_label[label] = band
        else:
            out.by_bin[(label, at)] = band
    return out


# --- The pool ----------------------------------------------------------------------------


def test_the_pool_is_the_13c_clamp_gate():
    assert SNR == 10.0
    assert BINS == (10.0, 15.0, 30.0, math.inf)


def test_only_files_at_predicted_s_n_10_are_pooled():
    # s1: the line's S/N 0.11 x 200 = 22, in band (0.92); s2, s3: 0.11 x 50 =
    # 5.5, the line lost.
    files = [
        (1e5, 200.0, free(0.92 * 0.11e5)),
        (2.5e4, 50.0, Seen(ABSENT)),
        (2.5e4, 50.0, Seen(ABSENT)),
    ]
    r = read_series(C13, files)
    assert (r.testable, r.pooled, r.tested, r.found) == (True, 1, 1, 1)
    assert r.r == pytest.approx(0.92)
    assert r.s_max == pytest.approx(22.0)
    # Pooling the sub-threshold files would read the line low.
    assert 0.92 * 0.11e5 / ((1e5 + 2 * 2.5e4) * 0.11) < 0.65
    # Every file under the threshold: untestable, never pooled.
    r = read_series(C13, files[1:])
    assert (r.testable, r.pooled, r.why) == (False, 0, WHY_NO_FILE_AT_SNR)


def test_the_predicted_s_n_is_the_parents_times_the_lines_share():
    # 95 x 0.11 = 10.45 is pooled, 90 x 0.11 = 9.9 is not; 80 x 0.125 = 10.0
    # exactly is.
    assert read_series(C13, [(1e5, 95.0, free(1e4))]).testable
    assert not read_series(C13, [(1e5, 90.0, free(1e4))]).testable
    r = read_series(line(ratio=0.125), [(1e5, 80.0, free(0.125e5))])
    assert r.testable and r.pooled == 1 and r.r == pytest.approx(1.0)


def test_a_file_without_its_parents_s_n_is_not_pooled():
    assert read_series(C13, [(1e5, None, free(1e4))]).pooled == 0
    assert read_series(C13, [(0.0, 400.0, free(1e4))]).pooled == 0


def test_one_pooled_file_is_enough():
    r = read_series(C13, [(1e5, 200.0, free(0.92 * 0.11e5))])
    ok, what, judging = judge(r, C13, own(0.92, "all"), {})
    assert ok and what == "in_band" and judging.source == SOURCE_LABEL


def test_an_absent_line_reads_zero_the_others_are_untestable():
    r = read_series(C13, [(1e5, 200.0, Seen(ABSENT))])
    assert r.testable and r.r == 0.0 and r.found == 0
    for state in (SHADOWED, OFFSCAN, OCCUPIED):
        r = read_series(C13, [(1e5, 200.0, Seen(state, 1e4))])
        assert (r.testable, r.pooled, r.why) == (False, 1, WHY_UNTESTABLE)
    # A pooled file whose line was not read tests nothing.
    assert read_series(C13, [(1e5, 200.0, None)]).why == WHY_UNTESTABLE


def test_r_pools_the_heights_over_the_parents_of_the_testable_files():
    files = [
        (1e5, 400.0, free(0.8 * 0.11e5)),
        (2e5, 400.0, Seen(ABSENT)),
        (3e5, 400.0, Seen(OCCUPIED, 1e9)),
    ]
    r = read_series(C13, files)
    assert (r.pooled, r.tested, r.found) == (3, 2, 1)
    assert r.r == pytest.approx(0.8 * 0.11e5 / (3e5 * 0.11))


def test_the_highest_predicted_s_n_of_the_testable_files_is_the_bin():
    files = [
        (1e5, 120.0, free(0.8 * 0.11e5)),
        (1e5, 400.0, free(0.8 * 0.11e5)),
        (1e5, 900.0, Seen(OCCUPIED, 1e4)),
    ]
    r = read_series(C13, files)
    assert r.s_max == pytest.approx(44.0) and r.tested == 2


def test_r_main_reads_the_lines_main_member():
    r = read_series(C13, [(1e5, 400.0, free(0.05e5))], ratio_main=0.055)
    assert r.r == pytest.approx(0.05 / 0.11) and r.r_main == pytest.approx(0.05 / 0.055)
    ok, _what, _j = judge(r, C13, bands({("13C", 2): (0.85, 1.0, 30)}), {})
    assert ok
    # Without a main member the reading is the line's.
    assert read_series(C13, [(1e5, 400.0, free(0.05e5))]).r_main == pytest.approx(
        0.05 / 0.11
    )


def test_the_pool_adds_up_as_the_files_come():
    pool = SeriesPool(C13)
    pool.add(1e5, 200.0, free(0.9 * 0.11e5))
    pool.add(1e5, 50.0, free(1.0))
    pool.add(1e5, 300.0, free(1.0 * 0.11e5))
    r = pool.reading()
    assert (r.pooled, r.tested) == (2, 2)
    assert r.r == pytest.approx(0.95) and r.s_max == pytest.approx(33.0)


def test_only_a_testable_natural_line_is_in_scope():
    assert in_scope(C13)
    assert not in_scope(line("14N", 0.02, -0.997, mode=REAGENT_14N))
    assert not in_scope(line("13C3", 0.0002, 3.01, testable=False))


# --- The bands -------------------------------------------------------------------------


def test_the_bins():
    assert [snr_bin(x) for x in (9.9, 10.0, 14.9, 15.0, 29.9, 30.0, 1e4)] == [
        None,
        0,
        0,
        1,
        1,
        2,
        2,
    ]
    assert snr_bin(None) is None and snr_bin(math.nan) is None


def test_the_band_is_median_plus_minus_four_robust_sd_floored():
    assert (BAND_K, MAD_SIGMA, BAND_MIN_RSD, BAND_MIN_N) == (4.0, 1.4826, 0.02, 15)
    points = np.log([0.80, 0.85, 0.90, 0.95, 1.00] * 4)
    median = float(np.median(points))
    rsd = 1.4826 * float(np.median(np.abs(points - median)))
    assert rsd > BAND_MIN_RSD
    band = band_of(points)
    assert band.n == 20
    assert band.lo == pytest.approx(median - 4 * rsd)
    assert band.hi == pytest.approx(median + 4 * rsd)
    # No spread: the robust sd's floor.
    flat = band_of(np.log([0.9] * 20))
    assert flat.hi - flat.lo == pytest.approx(2 * BAND_K * BAND_MIN_RSD)


def points_at(label, s_max, ratios):
    return [(label, s_max, r) for r in ratios]


def test_a_bin_takes_its_own_band_from_15_points():
    found = calibrate(
        points_at("13C", 40.0, [0.90 + 0.002 * (i % 5) for i in range(20)])
        + points_at("13C", 12.0, [0.9] * 14)
    )
    assert set(found.by_bin) == {("13C", 2)}
    assert found.by_bin[("13C", 2)].n == 20
    assert math.exp(found.by_bin[("13C", 2)].lo) < 0.90
    assert math.exp(found.by_bin[("13C", 2)].hi) > 0.908
    # The label's band reads every bin's points.
    assert found.by_label["13C"].n == 34
    assert found.points["13C"] == [14, 0, 20]


def test_a_bin_under_15_points_falls_back_to_its_labels_band():
    found = calibrate(
        points_at("13C", 12.0, [0.80] * 10) + points_at("13C", 40.0, [0.95] * 10)
    )
    assert not found.by_bin and found.by_label["13C"].n == 20
    judging = judging_band(found, C13, 12.0, {})
    assert judging.source == SOURCE_LABEL and judging.band is found.by_label["13C"]
    # Under 15 points over every bin: the fixed band.
    found = calibrate(points_at("13C", 12.0, [0.80] * 14))
    assert judging_band(found, C13, 12.0, {}).source == SOURCE_FIXED
    record = found.to_json()["13C"]
    assert record["fallback"] == SOURCE_FIXED and record["all"] is None
    assert record["bins"]["10-15"] == {"points": 14}


def test_an_absent_or_unbinned_point_never_calibrates():
    found = calibrate(
        points_at("13C", 40.0, [0.92] * 16 + [0.0] * 6) + [("13C", 9.0, 1.0)]
    )
    assert found.by_bin[("13C", 2)].n == 16 and found.by_label["13C"].n == 16


def test_the_band_is_the_lines_own_bin():
    table = bands(
        {
            ("13C", 0): (0.70, 1.10, 30),
            ("13C", 2): (0.90, 0.98, 40),
            ("13C", "all"): (0.60, 1.20, 90),
        }
    )
    dim = read_series(C13, [(1e5, 120.0, free(0.80 * 0.11e5))])  # s_max 13.2
    ok, _what, judging = judge(dim, C13, table, {})
    assert ok and judging.source == SOURCE_BIN and judging.bin == 0
    bright = read_series(C13, [(1e5, 400.0, free(0.80 * 0.11e5))])  # s_max 44
    ok, what, judging = judge(bright, C13, table, {})
    assert not ok and what == "below_band" and judging.bin == 2
    # One band for every bin would have passed the bright, low line.
    whole = Bands(by_label=dict(table.by_label))
    assert judge(bright, C13, whole, {})[0]


def test_without_an_own_band_the_fixed_band_of_the_corrected_prediction():
    r = read_series(C13, [(1e5, 400.0, free(0.40 * 0.11e5))])  # 0.40; eff 0.7: 0.35-1.4
    ok, _what, judging = judge(r, C13, Bands(), {"C": 0.7})
    assert ok and judging.source == SOURCE_FIXED
    assert judging.to_json() == {"source": SOURCE_FIXED, "lo": 0.35, "hi": 1.4}
    assert not judge(r, C13, Bands(), {})[0]


def test_what_a_judged_line_came_to():
    table = own(0.92, "all")
    assert judge(read_series(C13, [(1e5, 400.0, Seen(ABSENT))]), C13, table, {})[1] == (
        "absent"
    )
    assert judge(read_series(C13, [(1e5, 400.0, free(2e4))]), C13, table, {})[1] == (
        "above_band"
    )
    untestable = read_series(C13, [(1e5, 50.0, free(1.0))])
    assert judge(untestable, C13, table, {}) == (False, None, None)


# --- The carbon range -----------------------------------------------------------------


def test_a_13c_line_from_s_n_10_admits_the_right_count_and_two_off():
    # The run's 13C band at S/N 10 to 15 is wide, as the line reads low and
    # scattered there; from S/N 30 it is narrow. A count two off reads the
    # same line 10/12 or 10/8 times: inside the wide band, outside the narrow.
    def spread(centre, mad):
        # 20 points whose median absolute deviation is ``mad`` in log R.
        steps = (-2 * mad, -mad, 0.0, mad, 2 * mad)
        return [math.exp(math.log(centre) + step) for step in steps * 4]

    table = calibrate(
        points_at("13C", 12.0, spread(0.90, 0.07 / MAD_SIGMA))
        + points_at("13C", 45.0, spread(0.94, 0.005))
    )
    assert table.by_bin[("13C", 0)].rsd == pytest.approx(0.07)
    assert table.by_bin[("13C", 2)].rsd == BAND_MIN_RSD

    low = read_series(C13, [(1e5, 110.0, free(0.90 * 0.11e5))])  # s_max 12.1
    ok, _what, judging = judge(low, C13, table, {})
    assert ok and judging.bin == 0
    counts = carbon_range(low, C13, table, {}, 10)
    assert {8, 10, 12} <= set(counts)
    assert not resolved(counts, 10)

    high = read_series(C13, [(1e5, 410.0, free(0.94 * 0.11e5))])  # s_max 45.1
    ok, _what, judging = judge(high, C13, table, {})
    assert ok and judging.bin == 2
    counts = carbon_range(high, C13, table, {}, 10)
    assert 10 in counts and 8 not in counts and 12 not in counts
    assert counts == [10] and resolved(counts, 10)


def test_a_13c_fact_from_the_fixed_band_does_not_resolve_the_count():
    r = read_series(C13, [(1e5, 400.0, free(0.90 * 0.11e5))])
    counts = carbon_range(r, C13, Bands(), {}, 10)
    # 0.9 read as nC' carbons: 0.9 x 10 / nC' inside 0.5-2x for nC' = 5 to 18.
    assert range_text(counts) == "5-18" and not resolved(counts, 10)
    assert C13_OPEN == "13C line in band (count not resolved)"


def test_a_narrow_own_band_resolves_the_count():
    r = read_series(C13, [(1e5, 400.0, free(0.92 * 0.11e5))])
    table = own(0.92, 0, 1, 2)
    # +-0.08 in log R at 10 C: 9 C reads log(10/9) = 0.105 off, 11 C 0.095.
    counts = carbon_range(r, C13, table, {}, 10)
    assert range_text(counts) == "10" and resolved(counts, 10)
    # At 30 C, 28 to 32 lie inside +-0.08.
    counts = carbon_range(r, C13, table, {}, 30)
    assert range_text(counts) == "28-32" and not resolved(counts, 30)


def test_a_count_is_also_judged_by_the_band_its_own_line_would_be():
    # 5 and 6 C predict S/N 22 and 26.4, the [15, 30) bin, which has no band
    # of its own here: the fixed one judges them, and admits them.
    r = read_series(C13, [(1e5, 400.0, free(0.92 * 0.11e5))])
    counts = carbon_range(r, C13, own(0.92, 2), {}, 10)
    assert range_text(counts) == "5-6,10"
    # A count whose own line falls under S/N 10 is read against the judging
    # band alone.
    assert 1 not in counts


def test_a_count_whose_own_line_falls_under_s_n_10_has_the_judging_band_alone():
    # Read at S/N 12 against its bin's narrow band, no band for its label:
    # 8 carbons would predict S/N 9.6, under every band, so only the judging
    # band reads it, and 1.15 lies outside it; 13 to 18 predict S/N 15.6 to
    # 21.6, which the fixed band judges, and admits.
    r = read_series(C13, [(1e5, 12.0 / 0.11, free(0.92 * 0.11e5))])
    assert r.s_max == pytest.approx(12.0)
    counts = carbon_range(r, C13, own(0.92, 0), {}, 10)
    assert range_text(counts) == "10,13-18"


def test_r_main_admits_a_count_too():
    r = read_series(C13, [(1e5, 400.0, free(0.05e5))], ratio_main=0.055)
    table = bands({("13C", 2): (0.85, 1.0, 30)})
    assert 10 in carbon_range(r, C13, table, {}, 10)


def test_no_range_without_a_count_or_a_reading():
    r = read_series(C13, [(1e5, 400.0, free(0.92 * 0.11e5))])
    assert carbon_range(r, C13, Bands(), {}, None) == []
    assert carbon_range(r, C13, Bands(), {}, 0) == []
    absent = read_series(C13, [(1e5, 400.0, Seen(ABSENT))])
    assert carbon_range(absent, C13, Bands(), {}, 10) == []
    assert carbon_range(read_series(C13, []), C13, Bands(), {}, 10) == []
    assert range_text([]) == "" and not resolved([], 10) and not resolved([10], None)


def test_the_range_is_tried_to_four_times_the_count_and_ten():
    r = read_series(C13, [(1e5, 400.0, free(0.05 * 0.11e5))])
    wide = bands({("13C", "all"): (1e-3, 1e3, 30)})
    assert carbon_range(r, C13, wide, {}, 10) == list(range(1, 51))
    assert carbon_range(r, C13, wide, {}, 10, n_max=12) == list(range(1, 13))


# --- The facts -------------------------------------------------------------------------


def test_c_comes_only_from_the_13c_line():
    two = line("13C2", 0.006, 2 * D13)
    s34 = line("34S", 0.045, 1.9958)
    both = line("13C+34S", 0.005, D13 + 1.9958)
    # 13C2 and 13C+34S pass, 13C does not: neither gives C, the composite its S.
    elements, labels = series_matched(
        [(C13, False), (two, True), (s34, True), (both, True)]
    )
    assert elements == {"S"} and labels == ["34S", "13C+34S"]
    elements, labels = series_matched(
        [(C13, True), (two, True), (s34, True), (both, True)]
    )
    assert elements == {"C", "S"} and labels == ["13C", "13C2", "34S", "13C+34S"]
    assert series_matched([(C13, False)]) == (set(), [])


def test_a_line_entry_keeps_what_the_record_names():
    r = read_series(C13, [(1e5, 400.0, free(0.92 * 0.11e5))], ratio_main=0.1)
    ok, what, judging = judge(r, C13, own(0.92, 2), {})
    entry = line_entry(C13, r, ok, what, judging, 0.1)
    assert entry["label"] == "13C" and entry["ratio_main"] == 0.1
    assert (entry["pooled"], entry["tested"], entry["found"]) == (1, 1, 1)
    assert entry["r"] == pytest.approx(0.92) and entry["s_max"] == 44.0
    assert entry["in_band"] is True and entry["outcome"] == "in_band"
    assert entry["band"]["source"] == SOURCE_BIN and entry["band"]["bin"] == "30+"
    assert entry["band"]["points"] == 20
    untestable = read_series(C13, [(1e5, 50.0, free(1.0))])
    entry = line_entry(C13, untestable, False, None, None, 0.11)
    assert entry == {
        "label": "13C",
        "ratio": 0.11,
        "pooled": 0,
        "why": WHY_NO_FILE_AT_SNR,
        "in_band": False,
    }


# --- The 13C gate ----------------------------------------------------------------------


def test_the_gate_band_is_the_runs_own_from_15_points():
    band = gate_band([math.log(0.92) + d for d in np.linspace(-0.05, 0.05, 40)])
    assert band.calibrated and band.n == 40
    assert math.exp(band.lo) < 0.92 < math.exp(band.hi)
    # 15 to 99 points: median +- 5 robust sd.
    assert band.hi - band.median == pytest.approx(5 * band.rsd)
    assert not gate_band([0.0] * 14).calibrated
    assert gate_band([0.0] * 14).to_json() == {"points": 14, "calibrated": False}
    # From 100: the 0.5 to 99.5 % joined with median +- 4 robust sd, the
    # wider: one wild reading widens the top.
    rng = np.random.default_rng(1)
    points = list(rng.normal(-0.08, 0.03, 300)) + [0.6]
    big = gate_band(points)
    assert big.hi >= big.median + 4 * big.rsd and big.lo <= big.median - 4 * big.rsd
    assert big.hi == pytest.approx(
        max(float(np.quantile(points, 0.995)), big.median + 4 * big.rsd)
    )
    assert big.lo == pytest.approx(
        min(float(np.quantile(points, 0.005)), big.median - 4 * big.rsd)
    )


def gate_file(sample, height_13c, *, snr=1000.0, height=1e5, state=FREE):
    seen = {"13C": Seen(state, height_13c)}
    return FileLines(sample, height, snr, 10.0, 0.003, 0.001, seen)


def gate_reading(height_13c, *, snr=1000.0, state=FREE):
    return ([C13], [gate_file("s", height_13c, snr=snr, state=state)])


def test_13c_in_the_runs_band_at_s_n_10_is_a_fact():
    readings = [gate_reading(0.92 * 0.11e5 * (1 + 0.001 * i)) for i in range(20)]
    band, verdicts = c13_gate(readings, {}, 1)
    assert band.calibrated and band.n == 20
    assert all(v["fact"] and v["source"] == GATE_OWN for v in verdicts)
    assert verdicts[0] == {"fact": True, "source": GATE_OWN, "tested": 1, "in_band": 1}
    # Inside 0.5-2x, far below the run's band: no fact.
    _band, verdicts = c13_gate([*readings, gate_reading(0.70 * 0.11e5)], {}, 1)
    assert verdicts[-1]["fact"] is False and verdicts[-1]["in_band"] == 0


def test_under_s_n_10_the_13c_line_is_not_tested():
    # 0.11 x 80 = 8.8: under the S/N a test asks, whatever the band.
    _band, [verdict] = c13_gate([gate_reading(0.92 * 0.11e5, snr=80.0)], {}, 1)
    assert verdict == {
        "fact": False,
        "why": WHY_FEW_FILES,
        "source": GATE_FIXED,
        "tested": 0,
        "in_band": 0,
    }


def test_a_run_short_of_points_judges_against_the_fixed_band():
    band, verdicts = c13_gate([gate_reading(0.6 * 0.11e5)] * 3, {}, 1)
    assert not band.calibrated and band.n == 3
    assert all(v["fact"] and v["source"] == GATE_FIXED for v in verdicts)
    _band, [verdict] = c13_gate([gate_reading(0.4 * 0.11e5)], {}, 1)
    assert verdict["fact"] is False and verdict["source"] == GATE_FIXED
    # The fixed band reads the prediction corrected by the run's efficiency.
    _band, [verdict] = c13_gate([gate_reading(0.4 * 0.11e5)], {"C": 0.7}, 1)
    assert verdict["fact"] is True


def test_the_own_band_reads_the_raw_ratio_the_efficiency_undone():
    readings = [gate_reading(0.92 * 0.11e5) for _ in range(20)]
    band, verdicts = c13_gate(readings, {"C": 0.5}, 1)
    # The points are read with no efficiency, the gate with it undone.
    assert math.exp(band.median) == pytest.approx(0.92)
    assert all(v["fact"] for v in verdicts)


def test_an_absent_line_counts_against_an_occupied_one_is_untested():
    readings = [gate_reading(0.92 * 0.11e5) for _ in range(20)]
    band, verdicts = c13_gate(
        [*readings, gate_reading(0.0, state=ABSENT), gate_reading(1e4, state=OCCUPIED)],
        {},
        1,
    )
    # An absent line is no point of the band.
    assert band.n == 20
    assert verdicts[-2] == {
        "fact": False,
        "source": GATE_OWN,
        "tested": 1,
        "in_band": 0,
    }
    assert verdicts[-1]["tested"] == 0 and verdicts[-1]["why"] == WHY_FEW_FILES


def test_a_point_needs_its_line_there_in_half_its_tested_files():
    there = [gate_file(f"s{i}", 0.92 * 0.11e5) for i in range(2)]
    absent = [gate_file(f"t{i}", 0.0, state=ABSENT) for i in range(3)]
    # Twenty readings there in two of four files: each a point.
    band, _ = c13_gate([([C13], there + absent[:2])] * 20, {}, 3)
    assert band.n == 20 and math.exp(band.median) == pytest.approx(0.92)
    # There in two of five: none is.
    band, _ = c13_gate([([C13], there + absent)] * 20, {}, 3)
    assert band.n == 0
    # Tested in two files, under ``nmin``: none is.
    band, _ = c13_gate([([C13], there)] * 20, {}, 3)
    assert band.n == 0


def test_a_fact_needs_half_its_tested_files_in_band():
    assert MATCH_FRAC == 0.5
    files = [gate_file(f"s{i}", 0.92 * 0.11e5) for i in range(2)] + [
        gate_file(f"t{i}", 0.0, state=ABSENT) for i in range(2)
    ]
    _band, [verdict] = c13_gate([([C13], files)], {}, 3)
    assert verdict["fact"] is True and (verdict["tested"], verdict["in_band"]) == (4, 2)
    _band, [verdict] = c13_gate([([C13], files[1:])], {}, 3)
    assert verdict["fact"] is False
    _band, [verdict] = c13_gate([([C13], files[:2])], {}, 3)
    assert verdict["why"] == WHY_FEW_FILES


def test_a_reading_with_no_13c_line_has_no_gate():
    s34 = line("34S", 0.045, 1.9958)
    _band, [verdict] = c13_gate([([s34], [gate_file("s", 1e4)])], {}, 1)
    assert verdict == {"fact": False, "why": WHY_NO_LINE}
