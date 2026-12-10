"""What a batch's ledger does when samples are deleted.

A member (``BatchPeakOccurrence``) goes with its sample item by cascade, and
the batch peak it sat on does not: left alone, that keeps counting the sample
and stands on its vote, and one that lost every member stays as a row with
none. A fold recomputes only the batch peaks its own sample touches, and a
rebuild of the ledger puts it right only when one is asked for. So whatever
deletes sample items calls both halves of this: :func:`read_members_going` in
the delete's transaction, before it deletes, and :func:`settle_batch_peaks`
once that has committed.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import ColumnElement, select, union

from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    recompute_batch_consensus,
)
from mascope_backend.api.new.peak_assignments.batch_reload import (
    emit_batch_ledger_reload,
)
from mascope_backend.db import BatchPeak, BatchPeakOccurrence, SampleItem
from mascope_backend.runtime import runtime


async def read_members_going(
    session, *conditions: ColumnElement[bool]
) -> dict[str, set[str]]:
    """The batch peaks that lose members when the sample items go, by batch.

    Takes the fold lock of every batch involved first, in sorted order so two
    deletes cannot deadlock, and holds them until the caller's transaction
    ends. A fold of one of those batches then lands either before the read,
    which sees its members, or after the delete.

    The batches are the items' own, where a fold would write, and those of the
    batch peaks their members sit on: an item edited into another batch keeps
    its members in the batch they were folded into.

    The caller deletes and commits on ``session``, and opens no other session
    until it has: the lock is held with its connection, as in a fold.

    :param session: The session of the transaction that deletes the items.
    :param conditions: The conditions on ``SampleItem`` that select the items
        about to be deleted.
    :return: Batch id -> the batch peaks to hand :func:`settle_batch_peaks`.
    """
    going = select(SampleItem.sample_item_id).where(*conditions)
    members = (
        select(BatchPeak.sample_batch_id, BatchPeak.batch_peak_id)
        .join(
            BatchPeakOccurrence,
            BatchPeakOccurrence.batch_peak_id == BatchPeak.batch_peak_id,
        )
        .where(BatchPeakOccurrence.sample_item_id.in_(going))
        .distinct()
    )
    batches = union(
        select(SampleItem.sample_batch_id).where(*conditions),
        members.with_only_columns(BatchPeak.sample_batch_id),
    )
    for sample_batch_id in sorted((await session.execute(batches)).scalars()):
        await _acquire_batch_fold_lock(session, sample_batch_id)

    going_by_batch: dict[str, set[str]] = defaultdict(set)
    for sample_batch_id, batch_peak_id in (await session.execute(members)).all():
        going_by_batch[sample_batch_id].add(batch_peak_id)
    return dict(going_by_batch)


async def settle_batch_peaks(batch_peaks: dict[str, set[str]]) -> None:
    """Recompute the batch peaks a committed delete took members from.

    One left with no members is deleted (``recompute_batch_consensus``). No
    batch stage runs and none is marked stale beyond the recompute's own
    marks: the batch's status already counts the removed samples. Each batch
    recomputed tells its open views to read again
    (:func:`emit_batch_ledger_reload`); one whose recompute failed does not.

    The delete has committed, so a recompute that fails does not fail it: the
    other batches are still recomputed. Each batch not recomputed, after a
    failure or a cancellation, is logged, with the repair: a rebuild of the
    batch's ledger (*Re-assign from scratch*, or a pass that folds first)
    recomputes every batch peak miscounted.

    :param batch_peaks: What :func:`read_members_going` read before the delete.
    """
    unsettled: dict[str, object] = dict.fromkeys(sorted(batch_peaks), "interrupted")
    try:
        for sample_batch_id in list(unsettled):
            try:
                await recompute_batch_consensus(
                    sample_batch_id, batch_peaks[sample_batch_id]
                )
                del unsettled[sample_batch_id]
            except Exception as exc:  # noqa: BLE001 - the delete stands
                unsettled[sample_batch_id] = repr(exc)
                continue
            await emit_batch_ledger_reload(sample_batch_id)
    finally:
        for sample_batch_id, reason in unsettled.items():
            runtime.logger.warning(
                "Samples were deleted, but the recompute after it did not "
                f"finish for batch '{sample_batch_id}' ({reason}): its batch "
                "peaks still count the removed samples until the batch's ledger "
                "is rebuilt (Re-assign from scratch), which repairs them."
            )
