"""A batch member's identification level: the one place that decides it.

The sample's own run states it where one reads the peak: the run's row the
member was folded from. Otherwise it is the level on the member row, which the
batch stated and no run did (MAS-1353): the ingest fold as it judged the
sample's peaks, or a pass of the batch stages as it judged the sample again
(``batch_rejudge``). A sample with no run of its own has no row to keep it on.

Every level says which it is (:class:`StatedLevel`'s ``source``), and one the
batch stated says so in its evidence line too: what judged the peak, and the
decision the member's mark names. That clause is written on read from codes,
so a member stores only the level and its two lines, and an isotope line only
the level.

The level is about the reading the member carries, so whatever rewrites the
member takes it off (``batch_peaks.mark_member``) until it is judged again. It
is shown and filtered by, and nothing weighs it: no tier, no consensus vote or
share, and not the batch peak's own level (``batch_level``), which reads the
members' runs alone.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from sqlalchemy import (
    ARRAY,
    String,
    and_,
    any_,
    bindparam,
    case,
    func,
    or_,
    select,
    text,
)

from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_ISO_CHILD,
    batch_mark_of,
    resolve_candidate,
    role_name,
)
from mascope_backend.api.new.peak_assignments.confidence_served import (
    serves_p_correct,
)
from mascope_backend.api.new.peak_assignments.identification_level import (
    IDENTIFICATION_LEVEL,
    is_stated,
    level_lines,
)
from mascope_backend.api.new.peak_assignments.level_codes import LEVEL_FIELDS
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    PeakAssignment,
    PeakAssignmentRun,
)


#: A member stores its level as a ``smallint``. A code, once written, means one
#: level for good, so a level added to the scale takes a new one.
LEVEL_CODES: dict[str, int] = {
    "1": 1,
    "2a": 2,
    "2b": 3,
    "3a": 4,
    "3b": 5,
    "3c": 6,
    "3d": 7,
    "4a": 8,
    "4b": 9,
    "5a": 10,
    "5b": 11,
    # Peaky's scale (MAS-1634): its two codes Mascope lacked, and its buckets.
    "2c": 12,
    "4c": 13,
    "reagent": 14,
    "NA": 15,
}
LEVEL_NAMES: dict[int, str] = {code: level for level, code in LEVEL_CODES.items()}

#: What stated a member's level, as it is stored.
BY_FOLD = "fold"
BY_PASS = "pass"
BY_CODES: dict[str, int] = {BY_FOLD: 1, BY_PASS: 2}

#: Whose level it is: a run of the sample's, or the batch's.
SOURCE_RUN = "run"
SOURCE_BATCH = "batch"

#: What an isotope line's evidence says, whose own lines are its main peak's.
LINE_EVIDENCE = "an isotope line: it holds its main peak's level"

_FOLD_CLAUSE = (
    "stated by the batch as it folded this sample's peaks, not by a run of the sample"
)
_PASS_CLAUSE = (
    "stated by a pass of the batch, not by a run of the sample: it judged every "
    "reading the batch holds in this sample together, with the batch's series records"
)


@dataclass(frozen=True)
class StatedLevel:
    """What is stated of a member.

    :ivar formula: The formula the level is about.
    :ivar level: The level, or None where none is stated.
    :ivar evidence: The line naming what earned it.
    :ivar lift: What would raise it.
    :ivar source: :data:`SOURCE_RUN` or :data:`SOURCE_BATCH`.
    """

    formula: Optional[str]
    level: Optional[str]
    evidence: Optional[str]
    lift: Optional[str]
    source: str


def member_level(
    member: Any, formula: Optional[str], run_row: Any = None
) -> StatedLevel:
    """What is stated of a member, its sample's run first (module docstring).

    :param member: The ``BatchPeakOccurrence``.
    :param formula: The formula the member carries in its anchor's registry.
    :param run_row: The run row it was folded from, where it still exists:
        ``assigned_formula``, ``level`` and ``level_block``
        (:data:`RUN_COLUMNS`).
    """
    if run_row is not None:
        stated = is_stated(run_row.level)
        lines = level_lines({IDENTIFICATION_LEVEL: run_row.level_block})
        return StatedLevel(
            formula=run_row.assigned_formula,
            level=run_row.level if stated else None,
            evidence=lines["level_evidence"] if stated else None,
            lift=lines["level_lift"] if stated else None,
            source=SOURCE_RUN,
        )
    level = LEVEL_NAMES.get(getattr(member, "level", None))
    return StatedLevel(
        formula=formula,
        level=level,
        evidence=_batch_evidence(member) if level else None,
        lift=member.level_lift if level else None,
        source=SOURCE_BATCH,
    )


def _batch_evidence(member: Any) -> str:
    """A batch-stated level's evidence line, with what stated it and the
    batch decision the member's mark names."""
    if role_name(member.role) == ROLE_ISO_CHILD:
        own = LINE_EVIDENCE
    else:
        own = member.level_evidence
    by_pass = member.level_by == BY_CODES[BY_PASS]
    clauses = [own, _PASS_CLAUSE if by_pass else _FOLD_CLAUSE]
    mark = batch_mark_of(member)
    if by_pass and mark is not None:
        version = mark.get("version")
        clauses.append(
            f"the reading is the batch's {mark['stage']} decision"
            + (f", version {version}" if version is not None else "")
        )
    return "; ".join(clause for clause in clauses if clause)


