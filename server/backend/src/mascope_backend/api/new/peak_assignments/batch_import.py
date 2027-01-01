"""Import an external engine's batch-level result into the batch ledger, as a
batch run.

An engine that works on a batch as a whole - a pipeline that assigns a
representative subset of files and merges their ledgers on m/z, say - ends with
one identity per m/z: a neutral formula, its ion and the adduct it rode in on.
This module lands that table on the batch ledger the way the untargeted search
lands its own findings (``batch_untargeted``): each row is matched to the batch
peak nearest its m/z within a tolerance, and the identity is then MEASURED
against every member of that anchor with the seeded scorer, so a member carries
this server's fit of the engine's formula rather than the engine's score. A
batch that holds files of both instrument types keeps a set of anchors per type
(an Orbitrap member's intensity is a height, a TOF member's an area), and one
species then has an anchor in each: a row lands on the nearest anchor of every
partition, each landing measured on its own anchor's members. The
engine's own numbers are provenance the client keeps; the ledger column means
what it means for every other source, and the registry entry names the engine.

What the import does, and does not do, deliberately:

- It re-points members the in-app engine had assigned. The import is the
  engine's view of the batch, and the run that carries it snapshotted the
  ledger as it was (``batch_runs``), so nothing is lost: the run selector shows
  both, and a rebuild puts the in-app view back. A member it re-points names
  the engine (``BatchPeakOccurrence.engine``), as one folded from a run the
  engine published per sample does, so the batch peak counts it as the
  engine's reading; its fit stays this server's.
- It leaves a curated anchor alone. A human pin outranks every engine.
- It leaves an isotopologue anchor alone. The engine's rows are M0s, and a
  row landing on a peak this ledger reads as another peak's isotopologue is a
  disagreement about the peak's role, which is not an identity to write.
- A row whose adduct resolved to no mechanism id cannot be measured and is
  skipped: the mechanism is what the seeded scorer builds the ion from.
- Two rows nearest the same anchor: the closer one takes it. That is decided
  per anchor, so a row that loses one partition's anchor can still land in
  another, and a row counts as skipped only when it landed in no partition.
- It keeps the engine's verdict beside this server's, never in its place. A
  row's ``engine_tier`` and ``engine_claim`` go onto every anchor it landed on
  once the consensus is recomputed, and only where the consensus then names
  the row's identity: a verdict beside another formula would be about nothing
  the ledger shows. Every other anchor of the batch loses the verdict an
  earlier import left there, which that import's run snapshot keeps. The
  ledger's ``consensus_tier`` stays the derived one, and the fold reads it
  alone.

Every skipped row is counted by reason in the run's summary, so an import that
landed fewer identities than it sent says why. The matching is pure and
tested offline; ``run_batch_import`` does the network and the writes.
"""

from __future__ import annotations

import bisect
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from sqlalchemy import select

from mascope_backend.api.lib.api_features import api_controller_background_task
from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_M0,
    instrument_type_of,
    manual_pin_of,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    clear_engine_verdicts_statement,
    recompute_batch_consensus,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    close_shielded,
    complete_run,
    fail_run,
    touch_ledger,
)
from mascope_backend.api.new.peak_assignments.batch_staleness import (
    REASON_IMPORT,
    mark_batch_stale,
)
from mascope_backend.api.new.peak_assignments.batch_untargeted import (
    Annotation,
    _propagate_to_sample,
)
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.import_service import (
    UnprocessableImportException,
)
from mascope_backend.api.new.peak_assignments.import_validation import (
    json_size_error,
    normalize_engine,
)
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMechanism,
    IonizationMode,
    async_session,
)
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import (
    UserNotification,
    send_progress_user_notification,
)


NOTIFICATION_TYPE = "import_batch_run"

#: Rows one import may carry. A batch-level ledger is one row per species, so
#: this is generous for a batch and small enough that the body stays well under
#: the proxy's cap without the chunking the per-sample import needs.
MAX_BATCH_IMPORT_ROWS = 5000

