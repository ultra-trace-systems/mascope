"""The instrument class and the TOF test set's rules (MAS-1709).

The contract is peaky's at ``v0.11.0b1``, sections 1.2 and 1.3; see
``mascope_tools.composition.tof_test_set``.
"""

import math

import pytest

from mascope_tools.composition import tof_test_set as T


def _points(*ions, residual=0.0, retained=True):
    """A calibration record's points: each (ion, exact m/z[, residual])."""
    out = []
    for ion in ions:
        name, mz, *rest = ion
        out.append(
            {
                "ion": name,
                "target_mz": mz,
                "observed_mz": mz,
                "residual_ppm": rest[0] if rest else residual,
                "retained": retained,
            }
        )
    return out


def _record(points, status="ok"):
    return {"status": status, "quality": {"points": points}}


# --- the instrument class ---------------------------------------------------------


def test_an_orbitrap_file_at_r200_30000_is_not_assessed_on_its_own():
    record = T.instrument_class_record(30_000.0, "orbi")
    # The contract reads the width alone: TOF-class, assessed only on a batch
    # with a fitted TOF axis.
    assert record["class"] == T.CLASS_TOF
    assert record["assessed"] is False
    assert record["reason"] == T.NOT_ASSESSED_TOF_FILE
    assert record["r200"] == 30_000.0
    assert record["file_type"] == "orbi"


def test_the_class_turns_at_50000():
    assert T.instrument_class(T.ORBITRAP_R200) == T.CLASS_ORBITRAP
    assert T.instrument_class(T.ORBITRAP_R200 - 1) == T.CLASS_TOF
    record = T.instrument_class_record(T.ORBITRAP_R200, "orbi")
    assert record["assessed"] is True
    assert "reason" not in record


@pytest.mark.parametrize("r200", [None, float("nan"), 0.0, -1.0, "x"])
def test_a_file_with_no_width_model_has_no_class(r200):
    record = T.instrument_class_record(r200, "tof")
    assert record["class"] is None
    assert record["r200"] is None
    assert record["assessed"] is False
    assert record["reason"] == T.NOT_ASSESSED_NO_WIDTH


def test_a_batch_reads_its_samples_median_r200():
    assert T.batch_class([9_000.0, 11_000.0, None, 70_000.0]) == (
        T.CLASS_TOF,
        11_000.0,
    )
    assert T.batch_class([60_000.0, 70_000.0]) == (T.CLASS_ORBITRAP, 65_000.0)
    assert T.batch_class([None, float("nan")]) == (None, None)


# --- the axis ----------------------------------------------------------------------


def test_calibration_points_reads_the_kept_points_of_a_fit():
    record = _record(
        _points(("NO3-", 61.988, 0.5))
        + _points(("HNO3NO3-", 124.98, 1.0), retained=False)
    )
    assert T.calibration_points(record) == [("NO3-", 61.988, 0.5)]
    for status in ("failed", "unfitted"):
        assert T.calibration_points({**record, "status": status}) is None
    # A record from before the points were kept says nothing of them.
    assert T.calibration_points({"mode": 1, "par": {}, "verified": True}) is None
    assert T.calibration_points(None) is None


def test_no_files_no_axis():
    axis, record = T.fit_residual_axis({})
    assert axis is None
    assert record["reason"] == T.NO_AXIS_NO_FILES


def test_files_without_points_make_no_axis():
    axis, record = T.fit_residual_axis({"s1": None, "s2": []})
    assert axis is None
    assert record["reason"] == T.NO_AXIS_NO_POINTS
    assert record["files"] == 2


def test_too_few_ions_make_no_axis():
    files = {
        "s1": [("a", 60.0, 0.0), ("b", 120.0, 0.0)],
        "s2": [("a", 60.0, 0.0), ("b", 120.0, 0.0)],
    }
    axis, record = T.fit_residual_axis(files)
    assert axis is None
    assert record["reason"] == T.NO_AXIS_TOO_FEW_IONS
    assert len(record["ions"]) == 2


