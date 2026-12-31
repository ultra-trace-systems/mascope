"""The batch's calibrated windows, recorded by its level stage: a fact.

The rules are ``calibrated_window``'s. This reads what each of the batch's
samples recorded of its window (its latest completed in-app run's measurement
model record, else the model a run-less pass kept for it), states the batch's
windows per ionization mode, each over that mode's samples alone
(``calibrated_window.batch_windows_by_mode``: an analysis batch holds both
polarities, and its batch peaks are kept apart per mode), and records:

- **on the pass**, as the step's outcome: per mode, with the mode's id, the
  pooled core, its ions and the samples that back each one, its span and
  whether it calibrates; each sample's window, own, lent or the run's, where
  its width and centre come from; the run window; whether the mode has none;
  and the series facts' counts;
- **on each batch peak that reads a formula**, under
  ``provenance.calibrated_window`` (``calibrated_window.peak_window``): its
  pooled m/z's position in its own mode's run window, and each member's in
  its sample's window, for the reading it was read for; and under ``competitors`` in it,
  every ion of its ionization mode's level space in those windows
  (``level_competitors.batch_peak_competitors``), the mode's families read
  off its samples' level-space records (``level_competitors.
  batch_level_spaces``), with its members' alternatives, curated ions and
  isotope lines; and under ``series_chains`` in it, its CH2 and CF2
  homologue chains on its own adduct, their anchors, and the series test of
  those competitors (``series_facts``). The consensus keeps it while it names
  that reading (``batch_peaks.compute_consensus``).

The level stage runs it before it states the levels (``batch_stages``), the
last stage of a pass, so it reads every sample as the pass left it. Nothing
reads it yet (MAS-1634 will), and it moves no member, tier or level. A sample
whose run predates the record is left out, and counted.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Optional

from sqlalchemy import select

from mascope_backend.api.new.cheminfo.utils import to_explicit_isotope_format
from mascope_backend.api.new.ionization.modes.versions import root_ids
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
    K_SIGMA,
    batch_windows_by_mode,
    peak_window,
)
from mascope_backend.api.new.peak_assignments.level_competitors import (
    BATCH_COMPETITORS,
    batch_level_spaces,
    batch_peak_competitors,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    _latest_in_app_run,
    _recorded_sample_model,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    COMPETITORS,
    PEAK_FACTS,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    LEVEL_SPACE_KEY,
    MEASUREMENT_MODEL_KEY,
)
from mascope_backend.api.new.peak_assignments.series_facts import (
    SERIES_CHAINS,
    batch_series_records,
    series_summary,
)
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMechanism,
    PeakAssignment,
    Sample,
    async_session,
)


#: The key the pass's record holds its window sets under, one per ionization
#: mode (:func:`record_batch_windows`).
BATCH_WINDOWS = "window_sets"


async def sample_records_of(
    sample_item_id: str,
) -> tuple[Optional[dict], Optional[dict]]:
    """The window and the level space a sample's run recorded: its latest
    completed in-app run's, else what a run-less pass kept for it
    (``model_readers.recorded_measurement`` reads the model the same way).
    None for each it holds none of."""
    run_id, config = await _latest_in_app_run(sample_item_id)
    if run_id is None:
        config = await _recorded_sample_model(sample_item_id)
    model = (config or {}).get(MEASUREMENT_MODEL_KEY)
    record = model.get(CALIBRATED_WINDOW) if isinstance(model, dict) else None
    space = (config or {}).get(LEVEL_SPACE_KEY)
    return (
        record if isinstance(record, dict) else None,
        space if isinstance(space, dict) else None,
    )


async def sample_window_of(sample_item_id: str) -> Optional[dict]:
    """The window a sample's run recorded (:func:`sample_records_of`), or
    None."""
    return (await sample_records_of(sample_item_id))[0]


async def member_competitors(peak_assignment_ids: set[str]) -> dict[str, list]:
    """What each member's row's competitors record lets its batch peak take
    (its ``joins``: alternatives, curated ions, isotope lines), by the row's
    id; a row with none is left out. The rest of the record stays on the row:
    a batch's members are many, and its own probes find the rest."""
    if not peak_assignment_ids:
        return {}
    found: dict[str, list] = {}
    ids = sorted(peak_assignment_ids)
    async with async_session() as session:
        for start in range(0, len(ids), 5000):
            rows = (
                await session.execute(
                    select(
                        PeakAssignment.peak_assignment_id,
                        PeakAssignment.provenance[PEAK_FACTS][COMPETITORS]["joins"],
                    ).where(
                        PeakAssignment.peak_assignment_id.in_(ids[start : start + 5000])
                    )
                )
            ).all()
            for row_id, joins in rows:
                if isinstance(joins, list) and joins:
                    found[row_id] = joins
    return found


