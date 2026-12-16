"""The batch's calibrated windows, recorded by its level stage: a fact.

The rules are ``calibrated_window``'s. This reads what each of the batch's
samples recorded of its window (its latest completed in-app run's measurement
model record, else the model a run-less pass kept for it), states the batch's
windows (``calibrated_window.batch_windows``) and records:

- **on the pass**, as the step's outcome: the pooled core, its ions and the
  samples that back each one, its span and whether it calibrates; each
  sample's window, own, lent or the run's, where its width and centre come
  from; the run window; and whether the batch has none;
- **on each batch peak that reads a formula**, under
  ``provenance.calibrated_window`` (``calibrated_window.peak_window``): its
  pooled m/z's position in the run window, and each member's in its sample's
  window, for the reading it was read for. The consensus keeps it while it
  names that reading (``batch_peaks.compute_consensus``).

The level stage runs it before it states the levels (``batch_stages``), the
last stage of a pass, so it reads every sample as the pass left it. Nothing
reads it yet (MAS-1634 will), and it moves no member, tier or level. A sample
whose run predates the record is left out, and counted.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Optional

from sqlalchemy import select

from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    is_monoisotopic,
    mz_from_delta,
)
from mascope_backend.api.new.peak_assignments.batch_runs import touch_ledger
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    CALIBRATED_WINDOW_KEY,
    batch_checks_record_reads,
)
from mascope_backend.api.new.peak_assignments.calibrated_window import (
    CALIBRATED_WINDOW,
    batch_windows,
    peak_window,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    _latest_in_app_run,
    _recorded_sample_model,
)
from mascope_backend.api.new.peak_assignments.row_terms import MEASUREMENT_MODEL_KEY
from mascope_backend.db import BatchPeak, BatchPeakOccurrence, Sample, async_session


async def sample_window_of(sample_item_id: str) -> Optional[dict]:
    """The window a sample's run recorded, where the model the sample is read
    at outside a run was recorded with one: its latest completed in-app run's,
    else the one a run-less pass kept (``model_readers.recorded_measurement``
    reads the model the same way). None where neither holds one."""
    run_id, config = await _latest_in_app_run(sample_item_id)
    if run_id is None:
        config = await _recorded_sample_model(sample_item_id)
    model = (config or {}).get(MEASUREMENT_MODEL_KEY)
    record = model.get(CALIBRATED_WINDOW) if isinstance(model, dict) else None
    return record if isinstance(record, dict) else None


def reads_a_formula(anchor) -> bool:
    """Whether a batch peak's reading is one a level is stated of: a
    monoisotopic reading of a formula no source role accounts for, as the
    batch's level asks (``batch_level.reads_a_formula``)."""
    return (
        is_monoisotopic(anchor)
        and bool(anchor.consensus_formula)
        and not anchor.consensus_role
    )


def peak_records(
    anchors, member_mz: dict[str, dict[str, float]], batch: dict, run_id
) -> dict[str, dict]:
    """Each batch peak's window record (``calibrated_window.peak_window``),
    naming the reading it was read for and the run that read it.

    :param anchors: The batch's peaks.
    :param member_mz: Each peak's members' m/z, by peak and sample id.
    :param batch: The batch's windows.
    :param run_id: The pass's batch run.
    """
    records: dict[str, dict] = {}
    for anchor in anchors:
        if not reads_a_formula(anchor):
            continue
        found = peak_window(
            anchor.consensus_ion_formula,
            member_mz.get(anchor.batch_peak_id, {}),
            batch,
        )
        if found is None:
            continue
        records[anchor.batch_peak_id] = {
            "batch_peak_run_id": run_id,
            "ion_formula": anchor.consensus_ion_formula,
            "formula": anchor.consensus_formula,
            "ionization_mechanism_id": anchor.ionization_mechanism_id,
            **found,
        }
    return records


