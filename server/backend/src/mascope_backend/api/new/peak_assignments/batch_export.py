"""The batch ledger as flat rows: one per member, with its anchor's consensus.

Two consumers, one shape. The SDK reads the rows page by page
(``GET /api/batch-peaks/batch/{id}/members``) and hands them over as a
DataFrame; the *Export ledger* button writes the same rows to a CSV in the
user's temp store and the browser downloads it. Both are the whole ledger of a
batch - every batch peak with every sample's member - so a species table, a
per-sample view or any other cut is one ``groupby`` away, and nothing about the
ledger has to be re-derived outside the app.

A row carries the anchor's consensus (``batch_*`` and ``consensus_*``) beside the
member's own reading (``assigned_formula``, ``fit_score``, ``tier``, ...), so a
dissenting sample reads as one: the batch says one thing, the member another,
side by side. Where an import gave the anchor its engine's own verdict, the
anchor's ``engine_tier`` and ``engine_claim`` stand beside ``consensus_tier`` on
every member row, as the species read serves them; empty otherwise.

A batch holding both Orbitrap and TOF files keeps a partition of batch peaks
per instrument type, and the two can sit at the same ``batch_mz``. Each row
names its anchor's partition: ``instrument_type`` (``orbi`` or ``tof``) and
``intensity_variable``, the unit of ``max_intensity`` and of the member's
``intensity`` (``sum_peak_heights`` for an Orbitrap, ``sum_peak_areas`` for a
TOF). A reader that sums intensities groups by ``instrument_type`` too, or it
adds heights to areas.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

import pandas as pd
from sqlalchemy import func, select

from mascope_backend.api.controllers.sample.lib.sample_batches_fetch import (
    fetch_sample_batch,
)
from mascope_backend.api.lib.api_features import (
    api_controller,
    api_controller_background_task,
)
from mascope_backend.api.new.peak_assignments.batch_level import batch_level_fields
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_UNASSIGNED,
    instrument_type_of,
    manual_pin_of,
    member_stamp,
    mz_from_delta,
    resolve_candidate,
    role_name,
    standing_batch_checks_record,
    standing_flat_series_record,
    tier_name,
)
from mascope_backend.api.new.peak_assignments.batch_shared_readings import (
    shared_reading_columns,
)
from mascope_backend.api.new.peak_assignments.batch_unexplained import (
    standing_record,
)
from mascope_backend.api.new.peak_assignments.member_levels import (
    CURVE_COLUMNS,
    RUN_COLUMNS,
    member_level,
    member_p_correct,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_UNASSIGNED
from mascope_backend.api.new.peak_assignments.unexplained import (
    LEDGER_COLUMNS,
    REASON,
    REFUSED_CANDIDATES,
    UNEXPLAINED,
    ledger_columns,
    reason_of_code,
    refused_text,
)
from mascope_backend.api.new.temp.storage import download_name, user_temp_path
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    PeakAssignment,
    SampleItem,
    async_session,
)
from mascope_backend.runtime import runtime
from mascope_sdk.csv_cells import escape_frame


#: The most rows one members page may carry; the SDK asks for exactly this.
MEMBER_PAGE_CAP = 5000

#: Rows read per statement when the whole ledger is written out.
_EXPORT_CHUNK = 20000

#: The notification channel the export reports on.
EXPORT_NOTIFICATION_TYPE = "export_batch_ledger"

#: The column order of a row, which is the CSV's header. ``batch_level``,
#: ``batch_level_evidence`` and ``batch_level_lift`` are the anchor's own
#: level, its reading levelled as one pooled pair by peaky's rules
#: (``batch_level``), and ``batch_ion_only_why``, ``batch_fact_kind`` and
#: ``batch_fact_family`` the contract's columns of it, repeated on each member
#: as the consensus is; None where none stands.
COLUMNS = (
    "sample_batch_id",
    "batch_peak_id",
    "batch_mz",
    "instrument_type",
    "intensity_variable",
    "consensus_formula",
    "consensus_ion_formula",
    "consensus_role",
    "consensus_ionization_mechanism_id",
    "consensus_tier",
    "engine_tier",
    "engine_claim",
    "engine_level",
    "engine_evidence",
    "engine_lift",
    "support_fraction",
    "n_present",
    "is_ambiguous",
    "max_intensity",
    "isotopologue_of",
    "curated",
    "sample_item_id",
    "sample_item_name",
    "sample_peak_id",
    "mz",
    "intensity",
    "assigned_formula",
    "ion_formula",
    "ionization_mechanism_id",
    "source",
    "tier",
    "role",
    "fit_score",
    "p_correct",
    "level",
    "level_evidence",
    "level_lift",
    "level_source",
    "batch_level",
    "batch_level_evidence",
    "batch_level_lift",
    "batch_ion_only_why",
    "batch_fact_kind",
    "batch_fact_family",
    "owner_batch_peak_id",
    "stamped_isotopologue_of",
    "stamp_source",
    "halogen_lock",
    "halogen_element",
    "label_twin",
    "neutral_pair",
    "neutral_pair_r",
    "flat_series",
    "flat_series_cv",
    "flat_series_source_ion",
    "shared_reading_principal",
    "shared_reading_gap_ppm",
    "shared_reading_kind",
    "unexplained",
    "unexplained_rule",
    "unexplained_refused",
    "refused_candidates",
    "batch_unexplained",
    "batch_unexplained_from",
    "batch_refused_candidates",
)


def member_export_row(
    member: Any,
    anchor: Any,
    sample_item_name: Optional[str],
    run_row: Any = None,
) -> dict:
    """One flat row: the anchor's consensus beside the member's own reading.

    ``level`` to ``level_source`` are the member's level (:func:`_level_columns`).
    ``engine_level`` is the anchor's, an importing engine's own level beside
    its ``engine_tier``.

    ``stamped_isotopologue_of`` and ``stamp_source`` say, where the batch's
    isotopologue stamping stamped the member, the parent batch peak it is a
    diagnostic isotopologue of and where the stamp came from: ``predicted`` by
    the stamping, or ``picker`` where the sample's own run already read the
    member as the parent's isotopologue (``batch_isotopologues``); else None.

    ``instrument_type`` and ``intensity_variable``: the anchor's partition and
    the unit of its ``max_intensity`` and the member's ``intensity``.

    ``halogen_lock``, ``label_twin`` and ``neutral_pair`` are the verdicts the
    batch's isotope checks read for the anchor's reading (``batch_checks``):
    the lock with its ``halogen_element``, the twin, and the pair with its
    co-variation ``neutral_pair_r``. They are the anchor's, repeated on each of
    its members as the consensus is; None where the anchor carries none.

    ``flat_series``, ``flat_series_cv`` and ``flat_series_source_ion`` are the
    flatness *Read co-variation* read for the anchor's reading
    (``batch_coherence.flat_series_record``): the verdict (``flat``,
    ``varying``, ``untestable``), the trace's cv over the batch's normaliser,
    and on a flat reading the ion of the batch's own source list its ion is,
    by its label. An origin flag a reader filters background by; no tier reads
    it. None where none was read.

    :param member: The ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` it sits in.
    :param sample_item_name: The member's sample, by name.
    :param run_row: The run row the member was folded from, where it still
        exists (``member_levels.RUN_COLUMNS``), or None.
    """
    identity = resolve_candidate(anchor.candidates, member.candidate)
    level = _level_columns(member, identity.get("formula"), run_row)
    stamp = member_stamp(anchor, member.sample_item_id) or {}
    checks = standing_batch_checks_record(anchor) or {}
    lock = checks.get("halogen_lock") or {}
    twin = checks.get("label_twin") or {}
    pair = checks.get("neutral_pair") or {}
    flat = standing_flat_series_record(anchor) or {}
    return {
        "sample_batch_id": anchor.sample_batch_id,
        "batch_peak_id": anchor.batch_peak_id,
        "batch_mz": anchor.mz,
        "instrument_type": instrument_type_of(anchor.intensity_variable),
        "intensity_variable": anchor.intensity_variable,
        "consensus_formula": anchor.consensus_formula,
        "consensus_ion_formula": anchor.consensus_ion_formula,
        "consensus_role": anchor.consensus_role,
        "consensus_ionization_mechanism_id": anchor.ionization_mechanism_id,
        "consensus_tier": anchor.consensus_tier,
        "engine_tier": anchor.engine_tier,
        "engine_claim": anchor.engine_claim,
        "engine_level": anchor.engine_level,
        "engine_evidence": anchor.engine_evidence,
        "engine_lift": anchor.engine_lift,
        "support_fraction": anchor.support_fraction,
        "n_present": anchor.n_present,
        "is_ambiguous": bool(anchor.is_ambiguous),
        "max_intensity": anchor.max_intensity,
        "isotopologue_of": anchor.isotopologue_of,
        "curated": manual_pin_of(anchor) is not None,
        "sample_item_id": member.sample_item_id,
        "sample_item_name": sample_item_name,
        "sample_peak_id": member.sample_peak_id,
        "mz": mz_from_delta(anchor.mz, member.mz_delta_ppm),
        "intensity": member.intensity,
        "assigned_formula": identity.get("formula"),
        "ion_formula": identity.get("ion_formula"),
        "ionization_mechanism_id": identity.get("ionization_mechanism_id"),
        "source": identity.get("source"),
        "tier": tier_name(member.tier) or TIER_UNASSIGNED,
        "role": role_name(member.role) or ROLE_UNASSIGNED,
        "fit_score": member.fit_score,
        "p_correct": member_p_correct(member, run_row),
        **level,
        **batch_level_fields(anchor),
        "owner_batch_peak_id": member.owner_batch_peak_id,
        "stamped_isotopologue_of": stamp.get("batch_peak_id"),
        "stamp_source": stamp.get("stamp_source"),
        "halogen_lock": lock.get("verdict"),
        "halogen_element": lock.get("element"),
        "label_twin": twin.get("verdict"),
        "neutral_pair": pair.get("verdict"),
        "neutral_pair_r": pair.get("r"),
        "flat_series": flat.get("verdict"),
        "flat_series_cv": flat.get("cv"),
        "flat_series_source_ion": (flat.get("source_ion") or {}).get("label"),
        **shared_reading_columns(anchor),
        **_unexplained_columns(member, anchor, identity.get("formula"), run_row),
    }


def _unexplained_columns(
    member: Any, anchor: Any, formula: Optional[str], run_row: Any
) -> dict:
    """Why a row has no formula, as flat cells.

    ``unexplained``, ``unexplained_rule``, ``unexplained_refused`` and
    ``refused_candidates`` are the member's: the record of the run row it was
    folded from (``unexplained.ledger_columns``), or, where that row is gone,
    the reason the member keeps as a code; all None where the member reads a
    formula. ``batch_unexplained``, ``batch_unexplained_from`` and
    ``batch_refused_candidates`` are the anchor's, the batch search's own
    result or its samples' (``batch_unexplained.standing_record``), repeated
    on each member as the consensus is. A refused candidate is never a
    formula of the row: the cell lists the closest, each its formula, mass
    error and the test that refused it (``unexplained.refused_text``).

    :param member: The ``BatchPeakOccurrence``.
    :param anchor: The ``BatchPeak`` it sits in.
    :param formula: The formula the member reads.
    :param run_row: The run row behind it, with its ``unexplained_block``, or
        None.
    """
    batch = standing_record(anchor) or {}
    columns = {
        **dict.fromkeys(LEDGER_COLUMNS),
        "batch_unexplained": batch.get(REASON),
        "batch_unexplained_from": batch.get("from"),
        "batch_refused_candidates": refused_text(batch.get(REFUSED_CANDIDATES)),
    }
    if formula:
        return columns
    if run_row is not None:
        columns.update(
            ledger_columns({UNEXPLAINED: getattr(run_row, "unexplained_block", None)})
        )
    if columns["unexplained"] is None:
        columns["unexplained"] = reason_of_code(getattr(member, "unexplained", None))
    columns["refused_candidates"] = refused_text(columns["refused_candidates"])
    return columns


def _level_columns(member: Any, formula: Optional[str], run_row: Any) -> dict:
    """A member's level as the row carries it (``member_levels.member_level``).

    ``level``, ``level_evidence`` and ``level_lift`` are the level its sample's
    run stated of the row the member was folded from, or, where no such row
    exists, the one the batch stated of the member; ``level_source`` says which
    (``run`` or ``batch``). A level is carried only where it is about the
    formula the member reads: a run row that commits another formula, as on a
    member a batch operation re-pointed to another reading, gives all four
    None.

    :param member: The ``BatchPeakOccurrence``.
    :param formula: The formula the member reads.
    :param run_row: The run row behind it, or None.
    """
    stated = member_level(member, formula, run_row)
    if stated.level is None or formula is None or stated.formula != formula:
        return dict.fromkeys(("level", "level_evidence", "level_lift", "level_source"))
    return {
        "level": stated.level,
        "level_evidence": stated.evidence,
        "level_lift": stated.lift,
        "level_source": stated.source,
    }


def _run_row(row: Any) -> Any:
    """The run row a :func:`_members_query` row carries, or None where the
    member has none (no run behind it, or its row since deleted)."""
    return row if row.run_peak_assignment_id is not None else None


def _members_query(sample_batch_id: str, sample_item_id: Optional[str]):
    """Members of a batch with their anchor and sample name, in anchor m/z
    order and then by sample - the order a reader expects a ledger in - and
    the run row each was folded from: its formula and its level, with the
    level's record read out of its provenance alone (``RUN_COLUMNS``), and
    the curve its ``p_correct`` was read off (``CURVE_COLUMNS``). A member
    with no run row keeps its batch-stated level on itself."""
    run_row = select(
        *RUN_COLUMNS,
        *CURVE_COLUMNS,
        PeakAssignment.provenance[UNEXPLAINED].label("unexplained_block"),
    ).subquery()
    query = (
        select(
            BatchPeakOccurrence,
            BatchPeak,
            SampleItem.sample_item_name,
            run_row.c.peak_assignment_id.label("run_peak_assignment_id"),
            run_row.c.assigned_formula,
            run_row.c.level,
            run_row.c.level_block,
            run_row.c.row_calibrated,
            run_row.c.row_calibration,
            run_row.c.run_calibration,
            run_row.c.unexplained_block,
        )
        .join(BatchPeak, BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id)
        .join(
            SampleItem, SampleItem.sample_item_id == BatchPeakOccurrence.sample_item_id
        )
        .outerjoin(
            run_row,
            run_row.c.peak_assignment_id == BatchPeakOccurrence.peak_assignment_id,
        )
        .where(BatchPeak.sample_batch_id == sample_batch_id)
    )
    if sample_item_id:
        query = query.where(BatchPeakOccurrence.sample_item_id == sample_item_id)
    return query.order_by(
        BatchPeak.mz, BatchPeak.batch_peak_id, BatchPeakOccurrence.sample_item_id
    )


async def _member_count(
    session, sample_batch_id: str, sample_item_id: Optional[str]
) -> int:
    query = (
        select(func.count())
        .select_from(BatchPeakOccurrence)
        .join(BatchPeak, BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id)
        .where(BatchPeak.sample_batch_id == sample_batch_id)
    )
    if sample_item_id:
        query = query.where(BatchPeakOccurrence.sample_item_id == sample_item_id)
    return (await session.execute(query)).scalar_one()


@api_controller()
async def get_batch_peak_members(
    sample_batch_id: str,
    sample_item_id: Optional[str] = None,
    limit: int = 1000,
    offset: int = 0,
) -> dict:
    """One page of a batch's ledger as flat member rows (:data:`COLUMNS`).

    Paged like the per-sample ledger: ``total`` says how many rows match, so a
    client pages until it has them all. ``sample_item_id`` narrows to one
    sample's members.

    :param sample_batch_id: The batch.
    :param sample_item_id: Only this sample's members.
    :param limit: Page size, at most :data:`MEMBER_PAGE_CAP`.
    :param offset: Rows to skip.
    :return: Status envelope with ``total``, ``limit``, ``offset`` and the rows.
    """
    limit = max(1, min(limit, MEMBER_PAGE_CAP))
    async with async_session() as session:
        total = await _member_count(session, sample_batch_id, sample_item_id)
        rows = (
            await session.execute(
                _members_query(sample_batch_id, sample_item_id)
                .offset(offset)
                .limit(limit)
            )
        ).all()
        data = [
            member_export_row(row[0], row[1], row.sample_item_name, _run_row(row))
            for row in rows
        ]
    return {
        "status": "success",
        "message": (
            f"Retrieved {len(data)} of {total} batch ledger member"
            f"{'s' if total != 1 else ''}"
        ),
        "results": len(data),
        "total": total,
        "limit": limit,
        "offset": offset,
        "data": data,
    }


async def write_batch_ledger_csv(sample_batch_id: str, user_id: int) -> tuple[str, int]:
    """Write the whole ledger of a batch to a CSV in the user's temp store.

    Read in chunks rather than in one statement: a large batch's ledger is a
    hundred thousand rows or more, and the frame is built as it goes.

    :return: The file name written, and how many rows it holds.
    """
    sample_batch = await fetch_sample_batch(sample_batch_id)
    frames = []
    offset = 0
    async with async_session() as session:
        while True:
            rows = (
                await session.execute(
                    _members_query(sample_batch_id, None)
                    .offset(offset)
                    .limit(_EXPORT_CHUNK)
                )
            ).all()
            if not rows:
                break
            frames.append(
                pd.DataFrame(
                    [
                        member_export_row(
                            row[0], row[1], row.sample_item_name, _run_row(row)
                        )
                        for row in rows
                    ],
                    columns=list(COLUMNS),
                )
            )
            offset += len(rows)
            if len(rows) < _EXPORT_CHUNK:
                break
    ledger = (
        pd.concat(frames, ignore_index=True)
        if frames
        else pd.DataFrame(columns=list(COLUMNS))
    )
    stamp = datetime.now().isoformat().replace("-", "").replace(":", "").split(".")[0]
    name = download_name(
        stamp, "batch_ledger", sample_batch.sample_batch_name, extension="csv"
    )
    runtime.logger.info(f"Writing the batch ledger ({len(ledger)} rows) to file {name}")
    # Names and claims are typed by people: a text cell a spreadsheet would
    # run as a formula goes out behind an apostrophe.
    escape_frame(ledger).to_csv(user_temp_path(user_id, name), index=False, sep=";")
    return name, len(ledger)


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def export_batch_ledger(
    sample_batch_id: str,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """Export a batch's ledger - every batch peak with every sample's member,
    one row per member - to a CSV the browser downloads when it is ready."""
    name, rows = await write_batch_ledger_csv(sample_batch_id, user_id)
    sample_batch = await fetch_sample_batch(sample_batch_id)
    message = (
        f"The batch ledger of '{sample_batch.sample_batch_name}' ({rows} member "
        f"row{'s' if rows != 1 else ''}) was exported to file '{name}'."
    )
    runtime.logger.info(message)
    return {
        "message": message,
        "data": {"filename": name, "rows": rows},
        "_notification_data": {"sample_batch_id": sample_batch_id, "download": name},
    }
