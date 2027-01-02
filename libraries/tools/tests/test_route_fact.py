"""The route fact: two routes co-varying above the run's own bar (MAS-1704)."""

import json
import math

import numpy as np
import pytest

from mascope_tools.composition.route_fact import (
    DEPROTONATION,
    EXCLUDED_FORMATE_ALIAS,
    EXCLUDED_LABELLED,
    EXCLUDED_NOT_ORBITRAP,
    EXCLUDED_POSITIVE_TOF,
    EXCLUDED_SHARED_ION,
    EXCLUDED_TWIN,
    EXCLUDED_UNCALIBRATED_CLUSTER,
    NEIGHBOUR_DELTAS,
    REASON_ABSENT,
    REASON_FEW_SPECTRA,
    REASON_FLAT,
    REASON_LABELLED_PROFILE,
    REASON_NO_BAR,
    REASON_NO_CHO_NEUTRALS,
    REASON_NO_POLARITY,
    REASON_NO_ROUTE_CLUSTER,
    REASON_POSITIVE_TOF,
    REASON_UNCALIBRATED_CLUSTER,
    ROUTE_FACT_GRID,
    ROUTE_FACT_MIN_SPECTRA,
    Reading,
    calibrate,
    common_trend_residuals,
    counts_of,
    elements_of,
    polarity_of,
    read_partition,
    route_class,
    route_r,
    shifted,
)


NITRATE = "[M+NO3]-"
NEG_PAIR = tuple(sorted((DEPROTONATION, NITRATE)))
SPECTRA = [f"s{i:02d}" for i in range(30)]

#: CHO neutrals far enough apart that no one is another's formula neighbour.
CHO = ["C5H8O4", "C7H10O5", "C9H14O6", "C11H16O7", "C13H20O8", "C15H22O9"]
#: Unrelated traces the common trend is read over beside the routes.
FILLER = [f"C{n}H{2 * n}O2" for n in range(20, 30)]


def _trend(rng):
    return np.cumsum(rng.normal(0, 0.4, len(SPECTRA)))


def _trace(trend, signal, noise_sd, rng):
    return {
        s: math.exp(5 + t + x + rng.normal(0, noise_sd))
        for s, t, x in zip(SPECTRA, trend, signal)
    }


def _run(own_neutrals, *, extra=None, seed=7, noise_sd=0.25, neighbours=True):
    """Traces of a negative run: each of ``own_neutrals`` on [M-H]- and its
    nitrate cluster, following one abundance of its own; for each, its +CH2
    neighbour's cluster following another; filler on the base route; and
    every trace following the run's common trend."""
    rng = np.random.default_rng(seed)
    trend = _trend(rng)
    traces = {}
    for formula in own_neutrals:
        signal = rng.normal(0, 1, len(SPECTRA))
        traces[(formula, DEPROTONATION)] = _trace(trend, signal, noise_sd, rng)
        traces[(formula, NITRATE)] = _trace(trend, signal, noise_sd, rng)
        if neighbours:
            neighbour = _text(shifted(counts_of(formula), NEIGHBOUR_DELTAS["+CH2"]))
            traces[(neighbour, NITRATE)] = _trace(
                trend, rng.normal(0, 1, len(SPECTRA)), noise_sd, rng
            )
    for formula in FILLER:
        traces[(formula, "[M+CO3]-")] = _trace(
            trend, rng.normal(0, 1, len(SPECTRA)), noise_sd, rng
        )
    for key, signal in (extra or {}).items():
        traces[key] = _trace(trend, signal, noise_sd, rng)
    return traces


def _text(counts):
    return "".join(
        f"{s}{counts[s] if counts[s] != 1 else ''}"
        for s in sorted(counts, key=lambda s: (s != "C", s != "H", s))
    )


def _readings(traces):
    return [
        Reading(f"{n}|{a}", n, a, ion_formula=f"ion:{n}{a}") for n, a in sorted(traces)
    ]


# --- formulas and classes ---------------------------------------------------------


def test_counts_and_shift():
    assert counts_of("C5H8O4") == {"C": 5, "H": 8, "O": 4}
    assert counts_of("") is None
    assert shifted({"C": 1, "H": 2}, {"C": -1, "H": -2}) is None
    assert shifted({"C": 2, "H": 4, "O": 1}, {"O": -2}) is None