#: How far, in ppm, a row's m/z may sit from the batch peak it lands on. The
#: engine's m/z is its own reading of the same peaks, offset-corrected by the
#: engine; the anchor's is this ledger's frozen m/z. A few ppm covers both.
DEFAULT_MZ_TOLERANCE_PPM = 5.0

# Why a row landed nothing, as the summary counts them.
REASON_NO_MECHANISM = "no_mechanism"
REASON_NO_ANCHOR = "no_anchor_within_tolerance"
REASON_COLLISION = "closer_row_took_the_anchor"
REASON_CURATED = "anchor_curated"
REASON_ISOTOPOLOGUE = "anchor_is_isotopologue"

#: The summary's name for the partition of anchors whose intensity unit names
#: no instrument type (a batch folded before the ledger kept the two apart).
PARTITION_UNNAMED = "unnamed"


@dataclass(frozen=True)
class AnchorRef:
    """What the matcher needs of an anchor: where it is, which polarity its
    samples were measured in (None when the anchor carries no ionization mode,
    in which case it accepts a row of either polarity), and the instrument
    partition it belongs to (``orbi`` or ``tof``, None when its intensity unit
    names neither: such anchors are a partition of their own)."""

    batch_peak_id: str
    mz: float
    polarity: Optional[str]
    partition: Optional[str] = None


def match_rows_to_anchors(
    rows: Sequence[Any],
    anchors: Sequence[AnchorRef],
    tolerance_ppm: float,
    mechanism_polarity: dict[str, str],
) -> tuple[dict[str, int], dict[int, str]]:
    """Match each row to the batch peak nearest its m/z in every instrument
    partition, within the tolerance and of the polarity its mechanism implies.

    Pure. ``rows`` need ``mz`` and ``ionization_mechanism_id``; a row without
    a mechanism is not matched at all, since it could not be measured. A row
    reaches at most one anchor per partition, the nearest; when two rows are
    nearest the same anchor the closer one takes it, the earlier on a tie. A
    row is unmatched only when it holds no anchor in any partition: a
    collision when it reached one and lost it, no anchor when it reached none.

    :param rows: The import's rows, in request order.
    :param anchors: The batch's anchors.
    :param tolerance_ppm: The widest m/z distance that still lands.
    :param mechanism_polarity: Mechanism id -> polarity (``+``/``-``).
    :return: ``(anchor id -> row index, row index -> reason)`` for the
        landings and the rows that made none. A row can be the value of
        several anchors, one per partition.
    """
    grouped: dict[tuple[Optional[str], Optional[str]], list[tuple[float, str]]] = (
        defaultdict(list)
    )
    for anchor in anchors:
        grouped[(anchor.partition, anchor.polarity)].append(
            (anchor.mz, anchor.batch_peak_id)
        )
    lanes: dict[tuple[Optional[str], Optional[str]], tuple[list[float], list[str]]] = {}
    for key, pairs in grouped.items():
        pairs.sort()
        lanes[key] = ([mz for mz, _ in pairs], [aid for _, aid in pairs])
    partitions = list(dict.fromkeys(anchor.partition for anchor in anchors))

    best: dict[str, tuple[float, int]] = {}
    unmatched: dict[int, str] = {}
    contenders: list[int] = []
    for index, row in enumerate(rows):
        mechanism = row.ionization_mechanism_id
        if not mechanism:
            unmatched[index] = REASON_NO_MECHANISM
            continue
        polarity = mechanism_polarity.get(mechanism)
        reached = False
        for partition in partitions:
            nearest: Optional[tuple[float, str]] = None
            # The row's own polarity lane, and the anchors that have no mode.
            for lane_polarity in dict.fromkeys((polarity, None)):
                lane = lanes.get((partition, lane_polarity))
                if lane is None:
                    continue
                mzs, ids = lane
                position = bisect.bisect_left(mzs, row.mz)
                for candidate in (position - 1, position):
                    if not 0 <= candidate < len(mzs):
                        continue
                    ppm = abs(mzs[candidate] - row.mz) / mzs[candidate] * 1e6
                    if ppm <= tolerance_ppm and (nearest is None or ppm < nearest[0]):
                        nearest = (ppm, ids[candidate])
            if nearest is None:
                continue
            reached = True
            ppm, anchor_id = nearest
            held = best.get(anchor_id)
            if held is None or ppm < held[0]:
                best[anchor_id] = (ppm, index)
        if reached:
            contenders.append(index)
        else:
            unmatched[index] = REASON_NO_ANCHOR
    holding = {index for _, index in best.values()}
    for index in contenders:
        if index not in holding:
            unmatched[index] = REASON_COLLISION
    return {anchor_id: index for anchor_id, (_, index) in best.items()}, unmatched


