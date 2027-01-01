"""The fit score three ways: the tooling's scorers (MAS-1888).

``tooling/score_eval/fit_three_ways.py`` reads an ion's lines as the shipped
fit score does and combines them three ways. Its "as shipped" scorer must be
the shipped score, or the other two are compared with something else: it is
held equal to ``heuristic_filter.score_pattern_v2`` on random envelopes here,
and to the score the bench's runs stored, on rows sampled from them, in
``test_score_eval_fit_rows.py``. Hermetic.
"""

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.heuristic_filter import score_pattern_v2


SCRIPT = Path(__file__).resolve().parents[2] / "score_eval" / "fit_three_ways.py"


def _load():
    spec = importlib.util.spec_from_file_location("fit_three_ways", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ftw = _load()


def _envelope(rng, n, *, snr=True, scans=False, absent_share=0.3):
    pr = np.concatenate([[1.0], rng.uniform(0.001, 0.6, n - 1)])
    oi = pr * rng.uniform(0.5, 1.6, n) * 1e5
    oi[1:][rng.random(n - 1) < absent_share] = 0.0
    me = rng.normal(0.0, 0.6, n)
    snr_values = oi / 1e5 * rng.uniform(5, 3000) if snr else None
    kwargs = {"sigma_ppm": float(rng.uniform(0.2, 3.0))}
    if scans:
        total = np.full(n, 20.0)
        kwargs["n_scans"] = np.minimum(total, rng.integers(1, 21, n)).astype(float)
        kwargs["n_scans_total"] = total
    return me, oi, snr_values, pr, kwargs


TOLERANCES = [
    None,
    EnvelopeTolerance(floor=0.08, detect_snr=6.0),
    EnvelopeTolerance(floor=0.03, detect_snr=None),
]


@pytest.mark.parametrize("tolerance", TOLERANCES, ids=["default", "fitted", "floor"])
@pytest.mark.parametrize("snr", [True, False], ids=["snr", "no-snr"])
@pytest.mark.parametrize("scans", [False, True], ids=["list", "scans"])
def test_as_shipped_is_the_shipped_score(tolerance, snr, scans):
    rng = np.random.default_rng(1888)
    for _ in range(200):
        me, oi, snr_values, pr, kwargs = _envelope(
            rng, int(rng.integers(1, 9)), snr=snr, scans=scans
        )
        shipped = score_pattern_v2(
            me, oi, snr_values, pr, tolerance=tolerance, **kwargs
        )
        ours = ftw.score_as_shipped(
            ftw.line_terms(me, oi, snr_values, pr, tolerance=tolerance, **kwargs)
        )
        assert ours == pytest.approx(shipped, rel=1e-12, abs=1e-15)


def test_an_anchor_without_intensity_or_mass_error_scores_zero_three_ways():
    for oi, me in (([0.0, 10.0], [0.1, 0.1]), ([10.0, 1.0], [np.nan, 0.1])):
        assert ftw.line_terms(me, oi, None, [1.0, 0.1]) is None
        assert ftw.three_scores(me, oi, None, [1.0, 0.1]) == {
            "as_shipped": 0.0,
            "summed": 0.0,
            "censored": 0.0,
        }


def test_summed_is_the_product_of_the_counted_lines_whatever_their_share():
    # Anchor one width off, a matched 13C line exactly in place, an absent
    # line detectable (charged 0.3), one under the floor (left out).
    terms = ftw.line_terms(
        [0.5, 0.0, 0.0, 0.0],
        [1000.0, 110.0, 0.0, 0.0],
        [1000.0, 110.0, 0.0, 0.0],
        [1.0, 0.11, 0.05, 0.001],
        sigma_ppm=0.5,
    )
    mass = math.exp(-0.5 * (0.5 / math.hypot(0.5, ftw.MASS_SNR_K / 1000)) ** 2)
    assert terms.likelihood[0] == pytest.approx(mass)
    assert terms.likelihood[2] == ftw.MISS_PENALTY
    assert np.isnan(terms.likelihood[3])
    expected = terms.likelihood[0] * terms.likelihood[1] * ftw.MISS_PENALTY
    assert ftw.score_summed(terms) == pytest.approx(expected)
    # Moving weight between the lines moves the shipped mean, not the product.
    heavier = ftw.LineTerms(
        terms.likelihood,
        np.array([1.0, 0.5, 0.5, 0.001]),
        terms.absent,
        terms.expected_snr,
        terms.threshold,
    )
    assert ftw.score_summed(heavier) == pytest.approx(expected)
    assert ftw.score_as_shipped(heavier) != pytest.approx(ftw.score_as_shipped(terms))


def test_a_lone_line_scores_its_mass_term_three_ways():
    # One predicted line only: no isotope evidence either way.
    scores = ftw.three_scores([0.3], [500.0], [10.0], [1.0], sigma_ppm=0.6)
    mass = math.exp(-0.5 * (0.3 / math.hypot(0.6, ftw.MASS_SNR_K / 10)) ** 2)
    assert scores == pytest.approx(
        {"as_shipped": mass, "summed": mass, "censored": mass}
    )


@pytest.mark.parametrize(
    ("base_snr", "expected"),
    [
        (1000.0, ftw.LIKELIHOOD_FLOOR),  # expected S/N 110: surely seen
        (27.27, 0.5),  # expected S/N 3.0, at the threshold: a coin toss
        (5.0, 0.5 * math.erfc(-(3.0 - 0.55) / math.sqrt(2))),  # under the floor
    ],
)
def test_censored_charges_an_absent_line_its_chance_of_going_unseen(base_snr, expected):
    terms = ftw.line_terms(
        [0.0, 0.0], [1000.0, 0.0], [base_snr, 0.0], [1.0, 0.11], sigma_ppm=0.5
    )
    assert terms.threshold == 3.0
    assert ftw.score_censored(terms) == pytest.approx(expected, rel=1e-3)


def test_censored_reads_an_absent_line_under_the_floor_as_almost_no_evidence():
    # Expected S/N 0.2 against a threshold of 3: the shipped score leaves the
    # line out, the censored one charges it about nothing.
    terms = ftw.line_terms(
        [0.0, 0.0], [1000.0, 0.0], [20.0, 0.0], [1.0, 0.01], sigma_ppm=0.5
    )
    assert np.isnan(terms.likelihood[1])
    assert ftw.score_censored(terms) == pytest.approx(0.99744, rel=1e-4)
    assert ftw.score_summed(terms) == 1.0


def test_censored_keeps_the_shipped_penalty_where_the_anchor_has_no_snr():
    # No anchor S/N: nothing to censor against; a share over the no-SNR
    # floor is charged the fixed penalty as shipped, a smaller one nothing.
    args = ([0.0, 0.0, 0.0], [1000.0, 0.0, 0.0], None, [1.0, 0.5, 0.01])
    terms = ftw.line_terms(*args, sigma_ppm=0.5)
    assert ftw.score_censored(terms) == pytest.approx(ftw.MISS_PENALTY)
    assert ftw.score_summed(terms) == pytest.approx(ftw.MISS_PENALTY)


def test_censored_asks_at_the_runs_fitted_threshold():
    tolerance = EnvelopeTolerance(detect_snr=8.0)
    terms = ftw.line_terms(
        [0.0, 0.0],
        [1000.0, 0.0],
        [100.0, 0.0],
        [1.0, 0.08],
        sigma_ppm=0.5,
        tolerance=tolerance,
    )
    assert terms.threshold == 8.0
    assert ftw.score_censored(terms) == pytest.approx(0.5)


def test_a_line_with_no_usable_share_counts_in_no_scorer():
    # The third line has a NaN share: the shipped mean gives it no weight, and
    # the unweighted scorers must not count it either, however badly it fits.
    args = (
        [0.0, 0.0, 5.0],
        [1000.0, 110.0, 50.0],
        [1000.0, 110.0, 50.0],
        [1.0, 0.11, np.nan],
    )
    with_it = ftw.three_scores(*args, sigma_ppm=0.5)
    without = ftw.three_scores(*(a[:2] for a in args), sigma_ppm=0.5)
    assert with_it == pytest.approx(without)