def test_route_classes_and_polarity():
    assert route_class("[M]-.") is None
    assert route_class("[M+NO3]-") == route_class("[M+^NO3]-")
    assert route_class("[M+X]-") == "[M+X]-"
    assert polarity_of("[M]+.") == "+"
    assert polarity_of("[M-H]-") == "-"
    assert polarity_of("M") is None


# --- the common trend and the route r -----------------------------------------------


def test_residuals_remove_each_spectrum_median_log_height():
    residuals = common_trend_residuals(
        {"a": {"s1": math.e, "s2": 1.0}, "b": {"s1": 1.0}, "c": {"s1": math.e**2}}
    )
    # s1: logs 1, 0, 2 -> median 1; s2: only a -> its own log.
    assert residuals["a"] == {"s1": 0.0, "s2": 0.0}
    assert residuals["b"] == {"s1": -1.0}
    assert residuals["c"] == {"s1": 1.0}


def test_residuals_remove_the_median_not_the_mean():
    # Logs 0, 0, 3: the median is 0, the mean 1.
    residuals = common_trend_residuals(
        {"a": {"s1": 1.0}, "b": {"s1": 1.0}, "c": {"s1": math.e**3}}
    )
    assert residuals["a"] == {"s1": 0.0}
    assert residuals["b"] == {"s1": 0.0}
    assert residuals["c"] == {"s1": pytest.approx(3.0)}


def test_residuals_skip_gaps():
    residuals = common_trend_residuals({"a": {"s1": 0.0, "s2": None, "s3": 2.0}})
    assert residuals == {"a": {"s3": 0.0}}


def test_route_r_reads_over_shared_spectra_only():
    a = {s: float(i) for i, s in enumerate(SPECTRA)}
    b = {s: 2.0 * i for i, s in enumerate(SPECTRA[:ROUTE_FACT_MIN_SPECTRA])}
    one = route_r({"a": a, "b": b}, "a", "b")
    assert one.r == pytest.approx(1.0)
    assert one.n_spectra == ROUTE_FACT_MIN_SPECTRA
    assert one.reason is None


def test_route_r_untestable():
    a = {s: float(i) for i, s in enumerate(SPECTRA)}
    few = {s: 1.0 + i for i, s in enumerate(SPECTRA[: ROUTE_FACT_MIN_SPECTRA - 1])}
    flat = {s: 1.0 for s in SPECTRA}
    assert route_r({"a": a}, "a", "b").reason == REASON_ABSENT
    assert route_r({"a": a, "b": few}, "a", "b").reason == REASON_FEW_SPECTRA
    assert route_r({"a": a, "b": flat}, "a", "b").reason == REASON_FLAT
    assert route_r({"a": a, "b": few}, "a", "b", min_spectra=5).r == pytest.approx(1.0)


def test_route_r_clears_needs_a_bar():
    one = route_r({"a": {s: float(i) for i, s in enumerate(SPECTRA)}}, "a", "a")  # r 1
    assert one.clears(0.95)
    assert not one.clears(None)


# --- the run's bar --------------------------------------------------------------------


def test_five_cho_neutrals_co_varying_record_a_bar_at_or_under_their_r():
    traces = _run(CHO[:5])
    bar = calibrate(common_trend_residuals(traces), DEPROTONATION, NITRATE)
    own = [one.r for one in bar.own]
    assert min(own) >= 0.8
    assert bar.bar is not None and bar.bar <= 0.8
    assert bar.reason is None
    assert bar.neutrals == tuple(sorted(CHO[:5]))
    # The +CH2 neighbour of each was read as a decoy, and rarely co-varies.
    assert len(bar.decoys["+CH2"]) == 5
    assert all(r is None or r < 0.5 for _, one in bar.decoys["+CH2"] for r in [one.r])
    row = bar.row
    assert row.n_own == 5 and row.unbounded


def test_four_such_neutrals_record_no_bar():
    traces = _run(CHO[:4])
    bar = calibrate(common_trend_residuals(traces), DEPROTONATION, NITRATE)
    assert all(one.r >= 0.8 for one in bar.own)
    assert bar.bar is None
    assert bar.reason == REASON_NO_BAR
    assert [row.bar for row in bar.rows] == list(ROUTE_FACT_GRID)
    assert all(row.n_own <= 4 for row in bar.rows)