@dataclass(frozen=True)
class EngineVerdict:
    """What the engine said about the identity a row landed on an anchor:
    the identity itself, so the verdict can be kept to the anchors whose
    consensus names it, and the tier and words the engine gave it."""

    formula: str
    ionization_mechanism_id: Optional[str]
    engine_tier: Optional[str]
    engine_claim: Optional[str]
    #: The identification level the engine stated, in the shared scale, and
    #: its two lines about it, as it wrote them.
    engine_level: Optional[str] = None
    engine_evidence: Optional[str] = None
    engine_lift: Optional[str] = None


def verdict_on_anchor(
    anchor: Any, verdict: Optional[EngineVerdict]
) -> tuple[Optional[str], ...]:
    """The engine tier, claim, level and its two lines an anchor carries after
    the import.

    Pure. The verdict where the anchor's consensus names the verdict's
    identity - its neutral formula through its mechanism, the identity the
    registry and the seeded scorer key on - and nothing otherwise: an anchor
    the import did not land on, or one whose members the measurement did not
    carry over to the engine's formula, shows no verdict of this engine's.

    :param anchor: The anchor as recomputed (``consensus_formula``,
        ``ionization_mechanism_id``).
    :param verdict: The verdict of the row that landed on it, or None.
    :return: ``(engine_tier, engine_claim, engine_level, engine_evidence,
        engine_lift)``.
    """
    if (
        verdict is None
        or anchor.consensus_formula != verdict.formula
        or anchor.ionization_mechanism_id != verdict.ionization_mechanism_id
    ):
        return None, None, None, None, None
    return (
        verdict.engine_tier,
        verdict.engine_claim,
        verdict.engine_level,
        verdict.engine_evidence,
        verdict.engine_lift,
    )


async def write_engine_verdicts(
    sample_batch_id: str, verdicts: dict[str, EngineVerdict]
) -> tuple[int, int]:
    """Put the engine's verdicts on the batch's anchors, and take every other
    verdict off.

    Run after the consensus recompute, under the fold lock, so the identity
    each anchor is checked against is the one the ledger shows.

    :param sample_batch_id: The batch.
    :param verdicts: Anchor id -> the verdict of the row that landed on it,
        for the rows that carried a tier or a claim.
    :return: ``(shown, withheld)``: anchors now carrying a verdict, and
        anchors a verdict was sent for whose consensus names another identity.
    """
    shown = withheld = 0
    async with async_session() as session:
        await _acquire_batch_fold_lock(session, sample_batch_id)
        # Every earlier verdict off first, in one statement: the ledger is
        # this import's now, and an anchor it did not land on says nothing of
        # this engine's.
        await session.execute(clear_engine_verdicts_statement(sample_batch_id))
        if verdicts:
            anchors = (
                (
                    await session.execute(
                        select(BatchPeak).where(
                            BatchPeak.batch_peak_id.in_(list(verdicts))
                        )
                    )
                )
                .scalars()
                .all()
            )
            for anchor in anchors:
                written = verdict_on_anchor(anchor, verdicts[anchor.batch_peak_id])
                if all(value is None for value in written):
                    withheld += 1
                    continue
                (
                    anchor.engine_tier,
                    anchor.engine_claim,
                    anchor.engine_level,
                    anchor.engine_evidence,
                    anchor.engine_lift,
                ) = written
                shown += 1
        await touch_ledger(session, sample_batch_id)
        await session.commit()
    return shown, withheld


