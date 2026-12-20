"""Why a batch peak reads nothing, kept in step with its line link (MAS-1651).

A batch peak states its record (``unexplained.batch_record``) only while it
reads no formula and no role and is no isotope line of another batch peak:
the batch ledger folds a line under its parent by either link
(``batch_stage_records.line_owner_of``), the members' vote or a standing stamp
of "Stamp isotopologues". The consensus states it at every recompute
(:func:`anchor_record`). The stamp also goes on and comes off outside one -
the stamping's write, and a parent's recompute taking its stamps off lines
that need not be in it - so those restate the record of the lines they touch
(:func:`restate`), from the members' reasons as the consensus reads them.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping, Optional

from sqlalchemy import select

from mascope_backend.api.new.peak_assignments.batch_search_records import (
    searched_empty_record_of,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    line_owner_of,
)
from mascope_backend.api.new.peak_assignments.unexplained import (
    UNEXPLAINED,
    batch_record,
    reason_of_code,
    stored_record,
)
from mascope_backend.db import BatchPeakOccurrence


#: How many anchors one statement reads the members of.
_CHUNK = 500


def anchor_record(
    anchor: Any, members: Iterable[Mapping], searched: Optional[Mapping]
) -> Optional[dict]:
    """An anchor's record, or None where it reads a formula or a role, or is
    a line of another batch peak's ion by either link.

    :param anchor: A consensus or a stored batch peak: its formula, its role,
        its ``isotopologue_of`` and its provenance, which holds the stamp.
    :param members: Its members, each with ``unexplained`` (the reason).
    :param searched: Its ``searched_empty`` record, or None.
    """
    if (
        getattr(anchor, "consensus_formula", None)
        or getattr(anchor, "consensus_role", None)
        or line_owner_of(anchor)
    ):
        return None
    return batch_record(members, searched)


def standing_record(anchor: Any) -> Optional[dict]:
    """The record a stored anchor states, as the ledger and the export read
    it: its ``provenance`` record (``unexplained.stored_record``), and only
    while the anchor still reads no formula and no role and is no line of
    another anchor's ion, as :func:`anchor_record` states one.

    :param anchor: A stored batch peak.
    :return: The record (``reason``, ``from``, ``samples``, and where the
        batch search refused every candidate ``refused`` and
        ``refused_candidates``), or None.
    """
    if (
        getattr(anchor, "consensus_formula", None)
        or getattr(anchor, "consensus_role", None)
        or line_owner_of(anchor)
    ):
        return None
    provenance = getattr(anchor, "provenance", None)
    if not isinstance(provenance, Mapping):
        return None
    return stored_record(provenance.get(UNEXPLAINED))


async def restate(session, anchors: Iterable[Any]) -> list[Any]:
    """Restate the record of stored anchors whose stamp went on or came off
    outside a recompute: dropped from a line, put back on one that reads
    nothing again.

    :param anchors: The anchors, their stamps already written.
    :return: The anchors whose provenance changed.
    """
    by_id = {anchor.batch_peak_id: anchor for anchor in anchors}
    ids = sorted(by_id)
    members: dict[str, list[dict]] = defaultdict(list)
    for start in range(0, len(ids), _CHUNK):
        rows = await session.execute(
            select(
                BatchPeakOccurrence.batch_peak_id, BatchPeakOccurrence.unexplained
            ).where(BatchPeakOccurrence.batch_peak_id.in_(ids[start : start + _CHUNK]))
        )
        for batch_peak_id, code in rows.all():
            members[batch_peak_id].append({UNEXPLAINED: reason_of_code(code)})
    changed = []
    for batch_peak_id in ids:
        anchor = by_id[batch_peak_id]
        before = anchor.provenance or {}
        provenance = {key: value for key, value in before.items() if key != UNEXPLAINED}
        record = anchor_record(
            anchor, members[batch_peak_id], searched_empty_record_of(anchor)
        )
        if record is not None:
            provenance[UNEXPLAINED] = record
        if provenance != before:
            anchor.provenance = provenance
            changed.append(anchor)
    return changed


__all__ = ["anchor_record", "restate", "standing_record"]