def test_no_cho_neutral_on_the_base_records_why():
    traces = {("C2H3NO4", DEPROTONATION): {s: 1.0 + i for i, s in enumerate(SPECTRA)}}
    bar = calibrate(common_trend_residuals(traces), DEPROTONATION, NITRATE)
    assert bar.bar is None and bar.reason == REASON_NO_CHO_NEUTRALS
    assert bar.to_json()["n_neutrals"] == 0


def test_the_bar_rises_where_neighbours_co_vary_too():
    """A neighbour that co-varies as well as the neutral's own cluster leaves no
    ratio of 10 at a low r: the bar is where the own share pulls away."""
    rng = np.random.default_rng(3)
    trend = _trend(rng)
    residual_traces = {}
    for formula in CHO:
        signal = rng.normal(0, 1, len(SPECTRA))
        residual_traces[(formula, DEPROTONATION)] = _trace(trend, signal, 0.05, rng)
        residual_traces[(formula, NITRATE)] = _trace(trend, signal, 0.05, rng)
        # Every delta's neighbour follows the same abundance, more loosely.
        for delta, unit in NEIGHBOUR_DELTAS.items():
            neighbour = shifted(counts_of(formula), unit)
            if neighbour is None:
                continue
            residual_traces[(_text(neighbour), NITRATE)] = _trace(
                trend, signal, 1.2, rng
            )
    bar = calibrate(common_trend_residuals(residual_traces), DEPROTONATION, NITRATE)
    assert bar.bar is not None
    assert bar.bar > ROUTE_FACT_GRID[0]
    # At the lowest r the neighbours co-vary as often as the neutrals do.
    assert bar.rows[0].null_median > 0.5
    # Every row under the bar fails: the lowest that passes is the bar.
    under = [row for row in bar.rows if row.bar < bar.bar]
    assert under and not any(row.passes(5, 10.0) for row in under)


def test_bar_record_keeps_counts_and_shares():
    # A sixth neutral without its cluster is counted, and not among those read.
    lone = {(CHO[5], DEPROTONATION): np.linspace(-1, 1, len(SPECTRA))}
    traces = _run(CHO[:5], extra=lone)
    bar = calibrate(common_trend_residuals(traces), DEPROTONATION, NITRATE)
    record = bar.to_json()
    assert record == {
        "base": DEPROTONATION,
        "cluster": NITRATE,
        "bar": bar.bar,
        "reason": None,
        "lr": None if bar.row.lr is None else round(bar.row.lr, 3),
        "unbounded": bar.row.unbounded,
        "n_neutrals": 6,
        "n_own_read": 5,
        "n_decoys": {delta: len(pairs) for delta, pairs in bar.decoys.items()},
        "rows": [row.to_json() for row in bar.rows],
    }
    assert set(record["n_decoys"]) == set(NEIGHBOUR_DELTAS)
    assert record["n_decoys"]["+CH2"] == 5
    assert [row["bar"] for row in record["rows"]] == list(ROUTE_FACT_GRID)


# --- a partition's facts -------------------------------------------------------------


def test_negative_run_records_the_fact_on_both_routes():
    traces = _run(CHO[:5])
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    assert out.reason is None and out.polarity == "-"
    base = out.facts[f"{CHO[0]}|{DEPROTONATION}"]
    cluster = out.facts[f"{CHO[0]}|{NITRATE}"]
    assert base.fact and cluster.fact
    (route,) = base.routes
    assert route.partner_id == f"{CHO[0]}|{NITRATE}"
    assert route.clears and route.bar == out.chosen[NEG_PAIR].bar
    assert route.route_r.r >= 0.8 and route.route_r.n_spectra == 30
    assert route.files_together == tuple(SPECTRA)
    assert route.two_routes
    record = base.to_json()
    assert record["fact"] and record["exclusions"] == []
    assert record["routes"][0]["calibration"]["bar"] == route.bar