def level_fields_of(row: dict, by: str) -> dict:
    """What a member keeps of a judged row's level: :data:`LEVEL_FIELDS`, each
    None where the row states none. An isotope line keeps no lines.

    :param row: The judged row's ``role`` and ``provenance``.
    :param by: :data:`BY_FOLD` or :data:`BY_PASS`.
    """
    block = (row.get("provenance") or {}).get(IDENTIFICATION_LEVEL)
    code = LEVEL_CODES.get(block.get("level")) if isinstance(block, dict) else None
    if code is None:
        return dict.fromkeys(LEVEL_FIELDS)
    line = row.get("role") == ROLE_ISO_CHILD
    return {
        "level": code,
        "level_by": BY_CODES[by],
        "level_evidence": None if line else block.get("evidence"),
        "level_lift": None if line else block.get("lift"),
    }


# --- reads ------------------------------------------------------------------------

#: What :func:`member_level` reads of a run's row: never its whole provenance.
RUN_COLUMNS = (
    PeakAssignment.peak_assignment_id,
    PeakAssignment.assigned_formula,
    PeakAssignment.level,
    PeakAssignment.provenance[IDENTIFICATION_LEVEL].label("level_block"),
)

#: What :func:`member_p_correct` reads of a run's row beside
#: :data:`RUN_COLUMNS`: the curve the row's ``p_correct`` was read off, as
#: :func:`~mascope_backend.api.new.peak_assignments.confidence_served._row_calibration`
#: resolves it - the row's own pair where it carries one, else its run's.
CURVE_COLUMNS = (
    PeakAssignment.provenance["calibrated"].label("row_calibrated"),
    PeakAssignment.provenance["calibration"].label("row_calibration"),
    select(PeakAssignmentRun.confidence_calibration)
    .where(
        PeakAssignmentRun.peak_assignment_run_id
        == PeakAssignment.peak_assignment_run_id
    )
    .scalar_subquery()
    .label("run_calibration"),
)


def member_p_correct(member: Any, run_row: Any = None) -> Optional[float]:
    """A member's ``p_correct`` as a read serves it.

    The member copies the value of the run row it was folded from; it is
    served off that row's curve (:func:`serves_p_correct`), so a batch read
    and the sample's own ledger say the same of one peak. A member with no run
    row behind it any more has no curve to answer for its value and serves
    None.

    :param member: The ``BatchPeakOccurrence``.
    :param run_row: The run row it was folded from, with
        :data:`CURVE_COLUMNS` (a row without them has no curve), or None.
    """
    value = getattr(member, "p_correct", None)
    if value is None or run_row is None:
        return None
    own = getattr(run_row, "row_calibration", None)
    if own is not None or getattr(run_row, "row_calibrated", None) is not None:
        curve = own
    else:
        curve = getattr(run_row, "run_calibration", None)
    return value if serves_p_correct(curve) else None


async def run_rows_of(session, members: Iterable[Any]) -> dict[str, Any]:
    """The run rows behind the members that have one, by id, as
    :func:`member_level` and :func:`member_p_correct` read them."""
    ids = sorted({m.peak_assignment_id for m in members if m.peak_assignment_id})
    if not ids:
        return {}
    rows = await session.execute(
        select(*RUN_COLUMNS, *CURVE_COLUMNS).where(
            PeakAssignment.peak_assignment_id
            == any_(bindparam("run_row_ids", ids, type_=ARRAY(String)))
        )
    )
    return {row.peak_assignment_id: row for row in rows}