def test_the_axis_pools_the_ions_half_the_files_kept():
    files = {
        "s1": [("a", 60.0, 1.0), ("b", 120.0, 3.0), ("c", 180.0, 2.0)],
        "s2": [("a", 60.0, 3.0), ("b", 120.0, 3.0), ("c", 180.0, 2.0)],
        # Kept in one file of four: not one of the axis's ions.
        "s3": [("d", 400.0, 30.0)],
        # A fourth fitted file: a, b and c are kept in two files of four,
        # exactly half, and still the axis's ions.
        "s4": [("e", 240.0, 1.0)],
    }
    axis, record = T.fit_residual_axis(files)
    assert record["fitted"] is True
    assert record["files_with_points"] == 4
    assert [ion["ion"] for ion in record["ions"]] == ["a", "b", "c"]
    # Each ion's residual is its median over the files that kept it.
    assert [ion["residual_ppm"] for ion in record["ions"]] == [2.0, 3.0, 2.0]
    assert axis.mu == 2.0
    # The scaled MAD (0) is under the floor.
    assert axis.sigma == T.SIGMA_FLOOR_PPM
    assert (axis.first, axis.last, axis.n) == (60.0, 180.0, 3)
    assert record["axis"]["self_calibrated"] is None


def test_an_ions_residual_is_its_median_over_the_files():
    files = {
        f"s{i}": [("a", 60.0, r), ("b", 120.0, 0.0), ("c", 180.0, 0.0)]
        for i, r in enumerate((1.0, 1.0, 4.0))
    }
    _, record = T.fit_residual_axis(files)
    assert record["ions"][0]["residual_ppm"] == 1.0


def test_the_axis_sigma_is_the_scaled_mad_above_the_floor():
    files = {"s1": [("a", 60.0, -4.0), ("b", 120.0, 0.0), ("c", 180.0, 4.0)]}
    axis, _ = T.fit_residual_axis(files)
    assert axis.sigma == pytest.approx(T.MAD_SCALE * 4.0)


def test_one_reading_per_ion_and_file():
    # The line nearest the axis, whichever the record lists first.
    files = {"s1": [("a", 60.0, 1.0), ("a", 60.0, 5.0), ("b", 90.0, 1.0)]}
    files["s1"].append(("c", 120.0, 1.0))
    _, record = T.fit_residual_axis(files)
    assert record["ions"][0] == {
        "ion": "a",
        "mz": 60.0,
        "residual_ppm": 1.0,
        "files": 1,
    }


def test_sigma_grows_outside_the_span():
    axis = T.TofAxis(mu=0.0, sigma=2.0, first=100.0, last=200.0, n=5)
    assert axis.sigma_at(150.0) == 2.0
    assert axis.sigma_at(300.0) == pytest.approx(2.0 + 100 * T.GROWTH_PPM_PER_DA)
    assert axis.sigma_at(50.0) == pytest.approx(2.0 + 50 * T.GROWTH_PPM_PER_DA)


def test_the_span_ends_reach_their_edge_window():
    axis = T.TofAxis(mu=1.0, sigma=2.0, first=100.0, last=200.0, n=5)
    hi = 200.0 * (1 + (1.0 + T.EDGE_K * 2.0) * 1e-6)
    lo = 100.0 * (1 + (1.0 - T.EDGE_K * 2.0) * 1e-6)
    assert not axis.above_span(hi)
    assert axis.above_span(hi + 1e-6)
    assert not axis.below_span(lo)
    assert axis.below_span(lo - 1e-6)


def test_an_axis_round_trips_through_its_record():
    axis = T.TofAxis(mu=0.5, sigma=2.5, first=60.0, last=190.0, n=4)
    assert T.TofAxis.from_json(axis.to_json()) == axis
    assert T.TofAxis.from_json({"mu_ppm": 1.0}) is None
    assert T.TofAxis.from_json(None) is None


# --- a pair's window ------------------------------------------------------------


def test_the_position_uncertainty():
    # sqrt(median^2 + (1.4826 MAD)^2 / n)
    offsets = [1.0, 2.0, 6.0, 3.0]
    med = 2.5
    mad = 1.0
    expect = math.sqrt(med**2 + (T.MAD_SCALE * mad) ** 2 / 4)
    assert T.position_uncertainty(offsets) == pytest.approx(expect)
    assert T.position_uncertainty([None]) is None