def test_negative_run_with_four_records_no_fact_and_why():
    traces = _run(CHO[:4])
    out = read_partition(
        _readings(traces), traces, instrument_type="orbi", clusters=[NITRATE]
    )
    one = out.facts[f"{CHO[0]}|{DEPROTONATION}"]
    assert not one.fact
    route = one.routes[0].to_json()
    assert route["bar"] is None and not route["clears"]
    assert route["calibration"]["reason"] == REASON_NO_BAR
    # The two routes are still a tag.
    assert one.two_routes


def test_n_neutral_records_no_route_fact_with_the_reason():
    rng = np.random.default_rng(11)
    signal = rng.normal(0, 1, len(SPECTRA))
    extra = {("C4H7NO5", DEPROTONATION): signal, ("C4H7NO5", NITRATE): signal}
    traces = _run(CHO[:5], extra=extra)
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    one = out.facts[f"C4H7NO5|{DEPROTONATION}"]
    assert one.routes[0].clears
    assert not one.fact
    assert [e.to_json() for e in one.exclusions] == [
        {"kind": EXCLUDED_TWIN, "elements": ["N"]}
    ]


def test_br_neutral_excluded_on_a_negative_run():
    rng = np.random.default_rng(12)
    signal = rng.normal(0, 1, len(SPECTRA))
    extra = {("C4H7BrO2", DEPROTONATION): signal, ("C4H7BrO2", "[M+Br]-"): signal}
    traces = _run(CHO[:5], extra=extra)
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    # No [M+Br]- pair on a nitrate run: the Br neutral's base reads none.
    assert f"C4H7BrO2|{DEPROTONATION}" not in out.facts


def test_formate_alias_committed_excludes():
    alias = _text(shifted(counts_of(CHO[0]), {"C": 1, "H": 2, "O": 2}, -1))
    traces = _run(CHO[:5])
    traces[(alias, "[M+HCOO]-")] = traces[(CHO[0], NITRATE)]
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    one = out.facts[f"{CHO[0]}|{DEPROTONATION}"]
    assert not one.fact
    assert one.exclusions[0].to_json() == {
        "kind": EXCLUDED_FORMATE_ALIAS,
        "alias": alias,
    }
    assert out.facts[f"{CHO[1]}|{DEPROTONATION}"].fact


def test_labelled_profile_reads_no_fact():
    traces = {
        (n, "[M+^NO3]-" if a == NITRATE else a): t for (n, a), t in _run(CHO).items()
    }
    out = read_partition(
        _readings(traces),
        traces,
        instrument_type="orbi",
        clusters=["[M+^NO3]-"],
        labelled=True,
    )
    assert out.reason == REASON_LABELLED_PROFILE
    assert out.bars == ()
    assert out.summary()["route_pairs"] == [
        {"adducts": sorted([DEPROTONATION, "[M+^NO3]-"]), "base": None, "bar": None}
    ]
    one = out.facts[f"{CHO[0]}|{DEPROTONATION}"]
    assert not one.fact
    assert one.exclusions[0].kind == EXCLUDED_LABELLED
    assert one.routes[0].bar is None and one.routes[0].calibration is None


def test_another_cluster_records_its_routes_uncalibrated():
    iodide = "[M+I]-"
    traces = {(n, iodide if a == NITRATE else a): t for (n, a), t in _run(CHO).items()}
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[iodide]
    )
    assert out.reason == REASON_UNCALIBRATED_CLUSTER
    assert out.bars == ()
    pair = tuple(sorted((DEPROTONATION, iodide)))
    assert out.chosen == {pair: None}
    for formula in CHO:
        for adduct in (DEPROTONATION, iodide):
            one = out.facts[f"{formula}|{adduct}"]
            assert not one.fact and one.two_routes
            assert one.exclusions[0].kind == EXCLUDED_UNCALIBRATED_CLUSTER
            (route,) = one.routes
            assert route.bar is None and route.calibration is None
            assert route.route_r.r is not None
            assert len(route.files_together) == len(SPECTRA)
    # The +CH2 neighbours' cluster traces have no base route: no pair.
    assert len(out.facts) == 2 * len(CHO)


