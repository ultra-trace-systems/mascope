"""What a batch claim writes on the isotope lines of a member it claims.

A batch claim of a source ion (a library ion the known-species decision
reads present, ``batch_known_species``; a water-ladder rung,
``batch_water_ladder``) rewrites the claimed member's isotope lines as the
ion's, and the in-app rows its sample's claimed row owns, each keeping what
it read before (:data:`ROW_BEFORE_KEY`) so a withdrawal puts it back. A line
a person assigned by hand is kept (MAS-1335, ``hand_lines``).

Split from ``batch_known_species``, which re-exports :data:`ROW_BEFORE_KEY`
and :func:`with_row_before`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Collection, Iterable

from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_REAGENT,
    candidate_index,
    mark_member,
    role_code,
    tier_code,
)
from mascope_backend.api.new.peak_assignments.hand_lines import (
    detach_hand_lines,
    is_hand_line,
)
from mascope_backend.api.new.peak_assignments.row_terms import SOURCE_REAGENT
from mascope_backend.api.new.peak_assignments.tiers import TIER_UNASSIGNED


#: Why a claimed member's isotope line was kept as it was, in the claim's
#: ``rows_kept``: a person assigned it by hand (:func:`claim_lines`).
ROW_KEPT_HAND_LINE = "hand_line"


#: The key under a rewritten row's provenance that keeps what the row read
#: before the batch's claim: its columns as they were, so a withdrawn decision
#: puts the row back (``batch_known_species.restore_row``).
ROW_BEFORE_KEY = "batch_written_before"


def with_row_before(row: Any, values: dict) -> dict:
    """The values that rewrite a row, carrying what the row read before them
    under its provenance (:data:`ROW_BEFORE_KEY`)."""
    before = {key: getattr(row, key, None) for key in values}
    provenance = dict(values.get("provenance") or {})
    provenance[ROW_BEFORE_KEY] = before
    return {**values, "provenance": provenance}


def claim_lines(
    lines: Iterable[tuple[Any, Any]],
    own_row: Any,
    rows: dict[str, Any],
    in_app_runs: Collection[str],
    *,
    stage: str,
    ion_formula: str,
    row_values: Callable[[Any], dict],
) -> tuple[int, int]:
    """Rewrite the isotope lines a claimed member owns in its sample as the
    source ion's, and each in-app row among them that the sample's claimed
    row owns, with ``row_values``.

    A line a person assigned by hand (``hand_lines.is_hand_line``) is kept as
    the person left it, row and member (MAS-1335): the claim overrides the M0
    it was linked under, and such an override detaches a hand line rather
    than undoing the person's choice. Its row loses its owner and keeps its
    formula, as the curation override detaches it, and its member names no
    owner, as a fold of the detached row writes it: a line of its own
    formula, never the monoisotopic ion. A withdrawal of the claim links it
    again (``hand_lines.link_put_back``).

    :param lines: The (member row, anchor) of each line.
    :param own_row: The claimed member's row, None where it has none.
    :param stage: The stage's mark.
    :param ion_formula: The source ion the lines are claimed for.
    :return: How many lines were rewritten, and how many hand lines kept.
    """
    rewritten = kept = 0
    at = datetime.now(timezone.utc).isoformat()
    for line_member, line_anchor in lines:
        line_row = rows.get(line_member.peak_assignment_id or "")
        owned = (
            own_row is not None
            and line_row is not None
            and line_row.peak_assignment_run_id in in_app_runs
            and line_row.owner_peak_assignment_id == own_row.peak_assignment_id
        )
        if line_row is not None and is_hand_line(line_row):
            kept += 1
            if owned:
                detach_hand_lines([line_row], line_row.assigned_formula, at)
                line_member.owner_batch_peak_id = None
            continue
        line_registry = list(line_anchor.candidates or [])
        mark_member(line_member, stage)
        line_member.candidate = candidate_index(
            line_registry, None, ion_formula, None, source=SOURCE_REAGENT
        )
        if line_registry != (line_anchor.candidates or []):
            line_anchor.candidates = line_registry
        line_member.role = role_code(ROLE_REAGENT)
        line_member.tier = tier_code(TIER_UNASSIGNED)
        line_member.fit_score = None
        line_member.p_correct = None
        if owned:
            for key, value in with_row_before(line_row, row_values(line_row)).items():
                setattr(line_row, key, value)
        rewritten += 1
    return rewritten, kept


def kept_by_claim(rows_kept: dict) -> str:
    """What a batch claim's message says of the hand lines it kept: nothing
    where it kept none."""
    count = rows_kept.get(ROW_KEPT_HAND_LINE, 0)
    if not count:
        return ""
    return (
        f" {count} isotope peak{'s' if count != 1 else ''} assigned by hand "
        "kept as assigned, detached from the ion claimed."
    )
