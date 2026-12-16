"""What the formula search records on a peak it found no formula for
(``search_outcomes``, MAS-1651): one outcome per ``---`` row, and the closest
refused candidates where every candidate was refused."""

import warnings

import pandas as pd

from mascope_tools.composition import finder, search_outcomes
from mascope_tools.composition.finder import assign_compositions
from mascope_tools.composition.heuristic_filter import (
    HEURISTIC_RULES,
    PATTERN_REQUIRED_LINES,
    apply_heuristic_rules,
)
from mascope_tools.composition.models import (
    CompositionSearchConfig,
    HeuristicFilterConfig,
)
from mascope_tools.composition.search_outcomes import (
    EVERY_CANDIDATE_REFUSED,
    NO_FORMULA_IN_WINDOW,
    NOT_SEARCHED,
    REFUSED_BY_REQUIRED_LINES,
    REFUSED_CANDIDATES,
    REFUSED_KEPT,
    SEARCH_OUTCOME,
    heuristic_refusals,
    refused_candidates,
    rule_name,
)


PROTONATED_GLUCOSE_MZ = 181.070664
CONFIG = CompositionSearchConfig(
    ionizations="[M+H]+",
    element_count_ranges="C0-10 H0-20 O0-10",
    mass_range_ppm=5.0,
)
SENIOR = HeuristicFilterConfig(use_senior=True)


def _candidate(formula: str, error: float, **extra) -> dict:
    return {
        "formula": formula,
        "ion": f"{formula}H+",
        "ionization_mechanism": "[M+H]+",
        "neutral_mass": 100.0,
        "composition_error_ppm": error,
        **extra,
    }


def _outcomes(matches: pd.DataFrame) -> dict[float, str]:
    return {
        float(row["mz"]): row[SEARCH_OUTCOME]
        for _, row in matches.iterrows()
        if row["formula"] == "---"
    }


def _pattern(masses):
    return {
        "masses": list(masses),
        "labels": ["M0"] + ["13C"] * (len(masses) - 1),
        "predicted_masses": list(masses),
        "predicted_intensities": [1.0] + [0.3] * (len(masses) - 1),
        "mass_errors_ppm": [0.2] * len(masses),
        "intensity_errors": [0.0] * len(masses),
    }


def test_a_searched_peak_with_no_formula_in_its_window_says_so():
    peaks = pd.DataFrame({"mz": [9999.0], "intensity": [100.0]})

    matches, _ = assign_compositions(peaks, CONFIG)

    assert _outcomes(matches) == {9999.0: NO_FORMULA_IN_WINDOW}
    assert REFUSED_CANDIDATES not in matches or matches[REFUSED_CANDIDATES].isna().all()


def test_a_peak_that_was_not_a_target_was_not_searched():
    peaks = pd.DataFrame({"mz": [9998.0, 9999.0], "intensity": [100.0, 100.0]})

    matches, _ = assign_compositions(peaks, CONFIG, targets=[9999.0])

    assert _outcomes(matches) == {
        9998.0: NOT_SEARCHED,
        9999.0: NO_FORMULA_IN_WINDOW,
    }


def test_nothing_above_the_height_threshold_was_searched():
    peaks = pd.DataFrame({"mz": [PROTONATED_GLUCOSE_MZ], "intensity": [10.0]})
    config = CompositionSearchConfig(
        ionizations="[M+H]+",
        element_count_ranges="C0-10 H0-20 O0-10",
        mass_range_ppm=5.0,
        peak_height_threshold=100.0,
    )

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        matches, _ = assign_compositions(peaks, config)

    assert set(matches[SEARCH_OUTCOME]) == {NOT_SEARCHED}


def test_a_committed_row_carries_no_outcome():
    peaks = pd.DataFrame({"mz": [PROTONATED_GLUCOSE_MZ], "intensity": [1000.0]})

    matches, _ = assign_compositions(peaks, CONFIG)

    committed = matches[matches["formula"] != "---"]
    assert not committed.empty
    # Absent where no peak went without a formula, null beside one that did.
    assert SEARCH_OUTCOME not in committed or committed[SEARCH_OUTCOME].isna().all()