def test_a_calibrated_cluster_beside_another_keeps_its_fact():
    iodide = "[M+I]-"
    traces = _run(CHO[:5])
    traces[(CHO[5], DEPROTONATION)] = traces[(CHO[0], DEPROTONATION)]
    traces[(CHO[5], iodide)] = traces[(CHO[0], NITRATE)]
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[iodide, NITRATE]
    )
    assert out.reason is None
    assert out.chosen[NEG_PAIR] is not None
    assert out.chosen[tuple(sorted((DEPROTONATION, iodide)))] is None
    assert out.facts[f"{CHO[0]}|{DEPROTONATION}"].fact
    one = out.facts[f"{CHO[5]}|{iodide}"]
    assert not one.fact and one.two_routes and not one.exclusions


def test_negative_run_without_a_route_cluster():
    traces = _run(CHO[:5])
    for clusters in ([], ["[M]-."], [DEPROTONATION], ["[M+H]+"]):
        out = read_partition(
            _readings(traces), traces, instrument_type="tof", clusters=clusters
        )
        assert out.reason == REASON_NO_ROUTE_CLUSTER and not out.facts


def test_no_polarity_reads_nothing():
    out = read_partition(
        [Reading("x", "C2H4O2", "M")], {}, instrument_type="tof", clusters=[]
    )
    assert out.reason == REASON_NO_POLARITY


PROTON, UREA = "[M+H]+", "[M+CH4N2O+H]+"
#: A route pair is named by its adducts sorted as text.
POS_PAIR = tuple(sorted((PROTON, UREA)))


def _positive(own, *, seed=5, n_noise=0.25, extra=None):
    rng = np.random.default_rng(seed)
    trend = _trend(rng)
    traces = {}
    for formula in own:
        signal = rng.normal(0, 1, len(SPECTRA))
        traces[(formula, PROTON)] = _trace(trend, signal, n_noise, rng)
        traces[(formula, UREA)] = _trace(trend, signal, n_noise, rng)
    for formula in FILLER:
        traces[(formula, PROTON)] = _trace(
            trend, rng.normal(0, 1, len(SPECTRA)), n_noise, rng
        )
    for key, signal in (extra or {}).items():
        traces[key] = _trace(trend, signal, n_noise, rng)
    return traces


def test_positive_orbitrap_takes_the_lower_bar_of_both_ways():
    traces = _positive(CHO[:5])
    out = read_partition(_readings(traces), traces, instrument_type="orbi")
    ways = [(bar.base, bar.cluster) for bar in out.bars]
    # The pair's adducts sorted as text, the first as the base first.
    assert ways == [POS_PAIR, POS_PAIR[::-1]]
    chosen = out.chosen[POS_PAIR]
    assert chosen.bar == min(b.bar for b in out.bars if b.bar is not None)
    assert out.facts[f"{CHO[0]}|{PROTON}"].fact
    assert out.facts[f"{CHO[0]}|{UREA}"].fact


def test_positive_orbitrap_one_way_short_takes_the_other():
    """Filler on [M+H]+ only: the urea way has no CHO neutral beyond the five,
    the proton way reads the filler as neutrals that do not co-vary; both
    qualify or one does, and the pair holds the one that did."""
    traces = _positive(CHO[:5])
    out = read_partition(_readings(traces), traces, instrument_type="orbi")
    held = [b for b in out.bars if b.bar is not None]
    assert held and out.chosen[POS_PAIR] in held


def test_positive_n_neutral_and_shared_ion_excluded():
    rng = np.random.default_rng(21)
    signal = rng.normal(0, 1, len(SPECTRA))
    extra = {("C4H9NO2", PROTON): signal, ("C4H9NO2", UREA): signal}
    traces = _positive(CHO[:5], extra=extra)
    readings = _readings(traces)
    # CHO[1] on [M+H]+ shares its ion with another committed neutral.
    readings.append(
        Reading("twin", "C99", "[M+X]+", ion_formula=f"ion:{CHO[1]}{PROTON}")
    )
    out = read_partition(readings, traces, instrument_type="orbi")
    n_row = out.facts[f"C4H9NO2|{PROTON}"]
    assert not n_row.fact
    assert n_row.exclusions[0].to_json() == {"kind": EXCLUDED_TWIN, "elements": ["N"]}
    own = out.facts[f"{CHO[1]}|{PROTON}"]
    assert not own.fact
    assert own.exclusions[0].kind == EXCLUDED_SHARED_ION
    assert own.exclusions[0].detail["neutrals"] == sorted(["C99", CHO[1]])
    # Its urea row is held off by the partner's ion, on the route itself.
    partner = out.facts[f"{CHO[1]}|{UREA}"]
    assert not partner.fact and partner.exclusions == ()
    assert partner.routes[0].clears and not partner.routes[0].holds
    assert partner.routes[0].exclusions[0].kind == EXCLUDED_SHARED_ION
    assert out.facts[f"{CHO[2]}|{UREA}"].fact