def _names(values, limit: int = 5) -> str:
    shown = ", ".join(f"'{value}'" for value in list(values)[:limit])
    rest = len(values) - limit
    return f"{shown} and {rest} more" if rest > 0 else shown


async def validate_batch_import(body: Any) -> tuple[str, dict[str, str]]:
    """Refuse what the import cannot honour, before a run is opened.

    :param body: The request body (``ImportBatchRunBody``).
    :return: The normalized engine name and mechanism id -> polarity for
        every mechanism the rows name.
    :raises UnprocessableImportException: On a reserved engine name, an
        oversized config, or a mechanism this deployment does not have.
    """
    engine, error = normalize_engine(body.engine)
    if error:
        raise UnprocessableImportException(error)
    if body.config is not None and (
        size_error := json_size_error("config", body.config)
    ):
        raise UnprocessableImportException(size_error)
    supplied = {
        row.ionization_mechanism_id for row in body.rows if row.ionization_mechanism_id
    }
    polarity: dict[str, str] = {}
    if supplied:
        async with async_session() as session:
            found = (
                await session.execute(
                    select(
                        IonizationMechanism.ionization_mechanism_id,
                        IonizationMechanism.ionization_mechanism_polarity,
                    ).where(IonizationMechanism.ionization_mechanism_id.in_(supplied))
                )
            ).all()
        polarity = {mechanism_id: pol for mechanism_id, pol in found}
        if unknown := sorted(supplied - set(polarity)):
            raise UnprocessableImportException(
                f"ionization_mechanism_id {_names(unknown)} does not exist on this "
                "deployment; leave it null when the adduct cannot be resolved "
                "(the row is then counted as unmeasurable rather than refused)"
            )
    return engine, polarity


async def _batch_anchors(
    sample_batch_id: str,
) -> tuple[list[BatchPeak], dict[str, Optional[str]]]:
    """The batch's anchors and, for each ionization mode they name, its polarity."""
    async with async_session() as session:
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
        mode_ids = {a.ionization_mode_id for a in anchors if a.ionization_mode_id}
        polarity_by_mode: dict[str, Optional[str]] = {}
        if mode_ids:
            polarity_by_mode = dict(
                (
                    await session.execute(
                        select(
                            IonizationMode.ionization_mode_id,
                            IonizationMode.ionization_mode_polarity,
                        ).where(IonizationMode.ionization_mode_id.in_(mode_ids))
                    )
                ).all()
            )
    return list(anchors), polarity_by_mode


def _progress(
    sample_batch_id: str,
    item_index: int,
    total: int,
    message: str,
    user_id: Optional[int],
    process_id: Optional[str],
    parent_id: Optional[str],
) -> UserNotification:
    return UserNotification(
        process_id=process_id,
        parent_id=parent_id,
        type=NOTIFICATION_TYPE,
        status="pending",
        message=message,
        data={
            "sample_batch_id": sample_batch_id,
            "_room_ids": [sample_batch_id],
            "_user_id": user_id,
            "_total_samples": total,
            "_item_index": item_index,
        },
    )


def _verdict_of(row: Any) -> Optional[EngineVerdict]:
    """The engine's verdict a row carries, or None when it states none."""
    engine_tier = getattr(row, "engine_tier", None)
    engine_claim = getattr(row, "engine_claim", None)
    engine_level = getattr(row, "engine_level", None)
    engine_evidence = getattr(row, "engine_evidence", None) or None
    engine_lift = getattr(row, "engine_lift", None) or None
    if (
        engine_tier is None
        and not engine_claim
        and engine_level is None
        and not engine_evidence
        and not engine_lift
    ):
        return None
    return EngineVerdict(
        formula=row.formula,
        ionization_mechanism_id=row.ionization_mechanism_id,
        engine_tier=engine_tier,
        engine_claim=engine_claim or None,
        engine_level=engine_level,
        engine_evidence=engine_evidence,
        engine_lift=engine_lift,
    )


