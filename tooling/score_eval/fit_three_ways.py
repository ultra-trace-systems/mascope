"""The fit score three ways, from one set of per-line terms (MAS-1888).

The shipped fit score (``heuristic_filter.score_pattern_v2``) reads each
predicted line of an ion to one likelihood and combines them as a geometric
mean weighted by each line's predicted share. The science review of
2027-01-01 (MAS-1828, findings 1 and 2) asked whether two other ways of
combining the same likelihoods separate right formulas from wrong ones better
on Mascope's own sets. This module is the measurement's arithmetic, tooling
only; nothing in the engine calls it.

:func:`line_terms` reads the lines exactly as ``score_pattern_v2`` does, with
the same helpers of ``mascope_tools.composition.line_model`` and
``scan_presence``, and keeps what the scorers need: each line's likelihood,
its share, whether it is absent and detectable, and its expected
signal-to-noise. The three scorers then combine them:

* :func:`score_as_shipped`: the shipped arithmetic, a weighted geometric mean,
  ``exp(sum(w ln L) / sum(w))`` with ``w`` the predicted share of each line
  that counts (a matched line, or an absent one that was detectable, charged
  the fixed ``miss_penalty``). It equals ``score_pattern_v2`` to rounding;
  ``tooling/cli/tests/test_score_eval_fit_three_ways.py`` holds it to that.
* :func:`score_summed`: the same lines, unweighted: the sum of their
  log-likelihoods, reported as ``exp`` of the sum, the joint likelihood, so it
  stays on the 0 to 1 scale the tier and the level read their bands on. Each
  line counts once whatever its share, so a carbon-13 line weighs as much as
  the monoisotopic line.
* :func:`score_censored`: the summed score with the fixed penalty of an absent
  line replaced by a censored likelihood, the chance the line would have been
  under the detection floor: ``Phi(threshold - expected_snr)``, with
  ``expected_snr`` the anchor's signal-to-noise times the line's predicted
  share and ``threshold`` the run's detection threshold
  (``line_model.detect_threshold``). The noise is one unit of signal-to-noise
  by the definition of the ratio, so this is the Tobit likelihood of a
  left-censored reading (Tobin 1958) at the detection limit (Currie 1968).
  Every absent line counts: one far under the floor contributes
  ``ln Phi(...)``, close to zero, so the gate that decides which absent lines
  are evidence is no longer a step. Where the anchor has no usable
  signal-to-noise the expected one is unknown; such a line is read as the
  shipped score reads it, the fixed penalty where its share makes it
  detectable and nothing otherwise.

Every likelihood is clamped at ``LIKELIHOOD_FLOOR`` before its logarithm, as
the shipped score clamps it, so one impossible line cannot take a sum to minus
infinity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from mascope_tools.composition.envelope_tolerance import (
    DEFAULT_TOLERANCE,
    EnvelopeTolerance,
)
from mascope_tools.composition.heuristic_filter import (
    FALLBACK_SIGMA_PPM,
    MASS_SNR_K,
)
from mascope_tools.composition.line_model import (
    DETECT_SNR_K,
    REL_DETECT_NO_SNR,
    height_deviation,
    line_detectable,
)
from mascope_tools.composition.scan_presence import presence_corrected, scan_levels


#: The shipped score's charge for an absent line that should have been seen
#: (``score_pattern_v2``'s ``miss_penalty`` default).
MISS_PENALTY = 0.3

#: The shipped score's clamp on a line's likelihood before its logarithm.
LIKELIHOOD_FLOOR = 1e-6

#: The three scorers, in the order the report prints them.
SCORERS = ("as_shipped", "summed", "censored")


@dataclass(frozen=True)
class LineTerms:
    """One ion's lines, read as the shipped fit score reads them.

    :param likelihood: Per line, the likelihood the shipped score gives it:
        the mass term for the anchor, mass times height for a matched line,
        ``miss_penalty`` for an absent detectable line, NaN for a line the
        shipped score leaves out (absent and not detectable, or with no
        predicted share).
    :param share: Per line, its predicted share of the anchor, zero where the
        prediction is not usable.
    :param absent: Per line, whether no peak was matched to it (never the
        anchor).
    :param expected_snr: Per line, the anchor's signal-to-noise times its
        share; NaN where the anchor has none.
    :param threshold: The detection threshold the absent lines were asked at.
    """

    likelihood: np.ndarray
    share: np.ndarray
    absent: np.ndarray
    expected_snr: np.ndarray
    threshold: float


def line_terms(
    observed_mass_errors_ppm,
    observed_intensities,
    observed_snr,
    predicted_rel,
    *,
    k_detect: float = DETECT_SNR_K,
    miss_penalty: float = MISS_PENALTY,
    sigma_ppm: float | None = None,
    rel_detect_no_snr: float = REL_DETECT_NO_SNR,
    tolerance: EnvelopeTolerance | None = None,
    n_scans=None,
    n_scans_total=None,
) -> LineTerms | None:
    """Read one ion's lines as ``heuristic_filter.score_pattern_v2`` does.

    The arguments are that function's, in its conventions: the anchor first,
    an unmatched line at intensity 0, mass errors already centred. The
    arithmetic is copied from it line for line; the test of this module holds
    :func:`score_as_shipped` of the result equal to it.

    :return: The terms, or None where the shipped score is 0 before reading
        any line: no lines, or an anchor with no intensity or no usable mass
        error.
    """
    if sigma_ppm is None:
        sigma_ppm = FALLBACK_SIGMA_PPM
    tolerance = tolerance or DEFAULT_TOLERANCE
    oi = np.asarray(observed_intensities, float)
    me = np.asarray(observed_mass_errors_ppm, float)
    pr = np.asarray(predicted_rel, float)
    n = pr.size
    snr = (
        np.full(n, np.nan) if observed_snr is None else np.asarray(observed_snr, float)
    )
    if n == 0 or not (oi[0] > 0) or not np.isfinite(me[0]):
        return None
    oi = np.where(np.isfinite(me), oi, 0.0)
    me = np.abs(np.nan_to_num(me, nan=0.0, posinf=0.0, neginf=0.0))
    pr = np.where(np.isfinite(pr) & (pr > 0), pr, 0.0)
    snr_known = np.isfinite(snr) & (snr > 0)
    inv_snr = np.where(snr_known, 1.0 / np.where(snr_known, snr, 1.0), 0.0)
    matched = oi > 0
    sigma_mass = np.hypot(sigma_ppm, MASS_SNR_K * inv_snr)
    mass_L = np.exp(-0.5 * (me / sigma_mass) ** 2)
    levels = scan_levels(snr, n_scans, n_scans_total, n)
    rel_obs, by_presence = presence_corrected(oi / oi[0], levels, np.full(n, levels[0]))
    expected_snr = pr * snr[0] if snr_known[0] else np.full(n, np.nan)
    int_L = np.exp(
        -0.5
        * height_deviation(
            rel_obs,
            pr,
            expected_snr,
            tolerance=tolerance,
            inverse_snr=np.sqrt(inv_snr**2 + inv_snr[0] ** 2),
            by_presence=by_presence,
        )
        ** 2
    )
    threshold = k_detect if tolerance.detect_snr is None else tolerance.detect_snr
    L = np.full(n, np.nan)
    L[0] = mass_L[0]
    m = matched.copy()
    m[0] = False
    L[m] = mass_L[m] * int_L[m]
    absent = ~matched
    absent[0] = False
    detectable = absent & line_detectable(
        pr,
        snr[0] if snr_known[0] else None,
        detect_snr=threshold,
        rel_detect_no_snr=rel_detect_no_snr,
    )
    L[detectable] = miss_penalty
    # A line with no usable share weighs nothing in the shipped mean; the
    # unweighted scorers leave it out too rather than count a line nothing
    # predicted.
    L[pr <= 0] = np.nan
    return LineTerms(
        likelihood=L,
        share=pr,
        absent=absent,
        expected_snr=np.asarray(expected_snr, float),
        threshold=float(threshold),
    )


def _log(values: np.ndarray) -> np.ndarray:
    return np.log(np.maximum(values, LIKELIHOOD_FLOOR))


def score_as_shipped(terms: LineTerms | None) -> float:
    """The shipped fit: each counted line's log-likelihood weighted by its
    predicted share, averaged, exponentiated.

    :param terms: The ion's lines (:func:`line_terms`).
    :return: The score in [0, 1].
    """
    if terms is None:
        return 0.0
    include = ~np.isnan(terms.likelihood)
    w = terms.share * include
    wsum = w.sum()
    if wsum <= 0:
        return 0.0
    L = np.where(include, terms.likelihood, 1.0)
    return float(np.exp((w * _log(L)).sum() / wsum))


def score_summed(terms: LineTerms | None) -> float:
    """The joint likelihood of the lines the shipped score counts, unweighted:
    ``exp`` of the sum of their log-likelihoods.

    :param terms: The ion's lines (:func:`line_terms`).
    :return: The score in [0, 1].
    """
    if terms is None:
        return 0.0
    include = ~np.isnan(terms.likelihood)
    if not include[0]:
        return 0.0
    return float(np.exp(_log(terms.likelihood[include]).sum()))


def censored_absent_likelihood(expected_snr, threshold: float) -> np.ndarray:
    """The chance a line of this expected signal-to-noise reads under the
    detection threshold: ``Phi(threshold - expected_snr)``, the noise being
    one unit of signal-to-noise.

    :param expected_snr: Per line; NaN gives NaN.
    :param threshold: The detection threshold.
    :return: Per line, in [0, 1].
    """
    z = float(threshold) - np.asarray(expected_snr, float)
    erfc = np.vectorize(math.erfc, otypes=[float])
    with np.errstate(invalid="ignore"):
        return np.where(
            np.isfinite(z), 0.5 * erfc(-np.nan_to_num(z) / math.sqrt(2)), np.nan
        )


def score_censored(terms: LineTerms | None) -> float:
    """The summed score with a censored likelihood for every absent line in
    place of the fixed penalty (:func:`censored_absent_likelihood`). An absent
    line with no expected signal-to-noise keeps the shipped reading.

    :param terms: The ion's lines (:func:`line_terms`).
    :return: The score in [0, 1].
    """
    if terms is None:
        return 0.0
    L = terms.likelihood.copy()
    censorable = terms.absent & (terms.share > 0) & np.isfinite(terms.expected_snr)
    L[censorable] = censored_absent_likelihood(
        terms.expected_snr[censorable], terms.threshold
    )
    include = ~np.isnan(L)
    if not include[0]:
        return 0.0
    return float(np.exp(_log(L[include]).sum()))


def three_scores(*args, **kwargs) -> dict[str, float]:
    """The three scores of one ion, from ``score_pattern_v2``'s arguments.

    :return: Scorer name (:data:`SCORERS`) -> score.
    """
    terms = line_terms(*args, **kwargs)
    return {
        "as_shipped": score_as_shipped(terms),
        "summed": score_summed(terms),
        "censored": score_censored(terms),
    }