def test_positive_tof_reads_none():
    traces = _positive(CHO[:5])
    out = read_partition(_readings(traces), traces, instrument_type="tof")
    assert out.reason == REASON_POSITIVE_TOF and out.bars == ()
    assert out.summary()["route_pairs"][0]["bar"] is None
    one = out.facts[f"{CHO[0]}|{PROTON}"]
    assert not one.fact
    assert one.exclusions[0].kind == EXCLUDED_POSITIVE_TOF
    assert one.routes[0].route_r.r is not None and one.two_routes


def test_positive_unknown_instrument_reads_none():
    traces = _positive(CHO[:5])
    out = read_partition(_readings(traces), traces, instrument_type=None)
    assert out.facts[f"{CHO[0]}|{PROTON}"].exclusions[0].kind == EXCLUDED_NOT_ORBITRAP


def test_two_routes_counts_files_together_and_own_routes():
    traces = _run(CHO[:5])
    # CHO[0]'s cluster committed in one file only.
    traces[(CHO[0], NITRATE)] = {SPECTRA[0]: 1.0}
    traces[(CHO[1], "[M+HCOO]-")] = traces[(CHO[1], NITRATE)]
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    one = out.facts[f"{CHO[0]}|{DEPROTONATION}"]
    assert one.routes[0].files_together == (SPECTRA[0],)
    assert not one.two_routes
    assert one.routes[0].route_r.reason == REASON_FEW_SPECTRA
    # A side channel is no route pair at all on a negative run.
    assert all(
        route.partner_adduct != "[M+HCOO]-"
        for route in out.facts[f"{CHO[1]}|{DEPROTONATION}"].routes
    )


def test_one_file_batch_needs_one_file_together():
    traces = {
        ("C5H8O4", DEPROTONATION): {"s1": 1.0},
        ("C5H8O4", NITRATE): {"s1": 2.0},
    }
    out = read_partition(
        _readings(traces), traces, instrument_type="orbi", clusters=[NITRATE]
    )
    one = out.facts[f"C5H8O4|{DEPROTONATION}"]
    assert one.two_routes and not one.fact


def test_a_row_without_its_other_route_records_nothing():
    traces = _run(CHO[:5])
    traces[("C6H10O3", DEPROTONATION)] = traces[(CHO[0], DEPROTONATION)]
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    assert f"C6H10O3|{DEPROTONATION}" not in out.facts


def test_partition_summary():
    traces = _run(CHO[:5])
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    summary = out.summary()
    assert summary["rows_with_fact"] == 10
    assert summary["rows_two_routes"] == 10
    assert summary["route_pairs"] == [
        {
            "adducts": list(NEG_PAIR),
            "base": DEPROTONATION,
            "bar": out.bars[0].bar,
        }
    ]
    assert summary["files"] == 30 and summary["traces"] == len(traces)
    assert summary["bars"] == [bar.to_json() for bar in out.bars]
    # It names no formula, so its size does not grow with the batch.
    text = json.dumps(summary)
    assert not any(formula in text for formula, _ in traces)


# --- the null's median, the lower bar, side channels and labels ----------------------


def _flat_filler(adduct, n=101):
    """Constant traces enough to hold every spectrum's median log height at 0,
    so a trace's residual is its log height."""
    return {(f"C{50 + i}H100O2", adduct): {s: 1.0 for s in SPECTRA} for i in range(n)}


def _exp(values):
    return {s: math.exp(v) for s, v in zip(SPECTRA, values)}