def _land(
    rows: Sequence[Any],
    matched: dict[str, int],
    anchors: Sequence[Any],
    refs: Sequence[AnchorRef],
    skipped: Counter,
) -> tuple[dict[str, "Annotation"], dict[str, EngineVerdict], set[int], Counter]:
    """What the matched rows write: an annotation and the row's verdict per
    anchor that accepts it, the rows that landed, and the landings per
    instrument partition.

    A curated or isotopologue anchor refuses its row. A row refused on one
    partition's anchor and annotated on another's has landed; one refused on
    every anchor it reached is counted in ``skipped`` once, for the human pin
    when one of them is pinned.

    :return: ``(annotations, verdicts, landed row indexes, by partition)``.
    """
    by_id = {anchor.batch_peak_id: anchor for anchor in anchors}
    partition_of = {ref.batch_peak_id: ref.partition for ref in refs}
    annotations: dict[str, Annotation] = {}
    verdicts: dict[str, EngineVerdict] = {}
    refused: dict[int, set[str]] = defaultdict(set)
    landed: set[int] = set()
    by_partition: Counter = Counter()
    for anchor_id, index in matched.items():
        anchor = by_id[anchor_id]
        if manual_pin_of(anchor) is not None:
            refused[index].add(REASON_CURATED)
            continue
        if anchor.isotopologue_of:
            refused[index].add(REASON_ISOTOPOLOGUE)
            continue
        landed.add(index)
        by_partition[partition_of[anchor_id] or PARTITION_UNNAMED] += 1
        row = rows[index]
        annotations[anchor_id] = Annotation(
            formula=row.formula,
            ion_formula=row.ion_formula,
            ionization_mechanism_id=row.ionization_mechanism_id,
            role=ROLE_M0,
            owner_batch_peak_id=None,
        )
        if (verdict := _verdict_of(row)) is not None:
            verdicts[anchor_id] = verdict
    for index, reasons in refused.items():
        if index not in landed:
            skipped[
                REASON_CURATED if REASON_CURATED in reasons else REASON_ISOTOPOLOGUE
            ] += 1
    return annotations, verdicts, landed, by_partition


async def _samples_of(anchors) -> list[str]:
    """The samples that hold a member of any of these anchors, sorted."""
    async with async_session() as session:
        return sorted(
            (
                await session.execute(
                    select(BatchPeakOccurrence.sample_item_id)
                    .where(BatchPeakOccurrence.batch_peak_id.in_(list(anchors)))
                    .distinct()
                )
            )
            .scalars()
            .all()
        )


