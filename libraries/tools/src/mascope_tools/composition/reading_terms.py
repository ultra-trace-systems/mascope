"""The terms of a list reading the formula search is asked about.

Split out of :mod:`finder`: a reading a list proposed for a peak
(:class:`ListReading`), what the search holds against it
(:class:`ReadingRivals`), the result-row keys that carry both, and the
shortlist of a peak's other candidates.
"""

from dataclasses import dataclass


def _other_candidate_formulas(
    comp_results: list[dict], chosen_formula: str | None = None
) -> str:
    """Format a peak's runner-up compositions, never including the chosen one.

    `other_candidates` is the shortlist an inspector shows beside a committed
    assignment, so the composition that WON the peak must not appear in it. It
    cannot be taken positionally: `comp_results` arrives in mass-error order,
    while the winner is whatever survives `apply_heuristic_rules` and then ranks
    first on `match_isotopic_pattern`'s isotope-pattern score - routinely not
    `comp_results[0]`. Dropping index 0 therefore listed the winner as its own
    alternative and hid the mass-closest composition, which is exactly the
    runner-up worth seeing when the isotope pattern demoted it.

    :param comp_results: Every composition found for the peak's mass.
    :param chosen_formula: Formula that won the peak, excluded from the result;
        ``None`` when no candidate survived, where all of them stay open.
    :return: Comma-separated formulas, empty when there are no others.
    """
    return ", ".join(
        result["formula"]
        for result in comp_results
        if result["formula"] != chosen_formula
    )


@dataclass(frozen=True)
class ListReading:
    """A reading a list proposed for a peak, to be measured against the grid.

    :param mz: The peak's m/z.
    :param formula: The list's neutral formula.
    :param ionization_mechanism: The channel it was matched through, in the
        finder's explicit-isotope notation (``"[M+[15N]O3]-"``).
    :param mz_error_ppm: Its mass error, signed as the matcher signs it; it
        orders the reading among the grid's candidates as theirs orders them.
    :param keeps_peak: Whether the reading keeps its peak whatever the grid
        holds, as a compound of the sample's own target library does. Its
        rivals are still counted.
    """

    mz: float
    formula: str
    ionization_mechanism: str
    mz_error_ppm: float | None = None
    keeps_peak: bool = False


@dataclass(frozen=True)
class ReadingRivals:
    """What the formula search holds against one list reading.

    :param density: How many distinct formulas the peak's evidence cannot
        separate from the reading, the reading included: the count
        :func:`arbitration.candidate_density` makes, anchored on it, over the
        reading and the grid's candidates scored together.
    :param rivals: The grid's formulas among those, best evidence first, each
        with its ion, channel, fit and mass error.
    :param fit_score: The reading's own fit, scored with the grid's candidates.
    :param candidates: How many of the grid's candidates for other ions the
        peak's window held once the heuristic rules had been applied.
    :param in_grid: Whether the searched element box holds the reading's own
        formula. Uniqueness is relative to that box: a formula outside it can
        only meet the rivals the box builds.
    :param held_against: Where a search elected on the peak, the rival that
        cleared the list's prior and still did not take it, with why
        (:data:`HELD_BY_LINES` or :data:`HELD_BY_LIBRARY`); None where no rival
        cleared the prior.
    :param fit_tied: The grid's formulas only their plausibility separated
        from the reading (``arbitration.unseparated``, ``by_fit``), named as
        :attr:`rivals` are and counted in no density.
    :param unscored: The window's ions the candidate limit left unscored.
    :param scored: Every formula scored beside the reading but its own ion's,
        as :data:`SCORED_RIVALS` names them: what the run measures into the
        reading's rival set.
    """

    density: int
    rivals: tuple[dict, ...]
    fit_score: float
    candidates: int
    in_grid: bool
    held_against: dict | None = None
    fit_tied: tuple[dict, ...] = ()
    unscored: int = 0
    scored: tuple[dict, ...] = ()


#: A result row that says a list reading kept its peak. The peak belongs to
#: the stage that matched the list; the row only carries what the grid held
#: against the reading, under :data:`KNOWN_RIVALS`.
KNOWN_KEPT = "known_kept"


#: What the grid held against a list reading, as :class:`ReadingRivals`.
KNOWN_RIVALS = "known_rivals"


#: On a rival's monoisotopic row, the list reading it took the peak from.
KNOWN_DISPLACED = "known_displaced"


#: Why a rival that cleared the list's prior did not take the peak: it left
#: lines of the reading's own envelope unexplained.
HELD_BY_LINES = "unexplained_lines"


#: Why a rival that cleared the list's prior did not take the peak: the reading
#: is a compound of the sample's own target library.
HELD_BY_LIBRARY = "target_library"


#: How much more a line may hold than a rival's envelope predicts there, as a
#: share of the prediction, for the rival to explain it: a rival predicting less
#: than half of a line leaves the rest of it to something else.
EXPLAINED_EXCESS = 1.0
