"""The score-eval harness fits mass accuracy as the engine does (MAS-1240, #3589).

``tooling/score_eval/score_eval.py`` reads the anchor minimum and the sigma
floor from ``mascope_tools.composition.mass_accuracy`` rather than restating
them, and ``mass_window`` turns a fit into the match window the four scripts
use, with each caller's fallback passed through unwidened. Hermetic: a few
rows of an ``expected/peaks.parquet`` written to a temporary bundle.
"""

import importlib.util
import math
import sys
from pathlib import Path

import pandas as pd
import pytest

from mascope_tools.composition import mass_accuracy
from mascope_tools.composition.heuristic_filter import predict_isotopes


SCRIPT = Path(__file__).resolve().parents[2] / "score_eval" / "score_eval.py"


def _load():
    spec = importlib.util.spec_from_file_location("score_eval", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


se = _load()

ION = "C6H7O+"
THEO = float(predict_isotopes(ION[:-1], 1, None)[0][0])


def _bundle(tmp_path, errors_ppm, filename="sample.raw"):
    """A bundle whose one file has one M0 row per error, at that ppm error."""
    (tmp_path / "expected").mkdir()
    pd.DataFrame(
        {
            "filename": [filename] * len(errors_ppm),
            "target_isotope_formula": [ION] * len(errors_ppm),
            "mz": [THEO * (1 + e * 1e-6) for e in errors_ppm],
        }
    ).to_parquet(tmp_path / "expected" / "peaks.parquet")
    return str(tmp_path)


def _fit(bundle, filename="sample.raw"):
    # fresh caches: the script's defaults are shared across calls
    return se.fit_mass_accuracy(bundle, filename, {}, [None])


def test_the_fit_is_the_librarys(tmp_path):
    errors = [1.0, 1.2, 0.8, 1.1, 0.9, 1.3, 0.7, 1.0, 1.05, 0.95]
    mu, sigma, n = _fit(_bundle(tmp_path, errors))
    lib_mu, lib_sigma = mass_accuracy.fit_mass_accuracy(errors)
    assert n == len(errors)
    assert mu == pytest.approx(lib_mu, abs=1e-6)
    assert sigma == pytest.approx(lib_sigma, abs=1e-6)


def test_the_anchor_minimum_is_read_from_the_library(tmp_path, monkeypatch):
    bundle = _bundle(tmp_path, [0.5] * 10)
    assert _fit(bundle)[1] is not None
    monkeypatch.setattr(mass_accuracy, "MASS_ACCURACY_MIN_ANCHORS", 11)
    monkeypatch.setattr(mass_accuracy, "MASS_OFFSET_MIN_ANCHORS", 11)
    # below the minimum: no width, and the offset reads as uncorrected
    assert _fit(bundle) == (0.0, None, 10)


def test_the_sigma_floor_is_read_from_the_library(tmp_path, monkeypatch):
    bundle = _bundle(tmp_path, [0.5] * 10)
    assert _fit(bundle)[1] == pytest.approx(mass_accuracy.MIN_FITTED_SIGMA_PPM)
    monkeypatch.setattr(mass_accuracy, "MIN_FITTED_SIGMA_PPM", 0.3)
    assert _fit(bundle)[1] == pytest.approx(0.3)


def test_a_non_finite_error_is_left_out_of_the_fit_and_the_count(tmp_path):
    errors = [1.0, 1.2, 0.8, 1.1, 0.9, 1.3, 0.7, 1.0]
    bundle = _bundle(tmp_path, errors + [math.nan])
    mu, sigma, n = _fit(bundle)
    assert n == len(errors)
    assert (mu, sigma) == pytest.approx(mass_accuracy.fit_mass_accuracy(errors))


def test_a_fitted_width_is_widened_and_sets_the_window():
    window, sigma, mu = se.mass_window((0.4, 1.5, 20), 6.0, ("fallback",))
    assert sigma == pytest.approx(mass_accuracy.widen_sigma_ppm(1.5))
    assert window == pytest.approx(6.0 * sigma)
    assert mu == 0.4


def test_the_window_is_at_least_one_ppm():
    window, sigma, _ = se.mass_window((0.0, 0.05, 20), 1.5, ("fallback",))
    assert 1.5 * sigma < 1.0
    assert window == 1.0


def test_no_fitted_width_takes_the_callers_fallback_unwidened():
    fallback = (5.0, 2.0, 0.0)
    assert se.mass_window((0.0, None, 3), 6.0, fallback) == fallback
    assert se.mass_window((0.0, None, 0), 6.0, (5.0, None, 0.0)) == (5.0, None, 0.0)