async def run_batch_import(
    sample_batch_id: str,
    engine: str,
    tolerance_ppm: float,
    rows: Sequence[Any],
    mechanism_polarity: dict[str, str],
    user_id: Optional[int] = None,
    process_id: Optional[str] = None,
    parent_id: Optional[str] = None,
) -> dict:
    """Land the engine's rows on the batch ledger: match, measure, recompute.

    :param sample_batch_id: The batch.
    :param engine: The engine's normalized name; recorded as the source of the
        registry entries this import creates, and on every member it re-points.
    :param tolerance_ppm: The m/z match tolerance.
    :param rows: The validated rows (``BatchImportRow``).
    :param mechanism_polarity: Mechanism id -> polarity, from validation.
    :return: The counts the run's summary records.
    """
    anchors, polarity_by_mode = await _batch_anchors(sample_batch_id)
    refs = [
        AnchorRef(
            a.batch_peak_id,
            a.mz,
            polarity_by_mode.get(a.ionization_mode_id),
            instrument_type_of(a.intensity_variable),
        )
        for a in anchors
    ]
    matched, unmatched = match_rows_to_anchors(
        rows, refs, tolerance_ppm, mechanism_polarity
    )
    skipped: Counter = Counter(unmatched.values())
    annotations, verdicts, landed, by_partition = _land(
        rows, matched, anchors, refs, skipped
    )
    counts: dict[str, Any] = {
        "rows": len(rows),
        "anchors": len(anchors),
        "anchors_matched": len(annotations),
        "rows_landed": len(landed),
        # The landings each instrument type's anchors took: in a mixed batch a
        # row lands once per partition, so these add up to anchors_matched.
        "anchors_matched_by_instrument_type": dict(sorted(by_partition.items())),
        "members_measured": 0,
        "samples_rescored": 0,
        "samples_failed": 0,
        "rows_skipped": sum(skipped.values()),
        "rows_skipped_by_reason": dict(sorted(skipped.items())),
        "mz_tolerance_ppm": tolerance_ppm,
        "engine_verdicts": 0,
        "engine_verdicts_withheld": 0,
    }
    if not annotations:
        # Nothing landed, and still the ledger is this import's: an earlier
        # import's verdicts come off.
        await write_engine_verdicts(sample_batch_id, {})
        return counts

    sample_ids = await _samples_of(annotations)
    # The ledger's own bands tier what the measurement finds, as the search's do.
    config = PeakAssignmentConfig()
    reports = process_id is not None
    total = len(sample_ids)
    walked_the_batch = False
    try:
        for step, sample_item_id in enumerate(sample_ids):
            if reports:
                await send_progress_user_notification(
                    _progress(
                        sample_batch_id,
                        step,
                        total,
                        "Measuring the imported compositions, sample "
                        f"{step + 1}/{total}.",
                        user_id,
                        process_id,
                        parent_id,
                    )
                )
            try:
                counts["members_measured"] += await _propagate_to_sample(
                    sample_batch_id,
                    sample_item_id,
                    annotations,
                    config,
                    only_unassigned=False,
                    source=engine,
                    engine=engine,
                )
                counts["samples_rescored"] += 1
            except Exception:  # noqa: BLE001 - one bad sample must not abort the import
                # The rows have already matched their anchors; what fails here is
                # measuring them in one sample, which says nothing about the rest.
                # Logged with the traceback: the caller only ever sees a count.
                counts["samples_failed"] += 1
                runtime.logger.exception(
                    "Measuring the imported compositions failed for sample "
                    f"'{sample_item_id}'."
                )
        walked_the_batch = True
    finally:
        # In a finally for the reason `backfill_sample_batch_peaks` sets out at
        # length: every sample above has COMMITTED its members while the anchors
        # still describe the members they had before, and nothing else will fix
        # them. The vector is cancellation, which walks past the per-sample
        # `except` arm above because it is a BaseException.
        try:
            await recompute_batch_consensus(sample_batch_id, set(annotations))
        except Exception:
            if walked_the_batch:
                raise
            # Already unwinding. Raising here would REPLACE the exception that
            # interrupted the loop - a CancelledError above all, which has to
            # reach the caller as a cancellation and not as a database error.
            runtime.logger.exception(
                "The batch import was interrupted and its deferred consensus "
                f"pass then failed for batch '{sample_batch_id}'. The anchors "
                "its committed samples touched still describe their previous "
                "members; rebuilding the ledger recomputes them."
            )
        finally:
            # Every batch stage reads the members measured above, which are
            # committed whether or not the walk finished, so every stage is
            # stale until it runs on them. Never raises.
            await mark_batch_stale(sample_batch_id, REASON_IMPORT)
    # After the recompute, so each verdict is checked against the identity the
    # ledger now shows for its anchor.
    (
        counts["engine_verdicts"],
        counts["engine_verdicts_withheld"],
    ) = await write_engine_verdicts(sample_batch_id, verdicts)
    return counts