def test_every_candidate_a_rule_refused_is_kept_with_the_rule(monkeypatch):
    # CH6 and C2H8 are over-saturated: no molecular graph holds them, and
    # Senior's rule refuses each before anything scores it.
    monkeypatch.setattr(
        finder,
        "find_compositions",
        lambda target_mz, config, grid=None: [
            _candidate("CH6", -1.5),
            _candidate("C2H8", 0.4),
        ],
    )
    peaks = pd.DataFrame({"mz": [100.0], "intensity": [1000.0]})

    matches, _ = assign_compositions(peaks, CONFIG, SENIOR, targets=[100.0])

    [row] = matches.to_dict("records")
    assert row["formula"] == "---"
    assert row[SEARCH_OUTCOME] == EVERY_CANDIDATE_REFUSED
    assert row[REFUSED_CANDIDATES] == [
        {
            "formula": "C2H8",
            "ion": "C2H8H+",
            "mechanism": "[M+H]+",
            "mz_error_ppm": 0.4,
            "score": None,
            "refused_by": "senior",
        },
        {
            "formula": "CH6",
            "ion": "CH6H+",
            "mechanism": "[M+H]+",
            "mz_error_ppm": -1.5,
            "score": None,
            "refused_by": "senior",
        },
    ]


def test_a_scored_candidate_without_its_required_lines_is_kept_with_its_score(
    monkeypatch,
):
    monkeypatch.setattr(
        finder,
        "find_compositions",
        lambda target_mz, config, grid=None: [_candidate("C2H2", 0.7)],
    )
    monkeypatch.setattr(
        finder,
        "match_isotopic_pattern",
        lambda candidates, peaks, scoring=None: (
            [
                dict(
                    candidates[0],
                    isotopic_pattern_score=0.41,
                    **{PATTERN_REQUIRED_LINES: False},
                )
            ],
            [_pattern([100.0])],
        ),
    )
    peaks = pd.DataFrame({"mz": [100.0], "intensity": [1000.0]})

    matches, _ = assign_compositions(peaks, CONFIG, targets=[100.0])

    [row] = matches.to_dict("records")
    assert row[SEARCH_OUTCOME] == EVERY_CANDIDATE_REFUSED
    [refused] = row[REFUSED_CANDIDATES]
    assert refused["formula"] == "C2H2"
    assert refused["score"] == 0.41
    assert refused["refused_by"] == REFUSED_BY_REQUIRED_LINES


def test_the_closest_refused_candidates_are_kept_first():
    found = [
        _candidate(f"C{n}H{2 * n + 6}", error)
        for n, error in zip(range(1, 7), [3.0, -0.2, 1.1, -2.5, 0.6, 4.0])
    ]

    kept = refused_candidates(found, SENIOR)

    assert len(kept) == REFUSED_KEPT
    assert [record["mz_error_ppm"] for record in kept] == [-0.2, 0.6, 1.1]


def test_the_refusals_name_what_the_rules_filter_out():
    found = [
        _candidate("CH6", 0.1),
        _candidate("C6H12O6", 0.2),
        _candidate("C2H8", 0.3),
    ]

    refusals = heuristic_refusals(found, SENIOR)
    kept, _ = apply_heuristic_rules(found, SENIOR)

    assert refusals == ["senior", None, "senior"]
    assert [candidate["formula"] for candidate in kept] == [
        candidate["formula"]
        for candidate, refused in zip(found, refusals)
        if refused is None
    ]


def test_a_refusal_names_one_of_the_five_rules():
    """The names a refusal can read, which the module's docstring lists and
    the views put in words (MAS-1656): a new rule is one more to name."""
    assert [rule_name(rule) for rule in HEURISTIC_RULES] == [
        "element_ratio",
        "valence",
        "senior",
        "context_ratios",
        "known_chemical_space",
    ]


def test_a_candidate_two_rules_refuse_is_named_after_the_first(monkeypatch):
    import polars as pl

    def rule_first(frame, **kwargs):
        return pl.Series([formula != "C2H8" for formula in frame["formula"]]), []

    def rule_second(frame, **kwargs):
        return pl.Series([formula == "C6H12O6" for formula in frame["formula"]]), []

    monkeypatch.setattr(search_outcomes, "HEURISTIC_RULES", [rule_first, rule_second])
    found = [
        _candidate("C2H8", 0.1),
        _candidate("CH6", 0.2),
        _candidate("C6H12O6", 0.3),
    ]

    assert heuristic_refusals(found) == ["first", "second", None]
