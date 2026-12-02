"""Where a row of a run's frames came from, and the values its rows are read by.

Which peaks the untargeted stage enumerates (:func:`untargeted_targets`);
which rows of a Stage A frame the target library or the reference mirror
contributed (:func:`target_library_rows`, :func:`reference_mirror_mask`); and
whether a committed ledger row was one of theirs, or names a neutral a
reference list holds (:func:`is_target_library_row`,
:func:`is_reference_mirror_row`, :func:`named_by_a_list`). Beside them, the
coercions every stage reads a row's values through: ``_float_or_none``,
``_score_or_none`` and ``_str_or_none``.

Split from ``engine``, which re-exports every name here, so
``from ...engine import named_by_a_list`` keeps working. The lowest of its six
modules: it imports none of the others.
"""

import numpy as np
import pandas as pd

from mascope_backend.api.new.peak_assignments.row_terms import (
    REFERENCE_IDENTITIES_COL,
    SOURCE_DATABASE,
)


def untargeted_targets(
    eligible: pd.DataFrame,
    max_untargeted_peaks: int | None,
    ceiling: int,
) -> tuple[pd.DataFrame, dict]:
    """The peaks the untargeted stage will enumerate, and what it left behind.

    Every unexplained peak is eligible; the cap decides how many of them are
    searched, brightest first. Unset, that is all of them up to the ceiling -
    which exists so "all" cannot mean unbounded work, not because some number of
    peaks is the right number to look at.

    :param eligible: The unassigned peaks above the run's intensity threshold,
        with an ``intensity`` column.
    :param max_untargeted_peaks: The run's cap, or None for every peak.
    :param ceiling: The hard bound a cap may not exceed, and the effective cap
        when the run names none.
    :return: The peaks to search, and a scope dict for the run to record.
    """
    limit = (
        ceiling if max_untargeted_peaks is None else min(max_untargeted_peaks, ceiling)
    )
    targets = eligible.nlargest(limit, "intensity")
    scope = {
        "eligible_peaks": int(len(eligible)),
        "searched_peaks": int(len(targets)),
        "requested_limit": max_untargeted_peaks,
        "ceiling": int(ceiling),
        # True only when peaks were left unsearched, which is the question a
        # reader of the run has: not "was there a bound" but "did it bite".
        "limited": bool(len(targets) < len(eligible)),
        "at_ceiling": bool(max_untargeted_peaks is None and len(eligible) > ceiling),
    }
    return targets, scope


def reference_mirror_mask(match_isotope_df: pd.DataFrame) -> pd.Series:
    """Which rows of a Stage A match frame the reference mirror contributed.

    Told apart by what only a mirror row carries, a non-empty
    ``reference_identities`` list; the target library's rows carry none.

    :param match_isotope_df: A Stage A match frame.
    :return: A boolean mask on the frame's index, all False for a frame with no
        reference column.
    """
    if REFERENCE_IDENTITIES_COL not in match_isotope_df.columns:
        return pd.Series(False, index=match_isotope_df.index, dtype=bool)
    return (
        match_isotope_df[REFERENCE_IDENTITIES_COL]
        .apply(lambda value: isinstance(value, list) and bool(value))
        .astype(bool)
    )


def target_library_rows(match_isotope_df: pd.DataFrame) -> pd.DataFrame:
    """The rows of a Stage A match frame that the target library contributed.

    These are what a sample's mass accuracy is fitted from. A loaded reference
    mirror sits in the same frame, and its lines do not measure the instrument.
    A mirror is matched against every sample, so most of its pairings are lines
    the match window happened to reach rather than compounds the sample holds.
    An Orbitrap's window is too narrow for that to show. A TOF's is wide enough
    for such pairings to scatter across all of it, and then they set the width.
    Measured on the gate's three TOF sets with the default seed loaded, the
    mirror's lines were over 90% of the anchors, and the fitted width went from
    3.0, 5.1 and 2.6 ppm to 8.2, 8.2 and 6.5. Fitting over only the lines that
    won their peak still gave 7.9, 7.5 and 6.9, because a chance line seldom
    has a rival for its peak.

    The target library's own lines do not move when a mirror is loaded beside
    them, because the matcher pairs each ion on its own. A sample whose library
    matches too few of them to fit a width falls back to the instrument class's,
    as it does with no mirror loaded.

    :param match_isotope_df: A Stage A match frame.
    :return: The frame without the reference mirror's rows.
    """
    return match_isotope_df[~reference_mirror_mask(match_isotope_df)]


def is_target_library_row(assignment: dict) -> bool:
    """Whether a ledger row was committed for a compound of the target library.

    The inversion keeps a target winner's ``target_compound_id`` and writes a
    reference mirror's winner without one, with its identities in provenance
    instead. On a ledger row the compound id is therefore what tells the two
    Stage A sources apart.

    :param assignment: A ledger row as the engine builds it.
    :return: True for a Stage A row of the target library, False for a
        reference mirror's row and for every row another pass wrote.
    """
    return assignment.get("source") == SOURCE_DATABASE and bool(
        assignment.get("target_compound_id")
    )


def named_by_a_list(assignment: dict) -> bool:
    """Whether a reference list names a ledger row's neutral, which Stage A writes into
    its provenance whatever won the peak (``reference_identities``): a list's name, not
    the library's, spares the row its composition caps (``formula_shape.exempt``)."""
    identities = (assignment.get("provenance") or {}).get(REFERENCE_IDENTITIES_COL)
    return isinstance(identities, list) and bool(identities)


def is_reference_mirror_row(assignment: dict) -> bool:
    """Whether a ledger row was committed for a reference mirror's formula.

    The other Stage A source, told apart from the target library by the compound
    id only a target winner keeps (:func:`is_target_library_row`).

    :param assignment: A ledger row as the engine builds it.
    :return: True for a Stage A row with no target compound, False for a target
        library row and for every row another pass wrote.
    """
    return assignment.get("source") == SOURCE_DATABASE and not is_target_library_row(
        assignment
    )


def _float_or_none(value) -> float | None:
    """Coerce to float, mapping NaN/None/missing to None."""
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if np.isfinite(value) else None


def _score_or_none(value) -> float | None:
    """Coerce a match score to float within [0, 1], or None."""
    score = _float_or_none(value)
    if score is None:
        return None
    return min(1.0, max(0.0, score))


def _str_or_none(value) -> str | None:
    """Coerce to str, mapping NaN/None to None."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    return str(value)