def test_a_pair_pools_its_files_at_their_median():
    pooled, offsets = T.pool_files([150.0, 150.0003, None, 150.0012, float("nan")])
    # The median, not the mean.
    assert pooled == 150.0003
    # Each file's offset from the pooled m/z, in ppm: their median is 0, so
    # the position uncertainty is their scatter alone.
    assert offsets == pytest.approx([-2.0, 0.0, 6.0], abs=1e-4)
    assert T.position_uncertainty(offsets) == pytest.approx(
        T.MAD_SCALE * 2.0 / math.sqrt(3), abs=1e-4
    )
    assert T.pool_files([None, 0.0]) is None
    assert T.pool_files([]) is None


def test_the_window_widens_by_the_position_uncertainty():
    axis = T.TofAxis(mu=0.0, sigma=2.0, first=50.0, last=300.0, n=6)
    window = T.pair_window(axis, 150.0, [3.0, 3.0, 3.0])
    assert window["axis_sigma_ppm"] == 2.0
    assert window["position_ppm"] == 3.0
    assert window["sigma_ppm"] == pytest.approx(math.sqrt(13.0), abs=1e-4)


def test_a_pair_four_sigma_off_the_centre_is_off_the_window():
    axis = T.TofAxis(mu=1.0, sigma=2.0, first=50.0, last=300.0, n=6)
    exact = 150.0
    # Its members agree closely: the widening is small, and the test reads
    # the unwidened window anyway.
    off = exact * (1 + (1.0 + 4 * 2.0) * 1e-6)
    record = T.read_position(axis, off, exact, [0.0, 0.1, -0.1])
    assert record["z"] == pytest.approx(4.0)
    assert record["tof_off_window"] is True
    inside = exact * (1 + (1.0 + 2 * 2.0) * 1e-6)
    assert T.read_position(axis, inside, exact, [0.0])["tof_off_window"] is False


def test_the_off_window_test_reads_the_unwidened_sigma():
    axis = T.TofAxis(mu=0.0, sigma=2.0, first=50.0, last=300.0, n=6)
    exact = 150.0
    mz = exact * (1 + 7.0 * 1e-6)
    # Members scattered widely widen the window to well past 7 ppm, but the
    # committed reading's own test is against the axis's 3 sigma.
    record = T.read_position(axis, mz, exact, [-10.0, 0.0, 10.0])
    assert record["sigma_ppm"] > 7.0 / 3
    assert record["tof_off_window"] is True


def test_past_the_span_flags_the_side_and_no_exact_mz_no_off_window():
    axis = T.TofAxis(mu=0.0, sigma=2.0, first=100.0, last=200.0, n=6)
    above = T.read_position(axis, 260.0, None, [0.0])
    assert (above["tof_above_span"], above["tof_below_span"]) == (True, False)
    assert above["tof_extrapolated"] is False
    assert "tof_off_window" not in above
    below = T.read_position(axis, 60.0, None, [0.0])
    assert (below["tof_above_span"], below["tof_below_span"]) == (False, True)


# --- the lines ------------------------------------------------------------------


def _line(lines, nominal):
    return next(line for line in lines if line["nominal"] == nominal)


def test_a_bromine_m2_line_is_testable_and_a_fact():
    lines = T.tof_lines("C2HF3O2Br-", 192.9, 8000.0)
    m2 = _line(lines, 2)
    assert (m2["testable"], m2["fact"]) == (True, True)
    assert m2["halogen_share"] > 0.99
    assert m2["tolerance_da"] == pytest.approx(
        T.TOF_POS_FWHM * 194.9 / 8000.0, abs=1e-5
    )
    # Never an M+1 line, and none under 0.03 of the anchor, however much
    # of it the heavy isotopes carry.
    assert _line(lines, 1)["testable"] is False
    m4 = _line(lines, 4)
    assert m4["heavy_share"] > 0.99 and m4["ratio"] < T.MAJOR_RATIO
    assert m4["testable"] is False


def test_a_halogen_line_under_a_quarter_of_the_anchor_is_no_fact():
    m6 = _line(T.tof_lines("CHCl3NO3-"), 6)
    assert m6["halogen_share"] == 1.0
    assert T.MAJOR_RATIO <= m6["ratio"] < T.TOF_FACT_RATIO
    assert (m6["testable"], m6["fact"]) == (True, False)