async def channels_of(mechanism_ids: set[str]) -> dict[str, str]:
    """Each mechanism's channel, in the notation a run's probes name it by
    (``sample_mechanisms._untargeted_ionization_notations``), by its id."""
    if not mechanism_ids:
        return {}
    async with async_session() as session:
        rows = (
            await session.execute(
                select(
                    IonizationMechanism.ionization_mechanism_id,
                    IonizationMechanism.ionization_mechanism,
                ).where(
                    IonizationMechanism.ionization_mechanism_id.in_(
                        sorted(mechanism_ids)
                    )
                )
            )
        ).all()
    return {
        mechanism_id: to_explicit_isotope_format(mechanism)[0]
        for mechanism_id, mechanism in rows
    }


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
    anchors,
    member_mz: dict[str, dict[str, float]],
    windows: dict[Optional[str], dict],
    run_id,
    spaces: Optional[dict[Optional[str], dict]] = None,
    members: Optional[dict[str, list[list]]] = None,
    channels: Optional[dict[str, str]] = None,
) -> dict[str, dict]:
    """Each batch peak's window record (``calibrated_window.peak_window``),
    naming the reading it was read for and the run that read it, read in its
    own ionization mode's windows, with its competitors in its ionization mode's space where the mode has one
    (``level_competitors.batch_peak_competitors``), and its series facts
    (``series_facts.batch_series_records``).

    :param anchors: The batch's peaks.
    :param member_mz: Each peak's members' m/z, by peak and sample id.
    :param windows: The batch's windows per ionization mode
        (``calibrated_window.batch_windows_by_mode``); a peak of a mode with
        none is read in none.
    :param run_id: The pass's batch run.
    :param spaces: The families of each of the batch's ionization modes
        (``level_competitors.batch_level_spaces``); a peak of a mode with
        none records no competitors.
    :param members: Each peak's members' rows' ``joins``
        (``member_competitors``).
    :param channels: The peaks' mechanisms' channels, by mechanism id
        (:func:`channels_of`): a peak's competitors are kept through its own,
        and its chains run on its own.
    """
    records: dict[str, dict] = {}
    by_mode: dict[Optional[str], list[str]] = defaultdict(list)
    for anchor in anchors:
        if not reads_a_formula(anchor):
            continue
        found = peak_window(
            anchor.consensus_ion_formula,
            member_mz.get(anchor.batch_peak_id, {}),
            windows.get(anchor.ionization_mode_id) or {},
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
        by_mode[anchor.ionization_mode_id].append(anchor.batch_peak_id)
    for mode, batch_peak_ids in by_mode.items():
        competitors = batch_peak_competitors(
            [
                {
                    "batch_peak_id": batch_peak_id,
                    "ion_formula": records[batch_peak_id]["ion_formula"],
                    "formula": records[batch_peak_id]["formula"],
                    "channel": (channels or {}).get(
                        records[batch_peak_id]["ionization_mechanism_id"]
                    ),
                    "pooled_mz": records[batch_peak_id]["pooled_mz"],
                    "member_mz": member_mz.get(batch_peak_id, {}),
                }
                for batch_peak_id in batch_peak_ids
            ],
            windows.get(mode) or {},
            (spaces or {}).get(mode),
            members,
        )
        for batch_peak_id, fact in competitors.items():
            records[batch_peak_id][BATCH_COMPETITORS] = fact
    # Each mode's chains at its own run sigma: the series facts keep the
    # modes apart too.
    reading: dict[Optional[str], list] = defaultdict(list)
    for anchor in anchors:
        if reads_a_formula(anchor):
            reading[anchor.ionization_mode_id].append(anchor)
    for mode, held in reading.items():
        series = batch_series_records(
            held,
            records,
            channels or {},
            ((windows.get(mode) or {}).get("run_window") or {}).get("sigma_ppm"),
        )
        for batch_peak_id, fact in series.items():
            records[batch_peak_id][SERIES_CHAINS] = fact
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


async def _batch_inputs(
    mode_of: dict[str, Optional[str]], anchors, occurrences
) -> tuple[dict, dict, dict, dict, dict]:
    """What the batch's records read of its samples: each sample's window
    record, the families of each of its ionization modes
    (``level_competitors.batch_level_spaces``, over every sample of the mode,
    those that recorded none included), each peak's members' m/z by sample,
    and, where a mode has a level space, each formula-reading peak's members'
    row records of their competitors and the channels its peaks read
    through.

    :param mode_of: Every sample of the batch, its ionization mode as its
        batch peaks name it.
    """
    samples: dict[str, dict] = {}
    recorded: dict[str, Optional[dict]] = {}
    for sample_item_id in mode_of:
        record, recorded[sample_item_id] = await sample_records_of(sample_item_id)
        if record is not None:
            samples[sample_item_id] = record
    spaces = batch_level_spaces(recorded, mode_of)
    anchor_mz = {anchor.batch_peak_id: anchor.mz for anchor in anchors}
    reading = {anchor.batch_peak_id for anchor in anchors if reads_a_formula(anchor)}
    member_mz: dict[str, dict[str, float]] = defaultdict(dict)
    member_rows: dict[str, list[str]] = defaultdict(list)
    for batch_peak_id, sample_item_id, delta, row_id in occurrences:
        member_mz[batch_peak_id][sample_item_id] = mz_from_delta(
            anchor_mz[batch_peak_id], delta
        )
        if row_id and batch_peak_id in reading:
            member_rows[batch_peak_id].append(row_id)
    members: dict[str, list[list]] = {}
    if spaces:
        found = await member_competitors(
            {row_id for ids in member_rows.values() for row_id in ids}
        )
        members = {
            batch_peak_id: [found[row_id] for row_id in ids if row_id in found]
            for batch_peak_id, ids in member_rows.items()
        }
    # Every mode's: the series facts read each peak's adduct whether or not
    # its mode has a level space.
    channels = await channels_of(
        {
            anchor.ionization_mechanism_id
            for anchor in anchors
            if anchor.batch_peak_id in reading and anchor.ionization_mechanism_id
        }
    )
    return samples, spaces, member_mz, members, channels


async def _sample_modes(session, sample_batch_id: str) -> dict[str, Optional[str]]:
    """Every sample of the batch, by id, with its ionization mode as its batch
    peaks name it: the setup's first version (the fold's ``root_ids``),
    whichever version the sample was bound under."""
    sample_modes = (
        await session.execute(
            select(Sample.sample_item_id, Sample.ionization_mode_id)
            .where(Sample.sample_batch_id == sample_batch_id)
            .order_by(Sample.sample_item_id)
        )
    ).all()
    roots = await root_ids(
        session, {mode for _, mode in sample_modes if mode is not None}
    )
    return {
        sample_item_id: roots.get(mode, mode) for sample_item_id, mode in sample_modes
    }


def _window_message(window_sets: list[dict]) -> str:
    """The step message's words on the windows: each mode's pooled core and
    run window."""
    if not window_sets:
        return "no pooled core; no window"
    parts = [
        (
            f"the pooled core calibrates on {len(found['pool']['ions'])} ions"
            if found["pool"]["calibrates"]
            else "no pooled core"
        )
        + (
            f"; run window {run['mu_ppm']:+.2f} +- {run['sigma_ppm']:.2f} ppm"
            if (run := found["run_window"])
            else "; no window"
        )
        for found in window_sets
    ]
    if len(parts) == 1:
        return parts[0]
    return f"in {len(parts)} ionization modes, " + " | ".join(parts)


def _level_message(level_spaces: list[dict], with_competitors: int) -> str:
    """The step message's words on the level space: each mode's open
    families."""
    if not level_spaces:
        return "; no sample recorded a level space"
    opened = " | ".join(
        ", ".join(space["open"]) or "without a family" for space in level_spaces
    )
    named = (
        f"; level spaces of {len(level_spaces)} ionization modes "
        if len(level_spaces) > 1
        else "; level space "
    )
    return f"{named}{opened}, competitors on {with_competitors} batch peaks"


async def record_batch_windows(
    sample_batch_id: str, batch_peak_run_id: Optional[str] = None
) -> dict:
    """Record the batch's calibrated windows (the module's docstring).

    :return: The step's outcome, whose data is the batch's record.
    """
    async with async_session() as session:
        mode_of = await _sample_modes(session, sample_batch_id)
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
                    BatchPeakOccurrence.peak_assignment_id,
                )
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(BatchPeak.sample_batch_id == sample_batch_id)
            )
        ).all()
    samples, spaces, member_mz, members, channels = await _batch_inputs(
        mode_of, anchors, occurrences
    )
    windows = batch_windows_by_mode(samples, mode_of)
    records = await asyncio.to_thread(
        peak_records,
        anchors,
        member_mz,
        windows,
        batch_peak_run_id,
        spaces,
        members,
        channels,
    )
    left_out = await _write_records(sample_batch_id, records)
    level_spaces = list(spaces.values())
    window_sets = list(windows.values())
    calibrated_alone = sum(found["calibrated_alone"] for found in window_sets)
    data = {
        "k_sigma": K_SIGMA,
        "samples": len(samples),
        "calibrated_alone": calibrated_alone,
        # One per ionization mode, each with its mode's id, as the level
        # spaces; a mode none of whose samples recorded a window is left out.
        BATCH_WINDOWS: window_sets,
        "samples_unrecorded": len(mode_of) - len(samples),
        "peaks_recorded": len(records) - left_out,
        "peaks_moved": left_out,
        # One per ionization mode, each with its mode's id; empty where no
        # sample recorded one.
        LEVEL_SPACE_KEY: level_spaces,
        "peaks_with_competitors": sum(
            1 for record in records.values() if BATCH_COMPETITORS in record
        ),
        SERIES_CHAINS: series_summary(
            record.get(SERIES_CHAINS) for record in records.values()
        ),
    }
    return {
        "status": "success",
        "message": (
            f"Recorded the calibrated windows of {len(samples)} of "
            f"{len(mode_of)} samples: {calibrated_alone} calibrated alone, "
            + _window_message(window_sets)
            + f", on {data['peaks_recorded']} batch peaks"
            + _level_message(level_spaces, data["peaks_with_competitors"])
            + ". No level moved."
        ),
        "data": data,
    }


__all__ = [
    "BATCH_WINDOWS",
    "channels_of",
    "peak_records",
    "member_competitors",
    "reads_a_formula",
    "record_batch_windows",
    "sample_records_of",
    "sample_window_of",
]
