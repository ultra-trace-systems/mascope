"""Each sample's calibrated window and its batch's (``calibrated_window``).

The window peaky's step 1 counts competitors in (its contract at
``v0.11.0b1``, section 5.1), on the core decision MAS-1710 names: the mass
gate's refit anchors, at the contract's minimum of 20, mu +- 3 sigma with
sigma not widened; a batch's pooled core on an Orbitrap, the window it lends a
short sample, and the run window (MAS-1697).
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

from mascope_backend.api.new.peak_assignments import batch_window
from mascope_backend.api.new.peak_assignments.calibrated_window import (
    CAL_MIN_N,
    CAL_SIGMA_FLOOR_PPM,
    CALIBRATED_WINDOW,
    batch_windows,
    batch_windows_by_mode,
    peak_window,
    pool_core,
    position,
    record_sample_window,
    robust_centre,
    sample_window,
    standing_calibrated_window_record,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SourceLineCap
from mascope_backend.api.new.peak_assignments.run_snapshot import (
    CALIBRATED_WINDOW_KEY,
    measurement_model_record,
)
from mascope_tools.composition.mass_accuracy import PRED_SIGMA_PPM, SampleMassAccuracy
from mascope_tools.composition.measurement_model import MeasurementModel
from mascope_tools.composition.ms2.subformula import ion_mz


def commit(i, error, *, tracked=True, mz=None, formula=None, ion=None, height=1.0e4):
    """A committed monoisotopic row the mass gate measured; ``tracked`` an
    isotopologue tracks it, which makes it an anchor."""
    return {
        "peak_assignment_id": f"r{i}",
        "role": "M0",
        "assigned_formula": formula or f"C{i + 1}H4O2",
        "ion_formula": ion or f"C{i + 1}H3O2-",
        "mz_error_ppm": error,
        "sample_peak_mz": 100.0 + 20.0 * i if mz is None else mz,
        "sample_peak_intensity": height,
        "provenance": {
            "mass_gate": {"corroborated_by": "isotopologue" if tracked else None}
        },
    }


def source_line(i, error, intensity=1.0e3):
    """A monoisotopic line the reagent pre-pass claimed."""
    return {
        "peak_assignment_id": f"s{i}",
        "role": "reagent",
        "isotope_label": None,
        "mz_error_ppm": error,
        "sample_peak_id": f"sp{i}",
        "sample_peak_intensity": intensity,
    }


def spread(n, centre, step=0.02):
    """``n`` errors about ``centre``, symmetric, ``step`` apart."""
    return [centre + step * (k - (n - 1) / 2) for k in range(n)]


def sample(errors, *, instrument="orbi", first=0):
    """A sample's window record over one tracked commit per error, each of a
    carbon-bearing ion of its own (``first`` numbers them)."""
    rows = [commit(first + k, error) for k, error in enumerate(errors)]
    return sample_window(rows, instrument_type=instrument)


# --- a sample's own window ---------------------------------------------------------


def test_robust_centre_trims_about_the_median_and_floors_sigma():
    errors = spread(20, 1.8, step=0.1) + [5.0]
    mu, sigma, kept = robust_centre(errors, CAL_MIN_N)
    # The outlier is over 2 ppm from the median, not from zero: a source
    # sitting 1.8 ppm off keeps its core.
    assert kept == 20
    assert mu == pytest.approx(1.8)
    assert sigma == pytest.approx(
        1.4826 * np.median(np.abs(np.array(errors[:20]) - mu))
    )
    # Fewer than the minimum within 2 ppm: every error is kept.
    assert robust_centre([0.0] * 10 + [5.0] * 10, CAL_MIN_N)[2] == 20
    # A lucky-tight core is floored.
    assert robust_centre([0.3] * 25, CAL_MIN_N)[1] == CAL_SIGMA_FLOOR_PPM


def test_a_sample_at_20_anchors_records_its_own_window():
    rows = [commit(k, e) for k, e in enumerate(spread(18, 0.4, step=0.05))]
    # Neither an untracked commit nor an isotopologue anchors it.
    rows.append(commit(30, 0.4, tracked=False))
    rows.append({**commit(31, 0.4), "role": "iso_child"})
    lines = [source_line(0, 0.35), source_line(1, 0.45)]
    # A line brighter than the calibrant cap is left out, as the refit does.
    lines.append(source_line(2, 0.4, intensity=9.0e5))
    cap = SourceLineCap(tic=1.0e6, tic_share_max=0.5)

    window = sample_window(rows, lines, cap, "orbi")

    assert (window["anchors"], window["commits"], window["source_lines"]) == (20, 18, 2)
    assert window["calibrated_alone"] is True
    errors = spread(18, 0.4, step=0.05) + [0.35, 0.45]
    mu, sigma, _ = robust_centre(errors, CAL_MIN_N)
    assert (window["mu_ppm"], window["sigma_ppm"]) == (round(mu, 4), round(sigma, 4))
    assert (window["k_sigma"], window["min_anchors"], window["trimmed"]) == (3.0, 20, 0)
    assert window["instrument"] == "orbi"
    # Every committed monoisotopic row spans the range, an untracked one too.
    assert window["committed_mz"] == [100.0, 700.0]
    # The pool takes the carbon-bearing commits it rests on, not the source's.
    assert len(window["pool_rows"]) == 18
    assert window["pool_rows"][0] == ["C1H3O2-", 100.0, round(errors[0], 4), 1.0e4]

    # One anchor short: no window of its own, only its anchors' median.
    short = sample_window(rows, lines[:1], cap, "orbi")
    assert (short["anchors"], short["calibrated_alone"]) == (19, False)
    assert "mu_ppm" not in short and "sigma_ppm" not in short
    assert short["anchor_median_ppm"] == pytest.approx(
        float(np.median(errors[:19])), abs=1e-4
    )


def test_a_rows_position_reads_against_the_unwidened_sigma():
    errors = spread(CAL_MIN_N, 0.0, step=0.05)
    rows = [commit(k, e) for k, e in enumerate(errors)]
    line = source_line(0, 0.0)
    window = sample_window(rows, [line])
    mu, sigma = window["mu_ppm"], window["sigma_ppm"]
    inside = commit(40, mu + 2.8 * sigma, tracked=False)
    outside = commit(41, mu + 3.2 * sigma, tracked=False)
    child = {**commit(42, mu - 3.5 * sigma), "role": "iso_child"}
    recorded = record_sample_window(rows + [inside, outside, child], [line])

    assert recorded["anchors"] == CAL_MIN_N + 1
    fact = inside["provenance"][CALIBRATED_WINDOW]
    # Against the window's own sigma, not the model's width, which adds the
    # prediction's 0.5 ppm in quadrature and would put both rows inside.
    width = math.hypot(recorded["sigma_ppm"], PRED_SIGMA_PPM)
    assert abs(3.2 * sigma) / width < 3
    assert fact == {
        "anchor": False,
        **position(inside["mz_error_ppm"], recorded["mu_ppm"], recorded["sigma_ppm"]),
    }
    assert fact["inside"] is True and 2.7 < fact["z"] < 2.9
    assert outside["provenance"][CALIBRATED_WINDOW]["inside"] is False
    # Every committed row has its place, an isotopologue's own error too.
    assert child["provenance"][CALIBRATED_WINDOW]["z"] < -3
    assert rows[0]["provenance"][CALIBRATED_WINDOW]["anchor"] is True
    # The source's line it rests on is marked as one of its anchors.
    assert line["provenance"][CALIBRATED_WINDOW]["anchor"] is True


def test_rows_placed_in_an_inherited_window_read_it_and_anchor_nothing():
    # A decoy arm's rows: their own anchors would fit a window of their own,
    # wider and off centre; they are placed in the control's instead
    # (peaky's contract, section 10.4).
    rows = [commit(k, e) for k, e in enumerate(spread(CAL_MIN_N, 1.0, step=0.2))]
    line = source_line(0, 1.0)
    own = sample_window(rows, [line])
    control = {"calibrated_alone": True, "mu_ppm": -0.15, "sigma_ppm": 0.3}
    assert (own["mu_ppm"], own["sigma_ppm"]) != (-0.15, 0.3)

    recorded = record_sample_window(rows, [line], inherited=control)

    assert recorded == {**control, "inherited": "control"}
    # The control's record is copied, never written into.
    assert "inherited" not in control
    for row in rows:
        assert row["provenance"][CALIBRATED_WINDOW] == {
            "anchor": False,
            **position(row["mz_error_ppm"], -0.15, 0.3),
        }
    # A source line anchors no inherited window, and is not marked.
    assert "provenance" not in line
    # A control short of its own window lends none: no row has a place.
    short = record_sample_window(rows, inherited={"calibrated_alone": False})
    assert short == {"calibrated_alone": False, "inherited": "control"}
    assert rows[0]["provenance"][CALIBRATED_WINDOW] == {"anchor": False}


def test_a_short_samples_rows_carry_their_anchors_and_no_position():
    rows = [commit(k, 0.1) for k in range(5)] + [commit(9, 0.2, tracked=False)]
    window = record_sample_window(rows)
    assert window["calibrated_alone"] is False
    assert [row["provenance"][CALIBRATED_WINDOW] for row in rows] == [
        {"anchor": True}
    ] * 5 + [{"anchor": False}]


def test_position_needs_an_error_and_a_window():
    assert position(1.0, 0.0, 0.5) == {"z": 2.0, "inside": True}
    assert position(-1.6, 0.0, 0.5) == {"z": -3.2, "inside": False}
    assert position(None, 0.0, 0.5) is None
    assert position(1.0, None, 0.5) is None
    assert position(1.0, 0.0, 0.0) is None


def test_the_run_keeps_the_window_beside_its_model():
    model = MeasurementModel.v1(SampleMassAccuracy(mu_ppm=0.1, sigma_ppm=0.2), 0.3)
    window = sample([0.1] * CAL_MIN_N)
    record = measurement_model_record(model, window=window)
    assert record[CALIBRATED_WINDOW] is window
    # One name throughout: the run's record, the rows and the batch peaks.
    assert CALIBRATED_WINDOW_KEY == CALIBRATED_WINDOW == "calibrated_window"
    assert CALIBRATED_WINDOW not in measurement_model_record(model)


# --- the batch ---------------------------------------------------------------------


def test_a_short_sample_in_a_pooling_batch_is_lent_a_window_about_its_own_centre():
    # Two samples short of 20, each anchoring the same 16 carbon-bearing ions,
    # over m/z 100-400: the pool holds 16 ions backed in 2 samples.
    a = sample(spread(16, 0.5))
    b = sample(spread(16, -0.5))
    record = batch_windows({"A": a, "B": b})

    pool = record["pool"]
    assert (pool["pooled"], pool["calibrates"]) == (True, True)
    assert len(pool["ions"]) == 16
    assert pool["ions"][0]["samples"] == ["A", "B"]
    assert pool["span"] == [100.0, 400.0]
    assert pool["committed_range"] == [100.0, 400.0]
    # The tallest row of each ion, the first sample's on a tie.
    assert pool["ions"][0]["error_ppm"] == a["pool_rows"][0][2]

    lent = record["windows"]["A"]
    assert lent["source"] == "lent"
    # About its own anchors' median, at the pooled sigma: no sample
    # calibrated alone to measure a run sigma.
    assert (lent["centre"], lent["width"]) == ("own", "pool")
    assert lent["mu_ppm"] == a["anchor_median_ppm"]
    assert lent["sigma_ppm"] == pool["sigma_ppm"]
    assert record["windows"]["B"]["mu_ppm"] == b["anchor_median_ppm"]
    # The run window comes off the lent windows when none calibrated alone.
    assert record["run_window"]["from"] == "lent"
    assert record["run_window"]["sigma_ppm"] == pool["sigma_ppm"]
    assert record["no_window"] is False


def test_a_lent_window_takes_the_batch_centre_under_15_anchors():
    a = sample(spread(16, 0.5))
    b = sample(spread(16, -0.5))
    c = sample([0.9] * 14)
    record = batch_windows({"A": a, "B": b, "C": c})
    window = record["windows"]["C"]
    assert (window["source"], window["centre"]) == ("lent", "batch")
    assert window["mu_ppm"] == record["pool"]["mu_ppm"]


def test_a_sample_calibrated_alone_lends_the_run_sigma_and_centre():
    alone = sample(spread(25, 0.2, step=0.03))
    a = sample(spread(16, 0.5))
    b = sample(spread(16, -0.5))
    c = sample([0.9] * 3)
    record = batch_windows({"A": a, "B": b, "C": c, "Z": alone})

    assert record["windows"]["Z"] == {
        "mu_ppm": alone["mu_ppm"],
        "sigma_ppm": alone["sigma_ppm"],
        "source": "own",
    }
    lent = record["windows"]["A"]
    assert (lent["width"], lent["sigma_ppm"]) == ("run", alone["sigma_ppm"])
    assert record["windows"]["C"]["mu_ppm"] == alone["mu_ppm"]
    assert record["run_window"] == {
        "mu_ppm": alone["mu_ppm"],
        "sigma_ppm": alone["sigma_ppm"],
        "from": "own",
        "samples": 1,
    }
    assert record["calibrated_alone"] == 1


def test_a_batch_with_no_sample_alone_and_a_short_pool_has_no_window():
    # Each sample's ions are its own: none is backed in two samples.
    record = batch_windows({"A": sample([0.1] * 10), "B": sample([0.2] * 10, first=20)})
    assert record["pool"]["calibrates"] is False
    assert record["pool"]["reason"] == "too_few_ions"
    assert record["pool"]["candidate_ions"] == 20
    assert (record["windows"], record["run_window"], record["no_window"]) == (
        {},
        None,
        True,
    )


def test_a_short_sample_of_a_batch_whose_pool_falls_short_takes_the_run_sigma():
    alone = sample(spread(25, 0.2, step=0.03))
    short = sample([0.7] * 3, first=50)
    empty = sample([], first=60)
    record = batch_windows({"S": short, "Z": alone, "E": empty})
    assert record["pool"]["calibrates"] is False
    assert record["windows"]["S"] == {
        "mu_ppm": 0.7,
        "sigma_ppm": alone["sigma_ppm"],
        "source": "run",
        "width": "run",
        "centre": "own",
    }
    assert record["windows"]["E"]["centre"] == "batch"
    assert record["windows"]["E"]["mu_ppm"] == alone["mu_ppm"]


def test_a_tof_batch_is_not_pooled():
    a = sample(spread(16, 0.5), instrument="tof")
    b = sample(spread(16, -0.5), instrument="tof")
    record = batch_windows({"A": a, "B": b})
    assert (record["pool"]["pooled"], record["pool"]["calibrates"]) == (False, False)
    assert record["pool"]["reason"] == "tof"
    # Its core is still counted, as peaky counts it.
    assert len(record["pool"]["ions"]) == 16
    assert record["no_window"] is True
    # One TOF sample is enough to keep the batch from pooling.
    assert batch_windows({"A": sample(spread(16, 0.5)), "B": b})["pool"]["pooled"] is (
        False
    )


def test_a_pool_too_narrow_for_the_committed_range_does_not_calibrate():
    rows_a = [commit(k, 0.1, mz=100.0 + k) for k in range(16)]
    rows_b = [commit(k, -0.1, mz=100.0 + k) for k in range(16)]
    # A commit no isotopologue tracks still widens the committed range.
    rows_b.append(commit(40, 0.0, tracked=False, mz=1000.0))
    pool = pool_core({"A": sample_window(rows_a), "B": sample_window(rows_b)})
    assert (pool["calibrates"], pool["reason"]) == (False, "too_narrow")
    assert pool["committed_range"] == [100.0, 1000.0]


def test_the_pool_takes_carbon_bearing_ions_once_each_the_tallest():
    rows_a = [commit(k, 0.1) for k in range(16)]
    rows_b = [commit(k, -0.1, height=2.0e4) for k in range(16)]
    # A carbon-free ion is no pool row, however well it anchors.
    rows_a.append(commit(30, 0.0, formula="HNO3", ion="NO3-"))
    rows_b.append(commit(30, 0.0, formula="HNO3", ion="NO3-"))
    pool = pool_core({"A": sample_window(rows_a), "B": sample_window(rows_b)})
    assert [ion["ion"] for ion in pool["ions"]].count("NO3-") == 0
    assert pool["candidate_ions"] == 16
    # B's rows are the taller.
    assert {ion["error_ppm"] for ion in pool["ions"]} == {-0.1}


# --- per ionization mode -----------------------------------------------------------


def test_each_mode_states_its_run_window_over_its_own_samples():
    # The positive files sit at +1 ppm, the negative ones at -2 ppm.
    pos = {f"P{k}": sample(spread(25, 1.0 + 0.1 * k, step=0.03)) for k in range(3)}
    neg = {f"N{k}": sample(spread(25, -2.0 - 0.1 * k, step=0.03)) for k in range(2)}
    mode_of = {**dict.fromkeys(pos, "pos"), **dict.fromkeys(neg, "neg")}

    by_mode = batch_windows_by_mode({**pos, **neg}, mode_of)

    # In the order of their first samples.
    assert list(by_mode) == ["pos", "neg"]
    for mode, group in (("pos", pos), ("neg", neg)):
        found = by_mode[mode]
        assert found["ionization_mode_id"] == mode
        assert set(found["windows"]) == set(group)
        assert found["run_window"]["mu_ppm"] == pytest.approx(
            float(np.median([record["mu_ppm"] for record in group.values()])),
            abs=1e-4,
        )
        assert found["run_window"]["samples"] == len(group)
    # Not the median of the batch's five files, between the two.
    assert (
        by_mode["neg"]["run_window"]["mu_ppm"]
        < -2.0
        < 1.0
        < (by_mode["pos"]["run_window"]["mu_ppm"])
    )


def test_a_short_sample_is_lent_nothing_of_the_other_modes():
    alone = sample(spread(25, 1.0, step=0.03))
    # Two negative files short of 20, each its own ions: no pool, nobody alone.
    short = sample([-2.0] * 3, first=50)
    other = sample([-2.0] * 3, first=60)
    mode_of = {"P": "pos", "N1": "neg", "N2": "neg"}

    by_mode = batch_windows_by_mode({"P": alone, "N1": short, "N2": other}, mode_of)

    assert by_mode["neg"]["no_window"] is True
    assert by_mode["neg"]["windows"] == {} and by_mode["neg"]["run_window"] is None
    assert by_mode["pos"]["windows"]["P"]["source"] == "own"
    # One batch of all three lent the positive file's sigma and centre.
    assert batch_windows({"P": alone, "N1": short, "N2": other})["windows"]["N1"][
        "source"
    ] == ("run")


def test_the_pool_holds_one_modes_anchors_alone():
    # The same 16 ions anchor once in each mode: two samples of the batch,
    # one of each mode.
    a = sample(spread(16, 0.5))
    b = sample(spread(16, -0.5))
    assert batch_windows({"A": a, "B": b})["pool"]["calibrates"] is True

    by_mode = batch_windows_by_mode({"A": a, "B": b}, {"A": "pos", "B": "neg"})

    for found in by_mode.values():
        assert (found["pool"]["calibrates"], found["pool"]["ions"]) == (False, [])
        assert found["no_window"] is True


def test_a_batch_of_one_mode_states_what_the_batch_did():
    samples = {
        "A": sample(spread(16, 0.5)),
        "B": sample(spread(16, -0.5)),
        "C": sample([0.9] * 14),
        "Z": sample(spread(25, 0.2, step=0.03)),
    }
    # Every sample its run recorded none for is left out, a mode of none too.
    by_mode = batch_windows_by_mode(samples, {**dict.fromkeys(samples, "m"), "E": None})
    assert by_mode == {"m": {"ionization_mode_id": "m", **batch_windows(samples)}}


def _anchor(peak_id: str, mode: str, ion: str, formula: str) -> SimpleNamespace:
    return SimpleNamespace(
        batch_peak_id=peak_id,
        consensus_ion_formula=ion,
        consensus_formula=formula,
        consensus_role=None,
        isotopologue_of=None,
        ionization_mode_id=mode,
        ionization_mechanism_id=f"m-{mode}",
        provenance={},
    )


def _two_mode_peaks(pos_mu: float):
    """A negative and a positive batch peak, each read in one file of its
    mode, and the windows per mode with the positive centre at ``pos_mu``."""
    neg_exact, pos_exact = ion_mz("C6H5O-"), ion_mz("C6H7O+")
    anchors = [
        _anchor("bp-neg", "neg", "C6H5O-", "C6H6O"),
        _anchor("bp-pos", "pos", "C6H7O+", "C6H6O"),
    ]
    member_mz = {
        "bp-neg": {"N": neg_exact * (1 - 2.0e-6)},
        "bp-pos": {"P": pos_exact * (1 + 1.0e-6)},
    }
    windows = {
        "neg": {
            "run_window": {"mu_ppm": -2.0, "sigma_ppm": 0.25},
            "windows": {"N": {"mu_ppm": -2.0, "sigma_ppm": 0.25}},
        },
        "pos": {
            "run_window": {"mu_ppm": pos_mu, "sigma_ppm": 0.5},
            "windows": {"P": {"mu_ppm": pos_mu, "sigma_ppm": 0.5}},
        },
    }
    return anchors, member_mz, windows


def test_a_batch_peak_reads_its_own_modes_windows():
    anchors, member_mz, windows = _two_mode_peaks(1.0)
    records = batch_window.peak_records(anchors, member_mz, windows, "run")

    assert (records["bp-neg"]["z"], records["bp-pos"]["z"]) == (0.0, 0.0)
    assert set(records["bp-neg"]["members"]) == {"N"}
    # The positive files' centre moves: the negative peak's z does not.
    anchors, member_mz, windows = _two_mode_peaks(-3.0)
    moved = batch_window.peak_records(anchors, member_mz, windows, "run")
    assert moved["bp-neg"] == records["bp-neg"]
    assert moved["bp-pos"]["z"] == 8.0
    # A mode with no windows: a pooled m/z and no position.
    del windows["neg"]
    bare = batch_window.peak_records(anchors, member_mz, windows, "run")["bp-neg"]
    assert "z" not in bare and bare["members"] == {}


def test_competitors_and_chains_read_each_modes_own_windows():
    anchors, member_mz, windows = _two_mode_peaks(1.0)
    probed, sigmas = {}, {}

    def competitors(peaks, batch, *_):
        probed[peaks[0]["batch_peak_id"]] = batch
        return {}

    def chains(held, records, channels, sigma_ppm):
        sigmas[held[0].batch_peak_id] = sigma_ppm
        return {}

    with (
        patch.object(batch_window, "batch_peak_competitors", side_effect=competitors),
        patch.object(batch_window, "batch_series_records", side_effect=chains),
    ):
        batch_window.peak_records(anchors, member_mz, windows, "run")

    assert probed == {"bp-neg": windows["neg"], "bp-pos": windows["pos"]}
    assert sigmas == {"bp-neg": 0.25, "bp-pos": 0.5}


# --- a batch peak's position -------------------------------------------------------


def test_a_batch_peak_reads_its_pooled_mz_in_the_run_window():
    exact = ion_mz("C6H5O-")
    batch = {
        "run_window": {"mu_ppm": 0.2, "sigma_ppm": 0.25},
        "windows": {
            "A": {"mu_ppm": 0.5, "sigma_ppm": 0.2},
            "B": {"mu_ppm": -0.1, "sigma_ppm": 0.3},
        },
    }
    at = {"A": exact * (1 + 0.9e-6), "B": exact * (1 + 0.5e-6), "C": exact}
    record = peak_window("C6H5O-", at, batch)

    pooled = float(np.median(list(at.values())))
    error = (pooled - exact) / exact * 1e6
    assert record["pooled_mz"] == round(pooled, 6)
    assert record["error_ppm"] == pytest.approx(error, abs=1e-4)
    assert (record["z"], record["inside"]) == (round((error - 0.2) / 0.25, 2), True)
    # Each member in its own sample's window; one with no window has none.
    assert record["members"] == {
        "A": {"z": 2.0, "inside": True},
        "B": {"z": 2.0, "inside": True},
    }
    # No run window, no run position; no ion, no record.
    assert "z" not in peak_window("C6H5O-", at, {"windows": batch["windows"]})
    assert peak_window("not an ion", at, batch) is None
    assert peak_window("C6H5O-", {}, batch) is None


@pytest.mark.parametrize(
    ("ion", "exact"),
    [
        # Adducts of elements the MS2 module's reader does not read, at their
        # composition's mass less one electron.
        ("C6H12O6Na+", 203.0526088),
        ("C6H12O6K+", 219.0265462),
        ("C3H5Ag+", 147.9436736),
        # A radical mark after the sign is read past.
        ("C6H12O6Na+.", 203.0526088),
        # The organic elements keep the MS2 module's masses, an isotope label
        # included.
        ("C6H5O-", ion_mz("C6H5O-")),
        ("C4H10[15N]O4+", ion_mz("C4H10[15N]O4+")),
    ],
)
def test_a_batch_peak_of_any_element_reads_its_exact_mz(ion, exact):
    at = {"A": exact * (1 + 0.3e-6)}
    record = peak_window(
        ion,
        at,
        {
            "run_window": {"mu_ppm": 0.0, "sigma_ppm": 0.2},
            "windows": {"A": {"mu_ppm": 0.0, "sigma_ppm": 0.3}},
        },
    )
    assert record["error_ppm"] == pytest.approx(0.3, abs=1e-3)
    assert (record["z"], record["inside"]) == (1.5, True)
    assert record["members"] == {"A": {"z": 1.0, "inside": True}}


@pytest.mark.parametrize(
    "ion",
    [
        # A label the MS2 module refused is not read as its plain element.
        "C5[13C]H12O6Na+",
        # No sign, no charge; an element nobody knows.
        "C6H12O6Na",
        "C6Xx+",
    ],
)
def test_a_batch_peak_whose_ion_has_no_mass_gets_no_record(ion):
    batch = {"run_window": {"mu_ppm": 0.0, "sigma_ppm": 0.2}, "windows": {}}
    assert peak_window(ion, {"A": 203.05}, batch) is None


def test_a_batch_peaks_record_stands_while_it_reads_its_reading():
    class Anchor:
        consensus_ion_formula = "C6H5O-"
        consensus_formula = "C6H6O"
        ionization_mechanism_id = "m-1"
        provenance = {
            CALIBRATED_WINDOW: {
                "ion_formula": "C6H5O-",
                "formula": "C6H6O",
                "ionization_mechanism_id": "m-1",
                "pooled_mz": 93.0,
            }
        }

    assert standing_calibrated_window_record(Anchor()) is not None
    Anchor.consensus_formula = "C5H2O2"
    assert standing_calibrated_window_record(Anchor()) is None