def test_a_sulfur_line_at_a_quarter_of_the_anchor_is_no_fact():
    # 34S carries it, not a halogen: testable, and no positive fact.
    m2 = _line(T.tof_lines("C2H6S6-"), 2)
    assert m2["ratio"] >= T.TOF_FACT_RATIO and m2["halogen_share"] == 0.0
    assert (m2["testable"], m2["fact"]) == (True, False)


def test_a_sulfur_m2_line_is_testable_but_no_fact():
    m2 = _line(T.tof_lines("C6H5SO3-"), 2)
    assert m2["testable"] is True
    assert m2["fact"] is False
    assert "tolerance_da" not in m2


def test_13c_and_18o_lines_test_nothing():
    lines = T.tof_lines("C20H31O8-")
    assert lines and not any(line["testable"] for line in lines)


def test_silicon_lines_test_nothing_on_a_tof():
    lines = T.tof_lines("C8H24O4Si4NO3-")
    assert not any(line["testable"] for line in lines)


def test_a_weak_halogen_line_tests_without_being_a_fact():
    # One chlorine in a big ion: its M+2 is 37Cl's but under 0.25 of the
    # anchor once the carbon lines' share is added... it stays testable.
    m2 = _line(T.tof_lines("C40H60ClO2-"), 2)
    assert m2["testable"] is (m2["heavy_share"] >= 0.5 and m2["ratio"] >= 0.03)
    assert m2["fact"] is (m2["testable"] and m2["ratio"] >= T.TOF_FACT_RATIO)


@pytest.mark.parametrize("ion", [None, "", "[13C]CH4O-", "notaformula-"])
def test_an_ion_nobody_can_read_has_no_lines(ion):
    assert T.tof_lines(ion) is None


# --- silicon ----------------------------------------------------------------------


def test_a_siloxane_chain_links_readings_one_unit_apart():
    d3, d4, d5 = "C6H18O3Si3", "C8H24O4Si4", "C10H30O5Si5"
    chains = T.step_components([d3, d5, d4, "C9H16O4"], T.SILOXANE_STEP, "Si")
    assert chains[0] == frozenset({d3, d4, d5})
    assert T.siloxane_chain_of("C8H24O4Si4", chains) == chains[0]


def test_a_chain_member_keeps_a_carbon():
    # One unit below C2H8O2Si2 is H2OSi, which keeps no carbon: on no chain,
    # whichever of the two comes first.
    for neutrals in (["H2OSi", "C2H8O2Si2"], ["C2H8O2Si2", "H2OSi"]):
        chains = T.step_components(neutrals, T.SILOXANE_STEP, "Si")
        assert chains == [frozenset({"C2H8O2Si2"})]


def test_an_si_reading_off_any_chain_sits_on_none():
    chains = T.step_components(["C6H18O3Si3", "C10H30O5Si5"], T.SILOXANE_STEP, "Si")
    # Two units apart: no link.
    assert all(len(chain) == 1 for chain in chains)
    assert T.siloxane_chain_of("C3H10OSi", chains) == frozenset()


# --- the split and the reagent ----------------------------------------------------


def test_the_hno3_twins_join_where_their_base_channel_is():
    assert T.twin_channels(["[M+NO3]-", "[M-H]-"]) == ["[M+HNO3+NO3]-"]
    assert T.twin_channels(["[M+Br]-"]) == ["[M+HNO3+Br]-"]
    assert T.twin_channels(["[M+NO3]-", "[M+HNO3+NO3]-"]) == []
    assert T.twin_channels(["[M+H]+"]) == []


def test_an_acid_cluster_channel():
    assert T.is_acid_cluster("[M+HNO3+NO3]-")
    assert T.is_acid_cluster("[M+H^NO3+^NO3]-")
    assert not T.is_acid_cluster("[M+NO3]-")
    assert not T.is_acid_cluster(None)


def test_the_nitrate_is_carried_over_at_90_percent_and_3_clusters():
    clusters = ["CH2O2", "C2H2O4", "C2HF3O2"]
    assert T.carryover(0.9, clusters)["carried"] is True
    assert T.carryover(0.89, clusters)["carried"] is False
    assert T.carryover(1.0, clusters[:2])["carried"] is False
    assert T.carryover(None, clusters)["carried"] is False
    assert T.carryover(1.0, clusters)["clusters"] == sorted(clusters)