def test_the_null_is_the_median_over_the_deltas():
    """Seven of the fifteen deltas' neighbours co-vary as the neutrals' own
    clusters do: their median share is 0, so the bar is the grid's first r
    (their mean, 7/15, would leave no ratio of 10 anywhere)."""
    rng = np.random.default_rng(31)
    traces = _flat_filler("[M+CO3]-")
    deltas = list(NEIGHBOUR_DELTAS)[:7]
    for formula in CHO[:5]:
        signal = rng.normal(0, 1, len(SPECTRA))
        traces[(formula, DEPROTONATION)] = _exp(signal)
        traces[(formula, NITRATE)] = _exp(signal)
        for delta in deltas:
            neighbour = _text(shifted(counts_of(formula), NEIGHBOUR_DELTAS[delta]))
            traces[(neighbour, NITRATE)] = _exp(signal)
    bar = calibrate(common_trend_residuals(traces), DEPROTONATION, NITRATE)
    assert bar.rows[0].null_median == 0.0
    assert bar.bar == ROUTE_FACT_GRID[0]


def test_the_pair_holds_the_lower_bar_of_its_two_ways():
    """Neighbours of the five neutrals on the urea cluster follow them loosely
    through eight deltas. Read from [M+H]+ to the cluster, eight of fifteen
    neighbour shares are taken until r passes them, and the bar rises; read
    the other way, only seven deltas reach them, the median stays 0 and the
    bar is the grid's first. The pair holds the lower."""
    rng = np.random.default_rng(41)
    traces = _flat_filler("[M+K]+")
    deltas = ["+CH2", "+O", "+H2", "+C2H4", "+CO", "+H2O", "+O2", "+CH2O"]
    for formula in CHO[:5]:
        signal = rng.normal(0, 1, len(SPECTRA))
        traces[(formula, PROTON)] = _exp(signal)
        traces[(formula, UREA)] = _exp(signal)
        for delta in deltas:
            neighbour = _text(shifted(counts_of(formula), NEIGHBOUR_DELTAS[delta]))
            traces[(neighbour, UREA)] = _exp(signal + rng.normal(0, 0.6, len(SPECTRA)))
    out = read_partition(_readings(traces), traces, instrument_type="orbi")
    ways = {(b.base, b.cluster): b.bar for b in out.bars}
    assert ways[(UREA, PROTON)] == ROUTE_FACT_GRID[0]
    assert ways[(PROTON, UREA)] is not None
    assert ways[(PROTON, UREA)] > ROUTE_FACT_GRID[0]
    chosen = out.chosen[POS_PAIR]
    assert (chosen.base, chosen.bar) == (UREA, ROUTE_FACT_GRID[0])


def test_two_adducts_of_one_route_class_are_no_route_pair():
    traces = _positive(CHO[:5])
    for formula in CHO[:5]:
        traces[(formula, "[M+NH4]+")] = traces[(formula, PROTON)]
        traces[(formula, "[M+^NH4]+")] = traces[(formula, UREA)]
    out = read_partition(_readings(traces), traces, instrument_type="orbi")
    pairs = set(out.chosen)
    assert tuple(sorted(("[M+NH4]+", "[M+^NH4]+"))) not in pairs
    assert tuple(sorted(("[M+NH4]+", PROTON))) in pairs


def test_a_side_channel_pair_is_never_two_routes():
    traces = _positive(CHO[:5])
    for formula in CHO[:5]:
        traces[(formula, "[M+NH4]+")] = traces[(formula, UREA)]
    out = read_partition(_readings(traces), traces, instrument_type="orbi")
    routes = {r.partner_adduct: r for r in out.facts[f"{CHO[0]}|{PROTON}"].routes}
    assert routes[UREA].own_routes and routes[UREA].two_routes
    side = routes["[M+NH4]+"]
    assert len(side.files_together) == len(SPECTRA)
    assert not side.own_routes and not side.two_routes


def test_a_label_counts_as_its_element():
    assert elements_of({"C": 2, "^N": 1}) == {"C", "N"}
    rng = np.random.default_rng(13)
    signal = rng.normal(0, 1, len(SPECTRA))
    extra = {("C3H5^NO5", DEPROTONATION): signal, ("C3H5^NO5", NITRATE): signal}
    traces = _run(CHO[:5], extra=extra)
    out = read_partition(
        _readings(traces), traces, instrument_type="tof", clusters=[NITRATE]
    )
    one = out.facts[f"C3H5^NO5|{DEPROTONATION}"]
    assert one.exclusions[0].to_json() == {"kind": EXCLUDED_TWIN, "elements": ["N"]}
