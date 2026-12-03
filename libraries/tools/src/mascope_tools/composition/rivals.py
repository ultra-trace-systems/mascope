"""What a committed reading's peak held against it, as the search hands it on.

The formula search ranks a peak's candidates at its own scale and commits one.
Beside the row it hands on every other formula it scored for the peak
(:data:`SCORED_RIVALS`), whatever its ranking made of them, which the run
measures again at its model as the row's rival set (``rival_set`` in the
backend). How many of them its ranking could not separate from the committed
one is the search's own count (``arbitration.CANDIDATE_DENSITY``), which
chooses none of the set's members (MAS-1396).
"""

from __future__ import annotations

from mascope_tools.composition import utils
from mascope_tools.composition.arbitration import CANDIDATE_DENSITY, unseparated


#: On a committed reading's monoisotopic row, every other formula its peak's
#: candidates scored, but those of its own ion, each with the ion and channel
#: that read it best: what the run measures again at its model.
SCORED_RIVALS = "scored_rivals"


def committed_rivals(candidates: list[dict], committed: dict) -> dict:
    """What a committed reading's peak held against it.

    The count :func:`arbitration.candidate_density` makes, anchored on the
    committed formula, at the scale the search ranks at; and every other
    formula the peak scored, so the run can measure them at its model beside
    the row (:func:`scored_rivals`). Here the search ranks; the run records
    the rival set it measures (``rival_set`` in the backend).

    :param candidates: The peak's scored candidates.
    :param committed: The reading the row commits.
    :return: ``{CANDIDATE_DENSITY: n, SCORED_RIVALS: [...]}``.
    """
    counted = unseparated(
        [
            {"formula": formula, "fit_score": c.get("isotopic_pattern_score")}
            for formula, c in _best_by_formula(candidates).items()
        ],
        around=committed["formula"],
    )
    return {
        CANDIDATE_DENSITY: len(counted),
        SCORED_RIVALS: list(
            scored_rivals(candidates, committed["formula"], committed.get("ion"))
        ),
    }


def scored_rivals(candidates: list, own_formula: str, own_ion) -> tuple[dict, ...]:
    """Every formula scored for a reading's peak but its own and its own ion's,
    each by the reading that scored it best (:data:`SCORED_RIVALS`). A reading
    of the same ion is the same hypothesis split another way, no rival, as the
    run's rival set reads it."""
    ion = utils.ion_identity(own_ion)
    return tuple(
        {
            "formula": formula,
            "ion": candidate.get("ion"),
            "ionization_mechanism": candidate.get("ionization_mechanism"),
        }
        for formula, candidate in _best_by_formula(candidates).items()
        if formula != own_formula and utils.ion_identity(candidate.get("ion")) != ion
    )


def _best_by_formula(candidates: list) -> dict[str, dict]:
    """Each formula's best-fitting reading among a peak's scored candidates."""
    best: dict[str, dict] = {}
    for candidate in candidates:
        formula = str(candidate.get("formula"))
        fit = float(candidate.get("isotopic_pattern_score") or 0.0)
        if fit > float(best.get(formula, {}).get("isotopic_pattern_score") or -1.0):
            best[formula] = candidate
    return best