async def _write_records(sample_batch_id: str, records: dict[str, dict]) -> int:
    """Replace the batch's window records with these, under the fold lock;
    a record an earlier pass left comes off first. A record whose batch peak
    reads another reading by the write (a fold or a curation between the read
    and the write) is left out.

    :return: How many were left out.
    """
    left_out = 0
    async with async_session() as session:
        await _acquire_batch_fold_lock(session, sample_batch_id)
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.sample_batch_id == sample_batch_id
                    )
                )
            )
            .scalars()
            .all()
        )
        for anchor in anchors:
            record = records.get(anchor.batch_peak_id)
            if record is not None and not batch_checks_record_reads(
                record,
                anchor.consensus_ion_formula,
                anchor.consensus_formula,
                anchor.ionization_mechanism_id,
            ):
                record = None
                left_out += 1
            provenance = dict(anchor.provenance or {})
            if record is None:
                if CALIBRATED_WINDOW_KEY not in provenance:
                    continue
                provenance.pop(CALIBRATED_WINDOW_KEY)
            else:
                provenance[CALIBRATED_WINDOW_KEY] = record
            anchor.provenance = provenance
        await touch_ledger(session, sample_batch_id)
        await session.commit()
    return left_out


async def record_batch_windows(
    sample_batch_id: str, batch_peak_run_id: Optional[str] = None
) -> dict:
    """Record the batch's calibrated windows (the module's docstring).

    :return: The step's outcome, whose data is the batch's record.
    """
    async with async_session() as session:
        sample_ids = (
            (
                await session.execute(
                    select(Sample.sample_item_id)
                    .where(Sample.sample_batch_id == sample_batch_id)
                    .order_by(Sample.sample_item_id)
                )
            )
            .scalars()
            .all()
        )
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.sample_batch_id == sample_batch_id
                    )
                )
            )
            .scalars()
            .all()
        )
        occurrences = (
            await session.execute(
                select(
                    BatchPeakOccurrence.batch_peak_id,
                    BatchPeakOccurrence.sample_item_id,
                    BatchPeakOccurrence.mz_delta_ppm,
                )
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(BatchPeak.sample_batch_id == sample_batch_id)
            )
        ).all()
    samples: dict[str, dict] = {}
    for sample_item_id in sample_ids:
        record = await sample_window_of(sample_item_id)
        if record is not None:
            samples[sample_item_id] = record
    batch = batch_windows(samples)
    anchor_mz = {anchor.batch_peak_id: anchor.mz for anchor in anchors}
    member_mz: dict[str, dict[str, float]] = defaultdict(dict)
    for batch_peak_id, sample_item_id, delta in occurrences:
        member_mz[batch_peak_id][sample_item_id] = mz_from_delta(
            anchor_mz[batch_peak_id], delta
        )
    records = peak_records(anchors, member_mz, batch, batch_peak_run_id)
    left_out = await _write_records(sample_batch_id, records)
    data = {
        **batch,
        "samples_unrecorded": len(sample_ids) - len(samples),
        "peaks_recorded": len(records) - left_out,
        "peaks_moved": left_out,
    }
    run = batch["run_window"]
    pool = batch["pool"]
    return {
        "status": "success",
        "message": (
            f"Recorded the calibrated windows of {len(samples)} of "
            f"{len(sample_ids)} samples: {batch['calibrated_alone']} calibrated "
            "alone, "
            + (
                f"the pooled core calibrates on {len(pool['ions'])} ions"
                if pool["calibrates"]
                else "no pooled core"
            )
            + (
                f"; run window {run['mu_ppm']:+.2f} +- {run['sigma_ppm']:.2f} ppm"
                if run
                else "; no window"
            )
            + f", on {data['peaks_recorded']} batch peaks. No level moved."
        ),
        "data": data,
    }


__all__ = [
    "peak_records",
    "reads_a_formula",
    "record_batch_windows",
    "sample_window_of",
]