def import_outcome(counts: dict, sample_batch_id: str, engine: str) -> dict:
    """The controller result the background-task decorator reports from."""
    notification_data = {"sample_batch_id": sample_batch_id}
    skipped = counts.get("rows_skipped_by_reason") or {}
    skipped_text = (
        " Skipped: "
        + ", ".join(f"{n} {reason.replace('_', ' ')}" for reason, n in skipped.items())
        + "."
        if skipped
        else ""
    )
    if not counts["anchors_matched"]:
        return {
            "status": "partial",
            "message": (
                f"No row of the {engine} import landed on a batch peak within "
                f"{counts['mz_tolerance_ppm']} ppm.{skipped_text}"
            ),
            "data": counts,
            "_notification_data": notification_data,
        }
    # A sample that raised is reported rather than left to the log: the counts
    # are otherwise indistinguishable from an import that simply reached fewer
    # samples, and that sample's members carry none of the imported identities.
    failed = counts.get("samples_failed", 0)
    failed_text = (
        f" {failed} sample{'s' if failed != 1 else ''} could not be measured "
        f"and {'were' if failed != 1 else 'was'} skipped."
        if failed
        else ""
    )
    # A mixed batch says what each instrument type took: a row lands on an
    # anchor of each, so the rows that landed are fewer than the anchors.
    by_type = counts.get("anchors_matched_by_instrument_type") or {}
    by_type_text = (
        " Batch peaks per instrument type: "
        + ", ".join(f"{name} {n}" for name, n in by_type.items())
        + "."
        if len(by_type) > 1
        else ""
    )
    return {
        "status": "partial" if failed else "success",
        "message": (
            f"Imported {engine}: {counts['rows_landed']} of {counts['rows']} row"
            f"{'s' if counts['rows'] != 1 else ''} landed on a batch peak, and "
            f"{counts['members_measured']} member peak"
            f"{'s' if counts['members_measured'] != 1 else ''} across "
            f"{counts['samples_rescored']} sample"
            f"{'s' if counts['samples_rescored'] != 1 else ''} measured against "
            f"them.{by_type_text}{skipped_text}{failed_text}"
        ),
        "data": counts,
        "_notification_data": notification_data,
    }


async def perform_batch_import(
    sample_batch_id: str,
    batch_peak_run_id: str,
    engine: str,
    tolerance_ppm: float,
    rows: Sequence[Any],
    mechanism_polarity: dict[str, str],
    user_id: Optional[int] = None,
    process_id: Optional[str] = None,
    parent_id: Optional[str] = None,
) -> dict:
    """The import as the batch run the route opened: closed as completed with
    the counts, or as failed with the error, the live ledger then holding
    whatever the import wrote before it stopped."""
    try:
        counts = await run_batch_import(
            sample_batch_id,
            engine,
            tolerance_ppm,
            rows,
            mechanism_polarity,
            user_id=user_id,
            process_id=process_id,
            parent_id=parent_id,
        )
    except Exception as exc:
        # A close that fails too does not take the import's error's place.
        await close_shielded(
            fail_run(
                sample_batch_id, batch_peak_run_id, f"{type(exc).__name__}: {exc}"
            ),
            f"import run '{batch_peak_run_id}' as failed",
        )
        raise
    await complete_run(sample_batch_id, batch_peak_run_id, summary=counts)
    return import_outcome(counts, sample_batch_id, engine)


@api_controller_background_task(
    success_notification_rooms=["sample_batch_id"],
    success_reload=[("peak_assignment", "sample_batch_id")],
    error_notification_rooms=["sample_batch_id"],
)
async def import_batch_run(
    sample_batch_id: str,
    batch_peak_run_id: str,
    engine: str,
    tolerance_ppm: float,
    rows: Sequence[Any],
    mechanism_polarity: dict[str, str],
    independent_transaction: bool = False,
    user_id: Optional[int] = None,
    process_id: Optional[str] = None,
    parent_id: Optional[str] = None,
) -> dict:
    """Land an external engine's batch-level rows on the batch ledger as the
    run the route opened. Emits ``peak_assignment_reload`` on completion so the
    ledgers and the run selector refresh."""
    return await perform_batch_import(
        sample_batch_id,
        batch_peak_run_id,
        engine,
        tolerance_ppm,
        rows,
        mechanism_polarity,
        user_id=user_id,
        process_id=process_id,
        parent_id=parent_id,
    )
