"""What the formula search did on a peak it found no formula for.

:func:`finder.assign_compositions` reports such a peak as a ``---`` row. The
row says which of three outcomes it was, under :data:`SEARCH_OUTCOME`:

* :data:`NOT_SEARCHED`: the peak was context for the envelopes and never a
  target of its own, or the search had nothing above its height threshold;
* :data:`NO_FORMULA_IN_WINDOW`: no formula of the opened elements has an ion
  within the mass window of the peak;
* :data:`EVERY_CANDIDATE_REFUSED`: formulas were found, and a test refused
  each of them.

On the last, the row also keeps the closest of the refused candidates, under
:data:`REFUSED_CANDIDATES`: each with its formula, its ion and mechanism, its
mass error, its score where the search scored it, and the test that refused it
(:func:`refused_candidates`). They are refused readings. A caller keeps them as
a record and never as a reading: they own no peak and are nobody's rival.

The tests, in the order they run:

* a heuristic rule (``heuristic_filter.HEURISTIC_RULES``), named after its
  function without the ``rule_`` prefix: ``element_ratio``, ``valence``,
  ``senior``, ``context_ratios``, ``known_chemical_space``, in that order. A
  candidate two rules would refuse is named after the first, the one that
  took it out; a candidate a rule refuses is never scored;
* :data:`REFUSED_BY_REQUIRED_LINES`: the candidate was scored, and its
  envelope lacks a line a reading cannot do without, the ion's own or the one
  its prediction leads with (``list_readings._pattern_is_evidence``).

Design: ``docs/dev/assignment_levels.md``, "Negative records" (MAS-1651).
"""

from __future__ import annotations

from typing import Any, Sequence

import polars as pl

from mascope_tools.composition.heuristic_filter import HEURISTIC_RULES
from mascope_tools.composition.models import HeuristicFilterConfig


#: The column of a ``---`` row that says what the search did on its peak.
SEARCH_OUTCOME = "search_outcome"

#: The column of a ``---`` row that keeps its closest refused candidates.
REFUSED_CANDIDATES = "refused_candidates"

#: The outcomes, a closed list.
NOT_SEARCHED = "not_searched"
NO_FORMULA_IN_WINDOW = "no_formula_in_window"
EVERY_CANDIDATE_REFUSED = "every_candidate_refused"
SEARCH_OUTCOMES = (NOT_SEARCHED, NO_FORMULA_IN_WINDOW, EVERY_CANDIDATE_REFUSED)

#: The test that refuses a scored candidate whose envelope lacks a line a
#: reading cannot do without.
REFUSED_BY_REQUIRED_LINES = "required_lines"

#: How many refused candidates a row keeps, the closest in mass first. Three
#: is enough to see what was nearly read and why it was not; a caller that
#: keeps them on stored rows pays for each.
REFUSED_KEPT = 3

_RULE_PREFIX = "rule_"


def rule_name(rule: Any) -> str:
    """The name a heuristic rule refuses a candidate under: its function's,
    without the ``rule_`` prefix."""
    name = getattr(rule, "__name__", str(rule))
    return name[len(_RULE_PREFIX) :] if name.startswith(_RULE_PREFIX) else name


def heuristic_refusals(
    candidates: Sequence[dict[str, Any]],
    heuristics_config: HeuristicFilterConfig | None = None,
) -> list[str | None]:
    """Which heuristic rule refused each candidate, walked as
    ``heuristic_filter.apply_heuristic_rules`` walks them: the rules in order,
    each over the candidates the earlier ones left.

    Asked after the search, and only of a peak it found no formula for, so a
    peak with a reading costs nothing more.

    :param candidates: The search's compositions for one peak.
    :param heuristics_config: The configuration the search filtered under.
    :return: One entry per candidate, in its order: the rule that refused it
        (:func:`rule_name`), or None where every rule let it through. All
        None where the rules skip the peak, an ionization peak's.
    """
    refused: list[str | None] = [None] * len(candidates)
    if not candidates:
        return refused
    config = heuristics_config or HeuristicFilterConfig()
    frame = pl.DataFrame(list(candidates)).with_row_index("_candidate")
    if "()" in frame.get_column("formula").to_list():
        return refused
    for rule in HEURISTIC_RULES:
        if frame.is_empty():
            break
        mask, _ = rule(frame, heuristics_config=config)
        for index in frame.filter(~mask).get_column("_candidate").to_list():
            refused[index] = rule_name(rule)
        frame = frame.filter(mask)
    return refused


def refused_candidate(candidate: dict[str, Any], refused_by: str) -> dict[str, Any]:
    """The record of one refused candidate: what it read, how close it came,
    its score where it was scored, and the test that refused it."""
    error = candidate.get("composition_error_ppm")
    score = candidate.get("isotopic_pattern_score")
    return {
        "formula": candidate.get("formula"),
        "ion": candidate.get("ion"),
        "mechanism": candidate.get("ionization_mechanism"),
        "mz_error_ppm": None if error is None else round(float(error), 3),
        "score": None if score is None else round(float(score), 4),
        "refused_by": refused_by,
    }


def refused_candidates(
    comp_results: Sequence[dict[str, Any]],
    heuristics_config: HeuristicFilterConfig | None = None,
    scored: Sequence[dict[str, Any]] = (),
    *,
    kept: int = REFUSED_KEPT,
) -> list[dict[str, Any]]:
    """The closest candidates the search refused on one peak.

    Those a heuristic rule refused (:func:`heuristic_refusals`), and those it
    scored and found no required line for: every one of ``scored``, which the
    caller passes only where none of them was evidence. Ordered by the size of
    the mass error, the closest first, at most ``kept`` of them.

    :param comp_results: Every composition the search found for the peak.
    :param heuristics_config: The configuration it filtered under.
    :param scored: The candidates it scored and refused on their lines.
    :param kept: How many to keep.
    :return: The records (:func:`refused_candidate`).
    """
    records = [
        refused_candidate(candidate, rule)
        for candidate, rule in zip(
            comp_results, heuristic_refusals(comp_results, heuristics_config)
        )
        if rule is not None
    ] + [
        refused_candidate(candidate, REFUSED_BY_REQUIRED_LINES) for candidate in scored
    ]
    records.sort(
        key=lambda record: (
            record["mz_error_ppm"] is None,
            abs(record["mz_error_ppm"] or 0.0),
        )
    )
    return records[:kept]


__all__ = [
    "EVERY_CANDIDATE_REFUSED",
    "NOT_SEARCHED",
    "NO_FORMULA_IN_WINDOW",
    "REFUSED_BY_REQUIRED_LINES",
    "REFUSED_CANDIDATES",
    "REFUSED_KEPT",
    "SEARCH_OUTCOME",
    "SEARCH_OUTCOMES",
    "heuristic_refusals",
    "refused_candidate",
    "refused_candidates",
    "rule_name",
]