def _member_formula():
    """SQL for the formula a member carries in its anchor's registry."""
    return BatchPeak.candidates[BatchPeakOccurrence.candidate]["formula"].as_string()


def states_level(level: str):
    """SQL for :func:`member_level` stating ``level`` of the formula the member
    carries, on a query that joins ``BatchPeak``."""
    return or_(
        and_(
            BatchPeakOccurrence.peak_assignment_id.is_(None),
            BatchPeakOccurrence.level == LEVEL_CODES.get(level, -1),
        ),
        select(PeakAssignment.peak_assignment_id)
        .where(
            PeakAssignment.peak_assignment_id == BatchPeakOccurrence.peak_assignment_id,
            PeakAssignment.level == level,
            PeakAssignment.assigned_formula == _member_formula(),
        )
        .exists(),
    )


async def count_member_levels(
    session, anchors: Iterable[Any]
) -> dict[str, dict[str, int]]:
    """How many members of each batch peak state each level of its consensus
    formula: :func:`member_level`, counted in SQL.

    One grouped read over the served anchors' members, on the level columns
    rather than the rows' provenance: a ledger filtered to a few anchors reads
    only theirs, not the whole batch's occurrence table. The ids go as one
    array parameter, so a ledger of any size stays one statement, planned for
    that array.

    A member with no run behind it names its formula by its index into its
    anchor's registry, so it is grouped by that index and the formula resolved
    once per group: read in SQL, the registry is parsed once per member, three
    times the read's cost on a 144,160-member ledger.

    :param anchors: The batch peaks, each with its ``candidates`` and
        ``consensus_formula``.
    :return: Batch peak id -> level -> members.
    """
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    by_id = {anchor.batch_peak_id: anchor for anchor in anchors}
    if not by_id:
        return counts
    # The member's own fields only where no run's row stands behind it.
    no_run = BatchPeakOccurrence.peak_assignment_id.is_(None)
    code = case((no_run, BatchPeakOccurrence.level))
    candidate = case((no_run, BatchPeakOccurrence.candidate))
    query = (
        select(
            BatchPeakOccurrence.batch_peak_id,
            PeakAssignment.level,
            code,
            candidate,
            func.count(),
        )
        .join(BatchPeak, BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id)
        .outerjoin(
            PeakAssignment,
            PeakAssignment.peak_assignment_id == BatchPeakOccurrence.peak_assignment_id,
        )
        .where(
            # On the anchor, not its members: the planner then reads a
            # large ledger's members as the whole batch's, in one pass.
            BatchPeak.batch_peak_id
            == any_(bindparam("served", list(by_id), type_=ARRAY(String))),
            or_(
                and_(
                    PeakAssignment.level.is_not(None),
                    PeakAssignment.assigned_formula == BatchPeak.consensus_formula,
                ),
                code.is_not(None),
            ),
        )
        .group_by(
            BatchPeakOccurrence.batch_peak_id, PeakAssignment.level, code, candidate
        )
    )
    # A plan for the ids at hand: from the sixth call on a connection
    # Postgres may reuse a generic plan, which cannot see how many ids the
    # array holds and walks a ledger of most of a large batch member by
    # member, twice as slow as the plan this array gets.
    await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
    rows = (await session.execute(query)).all()
    await session.execute(text("SET LOCAL plan_cache_mode = DEFAULT"))
    for batch_peak_id, run_level, member_code, index, count in rows:
        level = run_level
        if level is None:
            anchor = by_id[batch_peak_id]
            formula = resolve_candidate(anchor.candidates, index).get("formula")
            if formula is None or formula != anchor.consensus_formula:
                continue
            level = LEVEL_NAMES.get(member_code)
        if is_stated(level):
            found = counts[batch_peak_id]
            found[level] = found.get(level, 0) + int(count)
    return counts


__all__ = [
    "BY_FOLD",
    "BY_PASS",
    "CURVE_COLUMNS",
    "LEVEL_CODES",
    "RUN_COLUMNS",
    "SOURCE_BATCH",
    "SOURCE_RUN",
    "StatedLevel",
    "count_member_levels",
    "level_fields_of",
    "member_level",
    "member_p_correct",
    "run_rows_of",
    "states_level",
]
