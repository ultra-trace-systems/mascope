"""Tell a batch's open views that its ledger changed.

A controller run as a background task declares its reloads in its decorator
(``success_reload``), and ``handle_reloads`` sends them when it returns. A
path that recomputes a batch's peaks anywhere else has nowhere to declare
one: a sample deleted or moved, a sample file deleted, a pin released. It
calls :func:`emit_batch_ledger_reload` once the recompute has finished, so
the batch ledger, the batch assignments chart, the *Assign batch* status and
the sample's lists read again.
"""

from __future__ import annotations

from mascope_backend.api.new.peak_assignments.config import peak_assignment_enabled
from mascope_backend.runtime import runtime
from mascope_backend.socket.records import emit_record_reload


RECORD_TYPE = "peak_assignment"


async def emit_batch_ledger_reload(sample_batch_id: str) -> None:
    """Emit ``peak_assignment_reload`` to the batch's room.

    Skipped where the feature is off, as ``handle_reloads`` skips it: no
    ledger is written there, so nothing listens. The change it reports has
    already committed, so a failed emit is logged and never raised.

    :param sample_batch_id: The batch whose ledger changed; its room.
    """
    if not peak_assignment_enabled():
        return
    try:
        await emit_record_reload(record_type=RECORD_TYPE, room=sample_batch_id)
    except Exception:  # noqa: BLE001 - the change has committed
        runtime.logger.exception(
            f"Failed to emit '{RECORD_TYPE}_reload' to batch '{sample_batch_id}'"
        )


__all__ = ["emit_batch_ledger_reload"]
