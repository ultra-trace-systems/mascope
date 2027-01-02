"""
Controller for sample files auto-processing pipeline.

Handles automated creation of ACQUISITION datasets, batches, and sample items, and matching the samples.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import and_, delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

import mascope_file.name as m_name
from mascope_backend.acquisition_record import declared_ionization
from mascope_backend.api.controllers.calibration.calibration_controller import (
    BeforeApply,
    ClearedMzCalibration,
    calibration_mz_calibrate_sample,
    calibration_mz_transfer,
    is_unfitted_record,
    reset_mz_calibration,
    restore_mz_calibration,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    calibration_params_factory,
)
from mascope_backend.api.controllers.calibration.lib.tof_calibration_transfer import (
    transfer_note,
)
from mascope_backend.api.controllers.dataset.acquisition.service import (
    get_acquisition_dataset,
)
from mascope_backend.api.controllers.match.match_controller import (
    match_compute_sample,
    rematch_samples,
)
from mascope_backend.api.controllers.sample.batches.sample_batches_controller import (
    get_or_create_acquisition_batch,
)
from mascope_backend.api.controllers.sample.batches.status.service import (
    update_sample_batch_status,
)
from mascope_backend.api.controllers.sample.files.process.bindings import (
    Declined,
    MethodRouting,
    learn_method_bindings,
    resolve_modes_by_method_binding,
    routes_on_method_binding,
)
from mascope_backend.api.controllers.sample.files.process.census import (
    fragmentation_polarities,
    may_record_ms1_scans_of,
    ms1_polarities,
    records_only_fragmentation_scans,
)
from mascope_backend.api.controllers.sample.files.process.detection import (
    PolarityBinding,
    record_chemistry_detection,
)
from mascope_backend.api.controllers.sample.files.process.ms2_parts import (
    file_fragmentation_scans,
    filed_sentence,
)
from mascope_backend.api.controllers.sample.files.process.peaks import (
    redetect_peaks,
    redetection_decision,
)
from mascope_backend.api.controllers.sample.files.process.status import (
    carried_calibration_note,
    claim_for_processing,
    compose_detail,
    overlap_readings_note,
    pooled_streams_note,
    read_pooled_reagents_note,
    read_scan_streams,
    read_store_stitch,
    record_processing_status,
)
from mascope_backend.api.controllers.sample.files.process.streams import (
    StreamRows,
    kept_rows_note,
    read_store_streams,
    stale_store_note,
    sync_stream_rows,
)
from mascope_backend.api.controllers.sample.items.sample_items_controller import (
    create_sample_items,
)
from mascope_backend.api.controllers.sample.lib.fetch_affected_sample_data import (
    fetch_affected_sample_data,
)
from mascope_backend.api.controllers.sample.lib.sample_file_fetch import (
    fetch_sample_file,
)
from mascope_backend.api.lib.api_features import (
    api_controller,
    api_controller_background_task,
)
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    is_expected_client_error,
    raise_api_warning,
)
from mascope_backend.api.models.sample.batches.config import sample_batch_config
from mascope_backend.api.models.sample.batches.sample_batch_pydantic_model import (
    SampleBatchCreate,
)
from mascope_backend.api.models.sample.files.config import ProcessingStatus
from mascope_backend.api.models.sample.items.sample_item_pydantic_model import (
    AcquisitionItemCreate,
)
from mascope_backend.api.new.ionization.modes.util import (
    NoTokenMatchError,
    one_mode_per_polarity,
    resolve_ionization_modes_by_declaration,
    resolve_ionization_modes_by_tokens,
)
from mascope_backend.api.new.ionization.modes.versions import (
    bring_batch_collections_current,
    current_versions,
)
from mascope_backend.api.new.ms2.inventory import write_ms2_inventory
from mascope_backend.api.new.peak_assignments.member_removal import (
    read_members_going,
    settle_batch_peaks,
)
from mascope_backend.api.new.peak_assignments.service import (
    auto_assign_sample_peaks,
)
from mascope_backend.binding_rungs import BindingRung
from mascope_backend.db import (
    Dataset,
    IonizationMode,
    MethodBinding,
    SampleBatch,
    SampleFile,
    SampleItem,
    Workspace,
    async_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.db.retry import is_connection_error
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import (
    UserNotification,
    emit_user_notification,
)
from mascope_backend.socket.records.service import (
    emit_record_deleted,
)
from mascope_runtime.logging import SENTRY_FINGERPRINT
from mascope_signal.ms2_store import refresh_ms2_store


#: How many attempts the automatic calibration makes on an Orbitrap file
#: before it gives up, the m/z error tolerance doubling from one to the next
#: (:func:`widen_mz_error_tolerance`): 5 to 320 ppm. Chosen when TOF files
#: were retried too, for a last TOF tolerance near 1000 ppm. A TOF file gets
#: one attempt (:func:`calibration_attempts`).
CALIBRATION_ITERATIONS = 7

#: ApiException status codes a wider m/z error tolerance can actually clear.
#: 200/207 are the fit warnings, where the spectrum did not yield enough
#: matching calibration peaks ("Not enough calibration peaks", "No calibration
#: peaks found"); 422 is a degenerate fit - a zero polynomial coefficient -
#: which more matches can also resolve. Any other status is a fault (missing
#: calibration collection, database failure) that retrying cannot improve.
#: Note this also excludes the transient _RECOVERABLE_STATUS_CODES below:
#: calibrate_with_retry swallows rather than re-raises, so a pool timeout
#: during calibration leaves the sample uncalibrated instead of reaching the
#: pipeline-level retry.
RETRYABLE_CALIBRATION_STATUS = (200, 207, 422)

#: Detached background work this module owns: the auto-processing pipelines
#: started by :func:`spawn_auto_process_sample_file`, and the fire-and-forget
#: rematch task each completed pipeline spawns. asyncio only keeps weak
#: references, so an unreferenced task can be garbage-collected mid-run; the
#: done-callback below also surfaces failures that would otherwise die as
#: unretrieved exceptions. :func:`drain_auto_process_tasks` drains this set at
#: shutdown, so anything added here is work a restart has to account for.
_background_tasks: set[asyncio.Task] = set()

#: Set once this worker has begun shutting down. A pipeline waiting out a retry
#: backoff watches it and gives up at once rather than sleeping through the
#: drain's whole budget, and cancellations are reported more quietly while it is
#: set (see :func:`_report_cancelled`). Never cleared: shutdown is terminal for
#: the process, and the tests that exercise it reset it explicitly.
_shutdown = asyncio.Event()


def _report_cancelled(sample_file_id: str, when: str) -> None:
    """Report a cancelled pipeline at a level that matches its cause.

    Cancellation during a shutdown drain is expected and arrives in bulk - one
    per file still queued behind the ingest gate - and the error-monitoring
    sink turns every ERROR into an event, so an ERROR per file sends one for
    every file in an interrupted burst. The drain reports the count itself as
    a single error; the per-file detail stays at INFO, where the worker log
    still records exactly which files were truncated.

    A cancellation outside a drain is a fault - nobody asked for it - and keeps
    the ERROR that makes it visible.

    :param sample_file_id: File whose pipeline was cancelled.
    :param when: Phrase naming the point it was cancelled at.
    """
    _log_cancellation(
        f"Auto-processing of sample file {sample_file_id} was cancelled "
        f"{when}; it will have no matched peaks"
    )


def _log_cancellation(message: str) -> None:
    """Log a cancellation at INFO during a drain, ERROR otherwise.

    See :func:`_report_cancelled` for why the level moves.

    :param message: The already-formatted description of what was cancelled.
    """
    if _shutdown.is_set():
        runtime.logger.info(message)
    else:
        runtime.logger.error(message)


def _report_given_up(sample_file_id: str, attempts: int, error: Exception) -> None:
    """Report a pipeline that stopped for good, at a level that matches its cause.

    The file is named at INFO whatever the cause. Nothing downstream says which
    file it was: the sample_file row stays, its batch still settles ``ready``,
    and the only trace is an absence - no matched peaks, and no sample items
    either when a retry had already cleared the partial ones.

    Only an ApiException can also need an ERROR here. Anything else still
    reaches the background-task decorator, whose ``process_exception`` logs it
    at the level its class deserves - with the traceback when it is a fault -
    so an ERROR here would report the same incident twice. An ApiException
    passes the decorator unlogged, and is classified on the terms the rest of
    the API uses (:func:`is_expected_client_error`). A routine outcome - a
    raised warning, such as an m/z calibration the match gate will not accept,
    or a 4xx such as a file deleted mid-run - stays at INFO: the decorator
    still hands it to the user, and it is nothing an operator can act on.

    A fault's ERROR names neither the file nor the error, which the INFO line
    carries: the same fault on every queued file reads the same. Error
    monitoring would group it by this call site; it is grouped by status code
    instead, so distinct faults stay in issues of their own.

    :param sample_file_id: File whose pipeline gave up.
    :param attempts: Attempts spent, the last one included.
    :param error: What the last attempt raised.
    """
    runtime.logger.info(
        f"Auto-processing gave up on sample file {sample_file_id} after "
        f"{attempts} attempt(s); it will have no matched peaks: {error}"
    )
    if not isinstance(error, ApiException) or is_expected_client_error(
        error, error.status_code
    ):
        return
    runtime.logger.bind(
        **{SENTRY_FINGERPRINT: [f"auto-process-gave-up:{error.status_code}"]}
    ).error(
        f"Auto-processing gave up on a sample file after {attempts} attempt(s) "
        f"(status {error.status_code}); it will have no matched peaks. The file "
        "and the cause are named at INFO in this worker's log"
    )


def _observe_background_task(task: asyncio.Task) -> None:
    """Log the failure of a background task and release its reference."""
    _background_tasks.discard(task)
    if task.cancelled():
        return
    exception = task.exception()
    if exception is not None:
        runtime.logger.opt(exception=exception).error(
            f"Background task '{task.get_name()}' failed"
        )


# Upper bound on auto-processing pipelines running concurrently in this
# worker. Each pipeline opens several database sessions in turn (batch
# get-or-create, calibration, matching), so an unbounded ingest burst - e.g.
# a whole folder of raw files converted back to back - stacks enough
# concurrent sessions to exhaust the worker's connection pool (pool_size +
# max_overflow), and everything that then waits longer than pool_timeout dies
# with "QueuePool limit reached, connection timed out": the converter's API
# calls fail (files quarantined) and pipelines die between sample_file and
# sample items. Excess files wait here and are processed as slots free up.
_AUTO_PROCESS_CONCURRENCY = 3
_auto_process_gate = asyncio.Semaphore(_AUTO_PROCESS_CONCURRENCY)

# Auto-processing runs as a fire-and-forget background task, so a failed
# pipeline has no caller to retry it and the file is silently lost (converted
# but never producing sample items). Transient infrastructure congestion -
# pool starvation in this worker (SQLAlchemy timeout / 503) or a briefly
# unreachable dependency (502/504) - is retried with growing delays; anything
# else (validation errors, missing records, data corruption) would fail
# identically on every attempt and is raised immediately.
_AUTO_PROCESS_RETRIES = 3
_AUTO_PROCESS_RETRY_DELAYS_S = (30, 60, 120)
_RECOVERABLE_STATUS_CODES = {502, 503, 504}


def _is_recoverable_error(exc: Exception) -> bool:
    """Whether a failed auto-process attempt is worth retrying.

    Nested controllers wrap a database they could not reach (pool starvation,
    a refused or lost connection) into ApiException 503, and dependency
    outages into 502/504. Database errors from direct session use in this
    module surface unwrapped, a refusal at connect as asyncpg's own exception:
    :func:`~mascope_backend.db.retry.is_connection_error` names them.
    """
    if isinstance(exc, ApiException):
        return exc.status_code in _RECOVERABLE_STATUS_CODES
    return is_connection_error(exc)


#: What a person can do for a file that needs a chemistry, besides naming
#: it after a mode's token.
CHOOSE_CHEMISTRY = "Or choose its chemistry in Raw files."


def choose_ionization_modes(
    sample_file: SampleFile, ionization_modes: list[IonizationMode]
) -> list[IonizationMode]:
    """The chosen modes that apply to a file: one for each polarity it holds.

    Modes are chosen for several files at once, so a mode of a polarity the
    file does not hold is passed over for that file rather than refused.

    :param sample_file: The file to bind.
    :param ionization_modes: The modes chosen for it.
    :raises ValueError: When a polarity of the file has no chosen mode, or
        more than one.
    :return: One mode per polarity of the file, in the file's polarity order.
    """
    chosen, problems = one_mode_per_polarity(sample_file, ionization_modes)
    if problems:
        raise ValueError(
            f"The chosen ionization modes must include one per polarity of file "
            f"{sample_file.filename}, but {'; '.join(problems)}"
        )
    return chosen


async def current_ionization_modes(
    ionization_mode_ids: list[str],
) -> dict[str, IonizationMode]:
    """The current version of the ionization mode each id names.

    Everything that reads these binds a file - a person's choice, the modes a
    bind handed on, the modes a re-processed file's items held - and a file is
    bound under its setup as it stands, so an id of a version an edit has
    replaced answers its successor.

    :return: Each id's current version, keyed by the id given.
    :raises ValueError: When an id names no mode, or a mode none of whose
        versions is current.
    """
    async with async_session() as session:
        current = await current_versions(session, ionization_mode_ids)
    missing = {
        mode_id for mode_id in ionization_mode_ids if current.get(mode_id) is None
    }
    if missing:
        raise ValueError(f"No ionization mode has the id {', '.join(sorted(missing))}")
    return current


async def fetch_ionization_modes(
    ionization_mode_ids: list[str],
) -> list[IonizationMode]:
    """The current versions of the ionization modes with these ids, each once.

    :raises ValueError: When an id names no mode.
    """
    current = await current_ionization_modes(ionization_mode_ids)
    return list({mode.ionization_mode_id: mode for mode in current.values()}.values())


def _pipeline_item():
    """Whether a sample item is one auto-processing made for its file.

    An ACQUISITION item in an ACQUISITION batch of an ACQUISITION dataset in a
    system workspace: an instrument's year-dataset, where the pipeline files
    its samples (``get_acquisition_dataset``). No one of these says it alone.
    A person can create an ACQUISITION-typed item in a batch of their own.
    ``is_system`` also marks the "System Workspace" an older deployment's
    datasets were moved into, and a dataset a person creates in an
    instrument's workspace is in a system workspace too. Those datasets are
    ANALYSIS datasets, and an ACQUISITION batch is refused in one.
    """
    return and_(
        SampleItem.sample_item_type == "ACQUISITION",
        SampleItem.sample_batch_id.in_(
            select(SampleBatch.sample_batch_id)
            .join(Dataset, Dataset.dataset_id == SampleBatch.dataset_id)
            .join(Workspace, Workspace.workspace_id == Dataset.workspace_id)
            .where(
                SampleBatch.sample_batch_type == "ACQUISITION",
                Dataset.dataset_type == "ACQUISITION",
                Workspace.is_system.is_(True),
            )
        ),
    )


@dataclass(frozen=True)
class ItemProvenance:
    """How an ACQUISITION item's chemistry was decided.

    ``bound_by`` is the rung and ``method_binding_id`` the binding row where
    that rung is the method. Both None is a real answer, not a missing one:
    it is what an item created before this was recorded says, and what a mode
    kept from such an item carries forward.
    """

    bound_by: BindingRung | None = None
    method_binding_id: str | None = None


@dataclass(frozen=True)
class KeptModes:
    """The modes a file's own samples hold, to re-process it under them.

    A file no token binds keeps the modes its samples were made under, and
    so does one a person chose the chemistry of, whatever binds it
    (:func:`_chosen_by_a_person`) - and with them how each was bound, because
    copying a mode forward is nobody's decision. The rung stays the one that
    decided it in the first place: a token, a person, or nothing at all.
    """

    mode_ids: list[str]
    provenance: dict[str, ItemProvenance]


async def _acquisition_item_provenance(
    sample_file_id: str,
) -> dict[str, ItemProvenance]:
    """The modes auto-processing made a file's samples under, and how.

    One entry per mode. Every item of one mode is created in one pass under
    one rung, so there is nothing to choose between them - but a windowed
    file will have several per mode once phase 6 cuts them, so the order is
    fixed here rather than left to the planner and the first item answers for
    its mode.
    """
    async with async_session() as session:
        items = (
            await session.execute(
                select(
                    SampleItem.ionization_mode_id,
                    SampleItem.bound_by,
                    SampleItem.method_binding_id,
                )
                .where(
                    SampleItem.sample_file_id == sample_file_id,
                    _pipeline_item(),
                    SampleItem.ionization_mode_id.is_not(None),
                )
                .order_by(SampleItem.sample_item_id)
            )
        ).all()
    held: dict[str, ItemProvenance] = {}
    for mode_id, bound_by, method_binding_id in items:
        held.setdefault(mode_id, ItemProvenance(bound_by, method_binding_id))
    return held


async def _pipeline_item_count(sample_file_id: str) -> int:
    """How many samples auto-processing made for a file, whatever their mode.

    Asked beside :func:`_acquisition_item_provenance`, which leaves out an
    item with no mode. ``sample_item.ionization_mode_id`` is ``ON DELETE SET
    NULL``, so a file whose mode was deleted since still has its samples and
    none of them answers there: it reads as a file with no samples, and is
    not one where the question is what a run would clear.
    """
    async with async_session() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(SampleItem)
            .where(
                SampleItem.sample_file_id == sample_file_id,
                _pipeline_item(),
            )
        )
    return count or 0


def _failure_detail(exc: BaseException) -> str:
    """What a person is told about the error that stopped a pipeline.

    The detail is served to everyone who can list the file, so it carries an
    error's own text only where the API already writes that text for its
    user: an ApiException's user message, and a ValueError, the API's
    client-class error. Any other error is a fault whose text can hold SQL
    with its bound parameters, pool internals or file paths. For those the
    detail names only the kind of failure, as ``process_exception`` does for
    the notification, and the worker's log names the file and the error.
    """
    if isinstance(exc, ApiException):
        return str(exc.user_message)
    if isinstance(exc, SQLAlchemyTimeoutError):
        return "The server was too busy to process the file. Process it again."
    if isinstance(exc, SQLAlchemyError):
        return "A database operation failed while the file was processed."
    if isinstance(exc, ValueError):
        return str(exc) or type(exc).__name__
    return "Processing stopped on an unexpected error."


#: How long a pipeline that gave up waits to record that it failed. A run that
#: gave up on pool starvation writes on the same starved pool, and must not
#: wait out the whole pool timeout for its report.
_FAILED_STATUS_TIMEOUT_S = 10


async def _record_failed(sample_file_id: str, error: Exception) -> None:
    """Record that a pipeline stopped for good on ``error``.

    Awaited inside the wrapper's ``except`` clause, where a cancellation would
    bypass that try's ``except asyncio.CancelledError``, so it is reported
    here, as the backoff wait reports its own. A write that does not finish in
    time leaves the file in its last in-progress status, which the next
    startup marks failed.

    :param sample_file_id: File whose pipeline gave up.
    :param error: What the last attempt raised.
    """
    try:
        await asyncio.wait_for(
            record_processing_status(
                sample_file_id, ProcessingStatus.FAILED, _failure_detail(error)
            ),
            timeout=_FAILED_STATUS_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        runtime.logger.info(
            f"Could not record within {_FAILED_STATUS_TIMEOUT_S}s that "
            f"auto-processing failed for sample file {sample_file_id}; it keeps "
            "its last status until a restart marks it failed"
        )
    except asyncio.CancelledError:
        _report_cancelled(sample_file_id, "while recording that it failed")
        raise


async def _modes_its_record_declares(
    sample_file: SampleFile,
) -> tuple[list[IonizationMode], str | None]:
    """Bind a file by the chemistry its acquisition record names.

    Rung 0 of the ladder (section 5.2 of the ingest design): the acquisition's
    own word, from the program that put the instrument in the mode, ahead of
    anything read off the file's name.

    A declaration that names no mode here does not park the file. It is one
    rung that did not answer, and the rungs below get their turn: a control
    program configured with a token this server does not use is a
    configuration to fix, and until it is, the file is bound as it would
    have been with no record at all. It is not bound in silence, though. What
    the declaration said goes into the file's status and stays there: beside
    the reason it parked, or in every status the run records from the one
    that says what bound it. The case that matters is the one where the two
    disagree, a record that says bromide on a file whose name still says
    nitrate, and whoever opens that file reads the status its run ended on.

    :param sample_file: The file to bind.
    :return: One mode per polarity and None when the record binds it; no
        modes and None when it has no record, or the record names no
        chemistry; no modes and a sentence when it names one that binds
        nothing here.
    :rtype: tuple[list[IonizationMode], str | None]
    """
    if getattr(sample_file, "acquisition_id", None) is None:
        # No record: the identifier is written with it, and is on the row
        # the pipeline already holds. Most files have none, and are spared
        # the query.
        return [], None
    async with async_session() as session:
        record = await session.scalar(
            select(SampleFile.acquisition).where(
                SampleFile.sample_file_id == sample_file.sample_file_id
            )
        )
    declared = declared_ionization(record)
    if declared is None:
        return [], None
    modes, unanswered = await resolve_ionization_modes_by_declaration(
        sample_file, declared
    )
    if unanswered is None:
        return modes, None
    return [], (
        f"Its acquisition record names the chemistry '{declared}', but {unanswered}"
    )


def _chosen_by_a_person(kept: KeptModes | None) -> bool:
    """Whether the modes a file's samples have are a person's choice.

    Re-processing, and processing on request, decide what a run is started
    with before anything of the file is cleared. A file a person chose the
    chemistry of starts with what they chose, ahead of everything the
    pipeline would ask: neither its acquisition record nor its name is read.

    **Why ahead of both.** A record is stored as it was sent and cannot be
    corrected, so choosing by hand is the one way to overrule a record that
    names the wrong chemistry, and the choice has to outlast the next
    re-process. That does not depend on the file's name. Left to a name that
    carries a token, the file goes back through the pipeline's ladder, where
    the record is asked first: the choice is undone one step later than the
    check that stepped aside for it, and nothing says so. So the choice
    stands until a person chooses again (:func:`bind_sample_files`), which
    is also the way back to what the record or the name would bind.

    **Every kept mode has to be a choice.** Samples the record itself bound,
    a token since renamed, and ones older than the record of how they were
    bound are nobody's choice, and such a file is asked for its record and
    its name again. So is a file whose chosen mode was deleted since:
    :func:`_kept_modes` gives none for it.

    :param kept: What :func:`_kept_modes` gives for the file.
    """
    return kept is not None and all(
        held.bound_by == "explicit" for held in kept.provenance.values()
    )


def _beside_the_declaration(undeclared: str | None, reason: str) -> str:
    """A parking reason, after what the file's record said and could not bind.

    :param undeclared: The sentence from :func:`_modes_its_record_declares`,
        or None when the record was not in question.
    :param reason: What the rungs below found.
    """
    if undeclared is None:
        return reason
    return f"{undeclared.rstrip('.')}. {reason}"


def _declined_with_its_samples(no_token: NoTokenMatchError, declined: Declined) -> str:
    """Why a file with samples that its name and its method leave unbound is
    left as it is, before :func:`_beside_the_declaration`.

    The token rule's reason, then the method's, with the remedy of the guard
    that declined: it differs per guard, as it does in the run's own park.

    :param no_token: What the token rule found in the file's name.
    :param declined: What the method rung said.
    """
    return (
        f"{str(no_token).rstrip('.')}. The ionization modes its samples "
        "were made under no longer bind it, and its acquisition method "
        f"does not say either: {declined.reason}. {declined.remedy} "
        "It was left as it is."
    )


def _bound_detail(ionization_modes: list[IonizationMode], rung: str) -> str:
    """Name the modes a file was bound to, and what bound it.

    Read by whoever is looking at the file in Raw files, so it says which rung
    answered. Each gets its own sentence. A person's choice has to: it stands
    ahead of a token in the file's name, so the sentence is what tells
    someone who fixed the tokens and re-processed why this file did not
    follow them, and the run carries it to the status it ends on. A mode
    kept from the file's own samples that nobody chose says only that no
    file name chose it.

    :param ionization_modes: The modes it bound to, one per polarity.
    :param rung: What bound it this run - "declared", "token", "method",
        "explicit" or "kept".
    """
    names = " and ".join(
        f"'{mode.ionization_mode_name}' ({mode.ionization_mode_polarity})"
        for mode in ionization_modes
    )
    if rung == "declared":
        return f"Bound to {names} by its acquisition record."
    if rung == "method":
        return f"Bound to {names} by its acquisition method."
    if rung == "explicit":
        return f"Bound to {names} as chosen by hand."
    if rung != "token":
        return f"Bound to {names} without a file-name token."
    tokens = "token" if len(ionization_modes) == 1 else "tokens"
    return f"Bound by file-name {tokens} to {names}."


#: What the status of a parked file says when an earlier run made samples
#: for it: ``needs_chemistry`` alone reads as a file with none.
_SAMPLES_KEPT = "Its samples, from an earlier run, were left as they were."


async def _park_needing_chemistry(
    sample_file: SampleFile,
    reason: str,
    streams_note: str | None,
    cleared_by_this_run: bool,
    *,
    scan_streams: list[dict] | None,
) -> dict:
    """Leave a file that binds to no ionization mode waiting for a chemistry.

    Nothing has failed: the file is converted and stored, and only a person
    can say which chemistry it was acquired under. It gets no new samples
    until then. Its status says so, which keeps it for the people answerable
    for the instrument (``api/new/notifications``), and the run reports a
    warning rather than an error.

    A run binds a file before it clears anything of it, so a file an earlier
    run made samples for keeps them, and the m/z calibration they were
    matched on. Its status is ``needs_chemistry`` all the same - the file
    needs one, and choosing it rebuilds the file - and says beside the
    reason that the samples it has are the earlier run's.

    Not the samples an earlier attempt of this same run made. That attempt
    bound the file, cleared it, made its samples and failed on a retryable
    error before they were calibrated and matched; this one finds the file
    bound to nothing - a chosen mode deleted, or a token renamed, during the
    backoff. Those samples are partial, nobody's earlier run, so they are
    cleared here as the next attempt that bound the file would have cleared
    them, and nothing is said of them.

    :param sample_file: The file.
    :param reason: What the routing found.
    :param streams_note: The file's pooled-streams note, if any.
    :param cleared_by_this_run: An earlier attempt of this run cleared the
        file, so the samples it has are that attempt's.
    :param scan_streams: The file's scan-stream census, which says what its
        polarities' scans recorded.
    :return: The run's result.
    """
    reason = reason.strip().rstrip(".") + "."
    # What the spectrum names, stored with nothing beside it: no rung bound
    # the file. Rung 5 suggests it on a parked file once it is measured; for
    # now it is an audit (section 5.4) and the status says nothing of it.
    await record_chemistry_detection(
        sample_file, scan_streams, ms1_polarities(scan_streams, sample_file.polarity)
    )
    if cleared_by_this_run:
        await _delete_partial_acquisition_items(sample_file.sample_file_id)
        kept = None
    else:
        kept = (
            _SAMPLES_KEPT
            if await _pipeline_item_count(sample_file.sample_file_id)
            else None
        )
    # The detail is the file's own reason; Raw files, where it is read, says
    # what to do about it.
    await record_processing_status(
        sample_file.sample_file_id,
        ProcessingStatus.NEEDS_CHEMISTRY,
        compose_detail(reason, kept, streams_note),
    )
    # INFO: a data condition a person resolves, not a fault
    runtime.logger.info(
        f"Sample file '{sample_file.filename}' needs a chemistry: {reason}"
    )
    return {
        "status": "parked",
        "message": " ".join(filter(None, (reason, CHOOSE_CHEMISTRY, kept))),
        "_notification_data": {
            "affected_sample_batch_ids": [],
            "affected_sample_item_ids": [],
            "instrument": sample_file.instrument,
            "sample_file_id": sample_file.sample_file_id,
        },
    }


async def _file_without_chemistry(
    sample_file: SampleFile,
    dataset_id: str,
    polarities: list[str],
    streams_note: str | None,
    note: str | None = None,
) -> dict:
    """File an acquisition of fragmentation scans alone, which nothing binds.

    Such a file needs no chemistry. A chemistry is what a file's MS1 peaks are
    calibrated, matched and assigned under, and this one records no MS1 scans,
    so no peaks were detected and there is nothing to do under any mode. So it
    does not wait for one: each polarity that holds fragmentation scans gets
    an MS2 sample in the day's MS2 batch (``process/ms2_parts.py``), which its
    MS2 data is read through, and the file is ``done``.

    A file with MS1 scans never comes here. It waits for its chemistry
    (:func:`_park_needing_chemistry`), MS2 scans or not. Nor does a
    file whose name is ambiguous - tokens of two modes of one polarity, or
    of one polarity of a file that holds both: that is a configuration to
    fix, and the file parks on it as any file does.

    Why nothing bound it is not news for such a file - most carry no token -
    and is left out of its status. What is kept is what a person may still
    want to fix although the file needs nothing from them: an acquisition
    record that names a chemistry no mode here answers to, or a chemistry
    chosen for the file that binds it no longer. It follows the sentence
    that says where the file was filed, as such a note follows what bound a
    bound file.

    The caller clears what an earlier run left before it files, as a run that
    binds a file clears it before making its samples (``clear_earlier_run``):
    an MS2 part an earlier run filed is replaced, not doubled. A fault while
    filing ends the run as a fault in any other stage does, and the
    pipeline retries a transient one, whose attempt clears again first.

    :param sample_file: The file.
    :param dataset_id: Its instrument's ACQUISITION dataset.
    :param polarities: The polarities to file, from
        :func:`fragmentation_polarities`.
    :param streams_note: The file's pooled-streams note, if any.
    :param note: What a person may want to fix about the file, if anything.
    :return: The run's result.
    """
    ms2_parts, ms2_batches = await file_fragmentation_scans(
        sample_file, dataset_id, polarities
    )
    filed = filed_sentence(ms2_batches)
    detail = (
        f"{filed[0].upper()}{filed[1:]}. It records no MS1 scans, so no peaks "
        "were detected and there is nothing to calibrate, match or assign."
    )
    await record_processing_status(
        sample_file.sample_file_id,
        ProcessingStatus.DONE,
        compose_detail(
            detail, None if note is None else f"{note.rstrip('.')}.", streams_note
        ),
    )
    # INFO: what the acquisition recorded, not a fault
    runtime.logger.info(
        f"Sample file '{sample_file.filename}' holds fragmentation scans "
        f"only: {filed} without a chemistry"
    )
    return {
        "message": f"{sample_file.filename} was {filed} without a chemistry.",
        "data": ms2_parts,
        "_notification_data": {
            "affected_sample_batch_ids": [
                batch.get("sample_batch_id") for batch in ms2_batches
            ],
            "affected_sample_item_ids": [part["sample_item_id"] for part in ms2_parts],
            "instrument": sample_file.instrument,
            "sample_file_id": sample_file.sample_file_id,
        },
    }


def _calibration_failure_detail(mz_calibration: dict | None) -> str:
    """Say what is wrong with a file's m/z calibration record.

    Reads the record calibration left on the file: a failed fit carries its
    error, a fit below the quality bar its reasons.
    """
    record = mz_calibration or {}
    if record.get("status") == "failed":
        error = str(record.get("error") or "").strip().rstrip(".")
        return (
            f"The m/z calibration failed: {error}."
            if error
            else "The m/z calibration failed."
        )
    issues = [
        str(issue.get("message", "")).strip()
        for issue in record.get("quality_issues") or []
        if isinstance(issue, dict) and issue.get("message")
    ]
    if record.get("status") == "poor" and issues:
        return f"The m/z calibration is below the quality bar: {' '.join(issues)}"
    return "The file's m/z calibration is not verified."


def _is_verified_record(mz_calibration: dict | None) -> bool:
    """Whether matching accepts a file's m/z calibration record.

    The verified gate of ``match_compute_sample``, which refuses every other
    record with a raised warning: no record means the acquisition axis, which
    is accepted, and any record must say it was verified. A TOF file's
    converter record never does (see ``is_unfitted_record``).
    """
    return mz_calibration is None or bool(mz_calibration.get("verified", False))


@dataclass(frozen=True)
class CalibrationOutcome:
    """How a sample's automatic m/z calibration ended.

    The reason travels with the outcome rather than being read back from the
    file's record, which does not always hold it: a failure never overwrites
    an applied fit or an earlier failure's record.
    """

    #: A fit was applied and verified.
    verified: bool
    #: Why the sample is not calibrated, as a sentence for the file's
    #: processing detail; None when verified.
    reason: str | None = None
    #: The caller's ``before_apply`` turned the fit down, so nothing of the
    #: file changed (``calibrate_with_retry``).
    withheld: bool = False
    #: The calibration stopped on a fault rather than on the spectrum: an
    #: error a wider tolerance cannot clear, which another attempt later may.
    fault: bool = False


#: Why a sample is not calibrated when its caller withheld the fit.
_CALIBRATION_WITHHELD = "The m/z fit was withheld by its caller and not applied."


def _calibration_error_reason(error: ApiException) -> str:
    """The reason a calibration attempt gave, without its final period."""
    data = (
        error.tech_message.get("data") if isinstance(error.tech_message, dict) else None
    )
    reason = (data or {}).get("warning") or (data or {}).get("error")
    return str(reason or error.user_message).strip().rstrip(".")


async def _delete_partial_acquisition_items(sample_file_id: str) -> None:
    """Delete ACQUISITION sample items an earlier pipeline run left behind.

    Sample items are committed independently before calibration + matching, so
    any run that stopped after that point leaves them in place: a failed
    attempt, a run a restart cancelled, a worker killed outright.

    Runs on every attempt, the first included, once the attempt has bound the
    file and before it makes any item. A re-triggered pipeline
    (``POST /{sample_file_id}/process``) starts at attempt 0, and
    :func:`create_acquisition_batches_and_items` never looks for existing items
    before creating them - so without this, re-processing a file whose first
    run was cut short gives it a duplicate ACQUISITION item per ionization
    mode. For a file processed for the first time nothing matches, and this
    costs three short statements. Not before the binding: a run that binds
    the file to nothing parks it (:func:`_park_needing_chemistry`), and the
    file keeps the samples an earlier run made. Samples an earlier attempt of
    the same run made are partial, and the park clears them with this.

    Only the pipeline's own items are removed (:func:`_pipeline_item`) - a
    sample a person made from the file is never touched, whatever its type.
    """
    going = (SampleItem.sample_file_id == sample_file_id, _pipeline_item())
    async with async_session() as session:
        batch_peaks = await read_members_going(session, *going)
        result = await session.execute(delete(SampleItem).where(*going))
        await session.commit()
    await settle_batch_peaks(batch_peaks)
    if result.rowcount:
        runtime.logger.info(
            f"Removed {result.rowcount} partial ACQUISITION sample item(s) "
            f"for sample file {sample_file_id} before retrying"
        )


async def _reset_calibration(sample_file: SampleFile) -> None:
    """Restore a file's acquisition m/z axis before it is rebuilt.

    Best effort, as in re-processing: a reset that fails leaves the previous
    calibration in effect, and the file is rebuilt all the same.

    :param sample_file: The run's own row of the file, which the reset
        updates in place: the run goes on to judge the record it carries.
    """
    try:
        await reset_mz_calibration(sample_file)
    except Exception:  # noqa: BLE001 - the rebuild matters more than the reset
        runtime.logger.info(
            "Could not reset the m/z calibration of sample file "
            f"{sample_file.sample_file_id} before rebuilding it; its previous "
            "calibration remains in effect"
        )
        runtime.logger.opt(exception=True).warning(
            "Could not reset a sample file's m/z calibration before rebuilding it"
        )


@dataclass(frozen=True)
class _Cleared:
    """How an attempt's clearing of a bound file went.

    ``stopped`` is what the caller's rebuild stopped the run with, where it
    did: nothing of the file was cleared then. ``rebuilt`` says the rebuild
    ran to its end, which can have detected the file's peaks again, so what
    the run read of its store before is read again.
    """

    stopped: str | None = None
    rebuilt: bool = False


async def _streams_of(sample_file: SampleFile) -> tuple[list[dict] | None, str | None]:
    """A file's scan-stream census, and the note its statuses carry of it.

    :param sample_file: The file.
    :return: The census (:func:`read_scan_streams`), and the note of what the
        file's spectrum pools, of streams or of reagents, and of what its
        stitched ranges read where they overlap, if any.
    """
    scan_streams = await read_scan_streams(sample_file.filename)
    stitch = await read_store_stitch(sample_file.filename)
    return scan_streams, compose_detail(
        pooled_streams_note(scan_streams or [], stitch.keys),
        overlap_readings_note(stitch.keys, stitch.overlaps),
        # Only a PTR file pools reagents, and its reader takes no census
        None if scan_streams else await read_pooled_reagents_note(sample_file.filename),
    )


def _rebuild_stopped(sample_file: SampleFile, message: str) -> dict:
    """The result of a run the caller's rebuild stopped, the file untouched.

    :param sample_file: The file.
    :param message: What the rebuild said, which a person is told.
    :return: The run's result.
    """
    return {
        "status": "failed",
        "message": message,
        "_notification_data": {
            "affected_sample_batch_ids": [],
            "affected_sample_item_ids": [],
            "instrument": sample_file.instrument,
            "sample_file_id": sample_file.sample_file_id,
        },
    }


async def _rematch_when_slot_free(**kwargs) -> dict:
    """
    Run ``rematch_samples`` under the ingest gate.

    Every completed pipeline fires a rematch task for the samples it affected,
    so an ingest burst otherwise piles up unbounded concurrent rematches on
    top of the gated pipelines - the same pool-exhaustion mechanism the gate
    exists to prevent. Spawned as a task, so waiting for a slot here never
    blocks the pipeline that scheduled it.
    """
    async with _auto_process_gate:
        try:
            return await rematch_samples(**kwargs)
        except asyncio.CancelledError:
            # These share _background_tasks with the pipelines, so the drain
            # cancels them too - and they had the same silence: CancelledError
            # is a BaseException, so the controller decorator's except Exception
            # misses it and _observe_background_task returns early for anything
            # cancelled. Without this the drain's "what was cancelled is named
            # below" promise holds for pipelines and quietly fails for these.
            sample_item_ids = kwargs.get("sample_item_ids") or ()
            _log_cancellation(
                f"Rematch of {len(sample_item_ids)} affected sample(s) was "
                "cancelled; their matches are left as they were"
            )
            raise


@api_controller_background_task(
    success_notification_rooms=["instrument"],
    success_reload=[
        ("match", "affected_sample_batch_ids"),
        ("peak_assignment", "affected_sample_batch_ids"),
    ],
    error_notification_rooms=["instrument"],
    error_reload=[
        ("match", "affected_sample_batch_ids"),
        ("peak_assignment", "affected_sample_batch_ids"),
    ],
)
async def auto_process_sample_file(
    sample_file_id: str,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
    instrument: str | None = None,
    ionization_mode_ids: list[str] | None = None,
    kept_provenance: dict[str, "ItemProvenance"] | None = None,
    reset_calibration: bool = False,
    rebuild: Callable[[SampleFile], Awaitable[str | None]] | None = None,
) -> dict:
    """
    Main orchestrator for automatic sample file processing pipeline.

    Processes uploaded sample files automatically into ACQUISITION datasets,
    creating the all data hierarchy if needed.

    Steps:
    - Validate sample file existence
    - Derive year from sample file datetime (prefers datetime_utc over datetime)
    - Get or create per-instrument workspace and year-based ACQUISITION dataset
      (the uploading user becomes workspace owner if the workspace is newly created)
    - Create ACQUISITION batches and sample items for each sample file ionization mode
    - Perform calibration and match computation for created ACQUISITION samples
      (blank files skip all of it; calibration is also skipped when no
      calibration collection is set; a sample of a polarity the file's census
      shows no MS1 scan of skips all of it too, and the file's other samples
      are calibrated, matched and assigned without it)
    - Schedule rematch tasks for other affected samples
    - Return processing results with affected IDs or UI reloads

    :param sample_file_id: ID of the uploaded sample file
    :type sample_file_id: str
    :param independent_transaction: Indicates whether this operation should be treated
                                    as a standalone transaction.
    :type independent_transaction: bool, optional
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking
    :type process_id: str | None, optional
    :param parent_id: Parent process ID for tracking hierarchical processes
    :type parent_id: str | None, optional
    :param instrument: The file's instrument. The pipeline itself never reads
        it: it names the room that hears how the run ended. A finished run
        also reports its instrument in its result, but a failed run has no
        result, so this is the only way its error reaches that room.
    :type instrument: str | None, optional
    :param ionization_mode_ids: The modes to bind the file to, chosen by a
        person or kept from its samples. None binds it by its file-name
        tokens, and a file they bind to nothing waits for a chemistry.
    :type ionization_mode_ids: list[str] | None, optional
    :param kept_provenance: Present when ``ionization_mode_ids`` are the modes
        the file's own samples held rather than a choice somebody made: how
        each of them was bound, by mode id. The items carry those rungs
        forward and the file's method learns nothing, because copying a
        decision forward is not a new observation of anything.
    :type kept_provenance: dict[str, ItemProvenance] | None, optional
    :param reset_calibration: Restore the file's acquisition m/z axis once
        the run has bound the file, before its samples are rebuilt, as
        re-processing does, for a file rebuilt under other modes. Once per
        run: a retry does not reset it again.
    :type reset_calibration: bool, optional
    :param rebuild: What the caller does to the file once the run has bound
        it, before its samples are made: re-processing resets its
        calibration, detects its peaks again and clears every sample item of
        it there (:func:`_reprocessing_rebuild`), so that a file the run
        cannot bind keeps all of that. Awaited until it returns, by the
        first attempt that binds the file and by each one after an attempt
        it raised in. It returns None to go on, or what a person is told
        when it stopped the run, having left the file as it was and recorded
        its status; the run then ends ``failed`` with that message.
    :type rebuild: Callable[[SampleFile], Awaitable[str | None]] | None, optional
    :return: Processing results with affected IDs
    """
    # The keys this run has already taught, shared by every attempt: the
    # backoffs are tens of seconds, so another file of the same key can easily
    # be learned in between, and a guard that only compared with whatever the
    # row last saw would let the retry count again.
    recorded_bindings: set[str] = set()
    # Shared by every attempt too: the reset is owed to the first attempt
    # that binds the file, which need not be the first attempt.
    reset_owed = reset_calibration
    # The caller's own rebuild, owed until it has run to its end.
    rebuild_owed = rebuild
    # Whether an attempt of this run has cleared the file. The samples it has
    # are then that attempt's own and partial, not an earlier run's, and an
    # attempt that parks it clears them (_park_needing_chemistry).
    cleared = False

    async def clear_earlier_run(sample_file: SampleFile) -> _Cleared:
        """Clear what an earlier run left, once an attempt has bound the file.

        Any earlier run - a failed attempt, or a whole earlier pipeline a
        restart cut short - may have committed sample items before dying in
        calibration/matching. Every attempt clears them, the first included,
        so neither a retry nor a re-triggered pipeline can duplicate them.
        The caller's rebuild goes first, where it is owed.
        """
        nonlocal reset_owed, rebuild_owed, cleared
        if reset_owed:
            reset_owed = False
            await _reset_calibration(sample_file)
        rebuilt = rebuild_owed is not None
        if rebuild_owed is not None:
            stopped = await rebuild_owed(sample_file)
            if stopped is not None:
                return _Cleared(stopped=stopped)
            rebuild_owed = None
        await _delete_partial_acquisition_items(sample_file.sample_file_id)
        cleared = True
        return _Cleared(rebuilt=rebuilt)

    for attempt in range(_AUTO_PROCESS_RETRIES + 1):
        try:
            async with _auto_process_gate:
                return await _auto_process_sample_file(
                    sample_file_id=sample_file_id,
                    independent_transaction=independent_transaction,
                    user_id=user_id,
                    process_id=process_id,
                    parent_id=parent_id,
                    ionization_mode_ids=ionization_mode_ids,
                    kept_provenance=kept_provenance,
                    recorded_bindings=recorded_bindings,
                    clear_earlier_run=clear_earlier_run,
                    cleared_by_this_run=cleared,
                )
        except asyncio.CancelledError:
            # CancelledError is a BaseException, so every `except Exception` in
            # this pipeline misses it and a cancelled run vanishes without a
            # single line: sample_file and sample_item committed, no match rows,
            # batch still settling `ready`. Say so, then let cancellation
            # continue - it is not ours to swallow.
            _report_cancelled(sample_file_id, f"on attempt {attempt + 1}")
            raise
        except Exception as e:
            if attempt >= _AUTO_PROCESS_RETRIES or not _is_recoverable_error(e):
                # Terminal. Name the file here or the shortfall is only
                # discoverable by counting rows afterwards.
                _report_given_up(sample_file_id, attempts=attempt + 1, error=e)
                await _record_failed(sample_file_id, e)
                raise
            delay = _AUTO_PROCESS_RETRY_DELAYS_S[attempt]
            # INFO: a retry that usually succeeds, so at WARNING it would send
            # a monitoring event per file and per attempt for nothing an
            # operator has to do. A retry that does not help ends in the
            # give-up above.
            runtime.logger.info(
                f"Auto-processing attempt {attempt + 1} for sample file "
                f"{sample_file_id} hit a recoverable error ({e}); retrying "
                f"in {delay}s"
            )
            # Waited outside the gate so a queued pipeline can use the slot,
            # and raced against the shutdown signal rather than slept through.
            # This is the pipeline's longest-lived state - up to 210 s per file,
            # entered exactly on the congestion that makes a restart likely - so
            # a draining worker that waited it out would spend its whole budget
            # here, leaving none for the pipelines doing real work.
            #
            # Guarded for cancellation separately from the branch above: an
            # exception raised inside an except clause is not caught by that
            # try's other handlers, so a cancellation landing here would bypass
            # it.
            try:
                await asyncio.wait_for(_shutdown.wait(), timeout=delay)
            except asyncio.TimeoutError:
                continue  # the backoff elapsed undisturbed - take the retry
            except asyncio.CancelledError:
                _report_cancelled(sample_file_id, f"while waiting {delay}s to retry")
                raise
            # Shutting down. Report it and stand down as cancelled rather than
            # failed: the file is not at fault, and raising an ordinary
            # exception would send the user an error notification per queued
            # file on every restart.
            _report_cancelled(
                sample_file_id,
                f"while waiting {delay}s to retry, because the worker is shutting down",
            )
            raise asyncio.CancelledError


#: How long a graceful shutdown waits for detached pipelines to finish.
#:
#: Deliberately far below the 210 s a pipeline can spend in retry backoff: the
#: backoff now watches :data:`_shutdown` and stands down as soon as the drain
#: starts (see :func:`auto_process_sample_file`), so the budget buys time for
#: pipelines doing real work rather than for ones asleep. It also has to fit
#: inside the container's stop grace period - Docker SIGKILLs the worker when
#: that expires, and a SIGKILL raises nothing and logs nothing, which is the
#: silence this whole path exists to remove. ``stop_grace_period`` is set above
#: this value in docker-compose.yaml; raise them together or not at all.
AUTO_PROCESS_DRAIN_TIMEOUT_S = 60

#: How long the drain waits for cancelled pipelines to run their handlers.
#: Bounded on purpose: unwinding a cancelled pipeline awaits a rollback, and a
#: rollback on the saturated pool that caused the backoff in the first place can
#: block. Draining is a courtesy to in-flight work and must never be the reason
#: a worker fails to shut down.
_DRAIN_CANCEL_GRACE_S = 10


async def drain_auto_process_tasks(
    timeout: float = AUTO_PROCESS_DRAIN_TIMEOUT_S,
) -> None:
    """Wait for detached auto-processing pipelines during a graceful shutdown.

    Running the pipeline inside the request's ASGI call used to give this for
    free: uvicorn waits on its connection tasks before shutting down, so an
    in-flight pipeline completed. Detaching it (see
    :func:`spawn_auto_process_sample_file`) removed that guarantee - the loop
    would close on a pipeline that was seconds from finishing, leaving the file
    half-processed.

    Anything still running when the timeout expires is cancelled rather than
    abandoned, so :func:`auto_process_sample_file` gets to name the files that
    were truncated instead of them disappearing with the loop.

    :param timeout: Seconds to wait before cancelling what remains.
    """
    try:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        # Before anything else: a pipeline parked in its retry backoff sees this
        # and stands down immediately instead of holding the drain for up to
        # 120 s doing nothing.
        _shutdown.set()

        def pending() -> set[asyncio.Task]:
            """Tasks this loop still has to account for, re-read each pass."""
            # Re-read rather than snapshotted once: a pipeline's last act is to
            # spawn a rematch task into this same set (see
            # :func:`_auto_process_sample_file`), so a single snapshot leaves
            # that task abandoned when the loop closes - unwaited, uncancelled,
            # unreported, which is exactly the failure the drain exists to stop.
            #
            # Only this loop's tasks are ours. The set is module-global and
            # outlives any single loop, while the test suite and dev reloads
            # create several, and a task belonging to another loop can be
            # neither awaited nor cancelled from here - asyncio raises, and a
            # raise in a shutdown hook takes the whole teardown with it. In
            # production there is one loop per worker, so this filters nothing.
            return {
                task
                for task in _background_tasks
                if not task.done() and task.get_loop() is loop
            }

        outstanding = pending()
        if not outstanding:
            return

        runtime.logger.info(
            f"Waiting up to {timeout:.0f}s for {len(outstanding)} background "
            f"task(s) to finish before shutdown"
        )
        while outstanding and (remaining := deadline - loop.time()) > 0:
            await asyncio.wait(outstanding, timeout=remaining)
            outstanding = pending()

        if not outstanding:
            runtime.logger.info("All background task(s) finished before shutdown")
            return

        for task in outstanding:
            task.cancel()
        # One error for the whole drain, not one per file: every ERROR is an
        # error-monitoring event, and an interrupted ingest burst can hold
        # hundreds of queued pipelines. Each file is named at INFO by
        # _report_cancelled.
        runtime.logger.error(
            f"Shutdown cancelled {len(outstanding)} background task(s) still "
            f"running after {timeout:.0f}s; what each was working on is named "
            f"at INFO in this worker's log"
        )
        # Let each cancelled pipeline run its CancelledError handler before the
        # loop closes; without this they are abandoned and report nothing.
        await asyncio.wait(outstanding, timeout=_DRAIN_CANCEL_GRACE_S)
    except Exception:
        # Draining is a courtesy to in-flight work; it must never be the reason a
        # worker fails to shut down.
        runtime.logger.exception(
            "Draining background tasks failed; continuing with shutdown"
        )


async def spawn_auto_process_sample_file(
    sample_file_id: str,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
    instrument: str | None = None,
    ionization_mode_ids: list[str] | None = None,
    kept_provenance: dict[str, "ItemProvenance"] | None = None,
    reset_calibration: bool = False,
) -> None:
    """Start the auto-processing pipeline detached from the request that triggered it.

    Scheduled through FastAPI's ``BackgroundTasks`` so it still starts only after
    the response (and so after the sample_file commit), but the pipeline itself
    runs as a free-standing task rather than inside the request's ASGI call.

    That matters because the pipeline outlives its request by minutes - the retry
    backoff alone reaches into the hundreds of seconds - while the uploader that
    triggered it works on a fixed client timeout. Note that uvicorn does not in
    fact cancel an ASGI call when its client disconnects, so this does not by
    itself explain a pipeline vanishing; what detaching buys is that the
    pipeline's lifetime stops being tied to a connection at all, and that
    shutdown waits for it explicitly (:func:`drain_auto_process_tasks`) rather
    than implicitly.

    The signature mirrors :func:`auto_process_sample_file` rather than taking
    ``**kwargs`` so a renamed or mistyped argument at a trigger site is caught
    where it is written, not as a TypeError inside a detached task.
    """
    forwarded = {
        "sample_file_id": sample_file_id,
        "independent_transaction": independent_transaction,
        "user_id": user_id,
        "parent_id": parent_id,
        "instrument": instrument,
        "ionization_mode_ids": ionization_mode_ids,
        "kept_provenance": kept_provenance,
        "reset_calibration": reset_calibration,
    }
    # Omitted rather than forwarded as None. api_controller_background_task
    # reads it as ``kwargs.get("process_id", gen_id(8))``, so an absent key
    # gets a generated id while an explicit None reaches UserNotification,
    # whose process_id is a required str - and that ValidationError is raised
    # outside the decorator's try, killing the pipeline before it starts.
    if process_id is not None:
        forwarded["process_id"] = process_id

    task = asyncio.create_task(auto_process_sample_file(**forwarded))
    # asyncio only holds a weak reference to tasks: keep one so the task cannot
    # be garbage-collected mid-run, and observe its outcome so a failure is
    # logged instead of dying as an unretrieved exception.
    _background_tasks.add(task)
    task.add_done_callback(_observe_background_task)


async def _auto_process_sample_file(
    sample_file_id: str,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
    ionization_mode_ids: list[str] | None = None,
    kept_provenance: dict[str, ItemProvenance] | None = None,
    recorded_bindings: set[str] | None = None,
    *,
    clear_earlier_run: Callable[[SampleFile], Awaitable[_Cleared]],
    cleared_by_this_run: bool = False,
) -> dict:
    """Gated body of ``auto_process_sample_file`` - see the public wrapper.

    ``recorded_bindings`` is shared by every attempt of one run, so a file
    whose later stages fail and retry teaches its method once rather than
    once per attempt.

    ``clear_earlier_run`` is the wrapper's, and is awaited once the file is
    bound, before any of its samples is made: it clears what an earlier run
    left, and resets the m/z calibration and runs the caller's rebuild where
    the run owes them. Required, so that no caller makes samples without
    clearing first.
    ``cleared_by_this_run`` says an earlier attempt of this run has cleared
    the file already, so a park clears that attempt's samples.
    """
    # Initialize collector for affected sample items
    all_affected_sample_item_ids = set()

    # --- Validate sample file existence --- #
    sample_file = await fetch_sample_file(sample_file_id=sample_file_id)
    # Describes the file rather than a stage, so every status this run
    # records carries it.
    scan_streams, streams_note = await _streams_of(sample_file)

    async def clear() -> str | None:
        """Clear the bound file (``clear_earlier_run``).

        :return: None, or what the caller's rebuild stopped the run with.
        """
        nonlocal scan_streams, streams_note
        cleared = await clear_earlier_run(sample_file)
        if cleared.rebuilt:
            # Its peaks may have been detected again, under another stitch
            scan_streams, streams_note = await _streams_of(sample_file)
        return cleared.stopped

    # --- Get ACQUISITION dataset for the instrument --- #
    # The year-dataset and the daily batch inside it must be dated off the SAME
    # clock. `datetime` is the instrument's local time and `datetime_utc` its
    # UTC equivalent, and the batch name and sample item name below are both
    # built from the local one - so taking the year from UTC put a file
    # acquired just after local New Year midnight into the previous year's
    # dataset under a batch named for the new year. One instrument-local day
    # then owned batches in two datasets, which no uniqueness on
    # (dataset, name, polarity) can merge.
    file_dt = sample_file.datetime or sample_file.datetime_utc
    acquisition_dataset = (
        await get_acquisition_dataset(
            instrument=sample_file.instrument,
            year=file_dt.year if file_dt else None,
            user_id=user_id,
        )
    ).get("data")

    async def unbound(reason: str, note: str | None) -> dict:
        """End the run of a file no rung binds.

        A file of fragmentation scans alone needs no chemistry, and is filed
        without one, its status carrying ``note``; any other file waits for
        its chemistry, its status saying ``reason``.
        """
        polarities = (
            fragmentation_polarities(scan_streams, sample_file.polarity)
            if records_only_fragmentation_scans(scan_streams)
            else []
        )
        if polarities:
            # Filing makes samples, so what an earlier run left is cleared
            # first, as it is once a file is bound: the MS2 part an earlier
            # run filed included, which filing again would otherwise double.
            stopped = await clear()
            if stopped is not None:
                return _rebuild_stopped(sample_file, stopped)
            return await _file_without_chemistry(
                sample_file,
                acquisition_dataset.get("dataset_id"),
                polarities,
                streams_note,
                note,
            )
        return await _park_needing_chemistry(
            sample_file,
            reason,
            streams_note,
            cleared_by_this_run,
            scan_streams=scan_streams,
        )

    # --- Bind the file to its ionization modes --- #
    # After the dataset on purpose: a file that binds to nothing still gets
    # its instrument's workspace, which is where its modes are configured -
    # and where a file of fragmentation scans alone is filed.
    by_token = ionization_mode_ids is None
    routed_by_method: list[MethodRouting] = []
    # Rung 0, for a file nobody chose modes for: what its acquisition record
    # declares. A record that binds nothing leaves the rungs below their turn.
    declared_modes: list[IonizationMode] = []
    undeclared: str | None = None
    if by_token:
        declared_modes, undeclared = await _modes_its_record_declares(sample_file)
        if undeclared is not None:
            # INFO: a configuration condition somebody resolves, fires per
            # file. Said here and not where the record is read: the checks
            # before a run read it too, and a file they refuse is bound by
            # no rung at all.
            runtime.logger.info(
                f"{sample_file.filename}: {undeclared}; binding it by the rungs below"
            )
    if declared_modes:
        bound_modes = declared_modes
    elif by_token:
        try:
            bound_modes = await resolve_ionization_modes_by_tokens(sample_file)
        except NoTokenMatchError as no_token:
            # Nothing named this file, which is the one case a binding may
            # answer. An ambiguous name is NOT: it falls to the clause below,
            # because a configuration to fix is not something a binding
            # stands in for (section 5.3).
            if not routes_on_method_binding():
                return await unbound(
                    _beside_the_declaration(undeclared, str(no_token)), undeclared
                )
            routed_by_method, declined = await resolve_modes_by_method_binding(
                sample_file, scan_streams
            )
            if declined is not None:
                # Three sentences, and only the join belongs here. The remedy
                # comes from the guard that declined, because it differs per
                # guard and four of the six are not fixed by choosing a
                # chemistry for one file - a method whose reported name never
                # varies is not fixed by choosing any number of them.
                #
                # rstrip: the token rule's message ends without a full stop,
                # and _park_needing_chemistry only normalises the end of the
                # whole detail, so the first two would run together.
                return await unbound(
                    _beside_the_declaration(
                        undeclared,
                        f"{str(no_token).rstrip('.')}. Its acquisition method "
                        f"does not say either: {declined.reason}. "
                        f"{declined.remedy}",
                    ),
                    undeclared,
                )
            bound_modes = [routing.mode for routing in routed_by_method]
        except ValueError as e:
            # Every file parks on it, one of fragmentation scans alone
            # included: filed without a chemistry, it would be done with its
            # tokens unfixed, and re-processing and processing on request
            # refuse an ambiguous name before they ask what the file holds.
            return await _park_needing_chemistry(
                sample_file,
                _beside_the_declaration(undeclared, str(e)),
                streams_note,
                cleared_by_this_run,
                scan_streams=scan_streams,
            )
    else:
        try:
            bound_modes = choose_ionization_modes(
                sample_file, await fetch_ionization_modes(ionization_mode_ids)
            )
        except ValueError as e:
            # A chosen mode was deleted, or changed, while the file waited:
            # it needs a chemistry again, and can be given one.
            return await unbound(str(e), str(e))

    # How each item will say its chemistry was decided, and what the file's
    # method may be taught from it. The three ways in here are not equal. A
    # token and a person's choice are both evidence about the method, and are
    # recorded on the items under the same name they teach the binding with,
    # so a report counting items by rung and a table learned from those rungs
    # cannot drift apart in their vocabulary.
    #
    # A mode kept from the file's own samples is neither. Copying a decision
    # forward is nobody's decision: the rung it carries is the one that made
    # it, NULL included, and the binding learns nothing - the observation was
    # recorded when the mode was first chosen or matched, and repeating it
    # would claim a strength nobody gave and let a batch of re-processed
    # files build a run back toward the row they were bound under.
    teaches: BindingRung | None
    if declared_modes:
        # The acquisition's own record, which is evidence about the method as
        # a token is: it teaches the binding under its own name.
        provenance = {
            mode.ionization_mode_id: ItemProvenance("declared") for mode in bound_modes
        }
        teaches = "declared"
        rung = "declared"
    elif routed_by_method:
        # The binding bound it, so there is nothing for the binding to learn:
        # it would be teaching itself what it already holds, and counting the
        # files it routed as observations of the chemistry it chose for them.
        provenance = {
            routing.mode.ionization_mode_id: ItemProvenance(
                "method", routing.binding_id
            )
            for routing in routed_by_method
        }
        teaches = None
        # What the file's status says bound it. Not read off `provenance`: a
        # kept mode's rung is whatever bound it originally and can differ per
        # polarity, while the status describes this run in one sentence.
        rung = "method"
    elif by_token:
        provenance = {
            mode.ionization_mode_id: ItemProvenance("token") for mode in bound_modes
        }
        teaches = "token"
        rung = "token"
    elif kept_provenance is not None:
        provenance = {
            mode.ionization_mode_id: kept_provenance.get(
                mode.ionization_mode_id, ItemProvenance()
            )
            for mode in bound_modes
        }
        teaches = None
        # A choice kept is still somebody's choice, and the status says so,
        # as it did on the run the choice was made for. It teaches nothing
        # all the same: that run did the teaching.
        rung = (
            "explicit"
            if all(held.bound_by == "explicit" for held in provenance.values())
            else "kept"
        )
    else:
        provenance = {
            mode.ionization_mode_id: ItemProvenance("explicit") for mode in bound_modes
        }
        teaches = "explicit"
        rung = "explicit"

    if teaches is not None:
        # What this file's method has now been seen running. Read back only
        # where a deployment sets `method_binding = "route"`, and this must
        # never cost the file its processing - learn_method_bindings reports
        # its own failures.
        await learn_method_bindings(
            sample_file,
            bound_modes,
            source=teaches,
            streams=scan_streams,
            recorded=recorded_bindings,
        )

    # --- Clear what an earlier run left, now that the file is bound --- #
    # Here and not before the binding: a file the binding above parks keeps
    # the samples it has, and the m/z calibration they were matched on. Still
    # on every attempt and ahead of every item, because
    # create_acquisition_batches_and_items does not look for existing ones.
    stopped = await clear()
    if stopped is not None:
        return _rebuild_stopped(sample_file, stopped)

    # --- Rung 5, as an audit: what each polarity's spectrum names --- #
    # Stored beside the rung and mode that bound it (section 5.4), and binds
    # nothing. After the clearing, which may have detected the file's peaks
    # again; it never costs the file its run.
    await record_chemistry_detection(
        sample_file,
        scan_streams,
        [mode.ionization_mode_polarity for mode in bound_modes],
        {
            mode.ionization_mode_polarity: PolarityBinding(
                mode.ionization_mode_id,
                provenance[mode.ionization_mode_id].bound_by,
            )
            for mode in bound_modes
        },
    )

    # --- Create ACQUISITION batches and sample items for each ionization mode --- #
    (
        acquisition_samples,
        acquisition_sample_batches,
        stream_rows,
        found_streams,
    ) = await create_acquisition_batches_and_items(
        sample_file=sample_file,
        dataset_id=acquisition_dataset.get("dataset_id"),
        ionization_modes=bound_modes,
        provenance=provenance,
    )
    # A stale peak store, and a stream row the file no longer describes but
    # a sample still reads, are as much facts about the file as its streams
    # are: every status from here on says so. So is what its acquisition
    # record named and nothing here answers to. A rung below bound the file,
    # and whoever opens it reads the status its run ended on, not the one
    # that said what bound it.
    file_note = compose_detail(
        None if undeclared is None else f"{undeclared.rstrip('.')}.",
        streams_note,
        stale_store_note(found_streams),
        kept_rows_note(stream_rows),
    )
    bound_detail = _bound_detail(bound_modes, rung)
    await record_processing_status(
        sample_file_id,
        ProcessingStatus.BOUND,
        compose_detail(bound_detail, file_note),
    )
    # What bound the file is the news of this one stage, for a token and a
    # method. A token is in the file's name, which Raw files shows beside
    # the status, and nearly every file is bound by one: said again at the
    # end it would lengthen every status with what the row already shows. A
    # record is shown nowhere else, so a file its record bound goes on
    # saying so in every status this run records, as a record that bound
    # nothing does through the note above. The two never meet: a record
    # either bound the file or it did not.
    #
    # A person's choice is shown nowhere else either, and it stands ahead of
    # the name: the row may show a token that did not bind the file. Whoever
    # fixed the tokens and re-processed reads the status the run ended on,
    # and that is where it says why this file did not follow them.
    if rung in ("declared", "explicit"):
        file_note = compose_detail(bound_detail, file_note)

    # Extract batch and sample IDs for notifications
    affected_sample_batch_ids = [
        batch.get("sample_batch_id") for batch in acquisition_sample_batches
    ]
    all_affected_sample_item_ids.update(
        sample["sample_item_id"] for sample in acquisition_samples
    )

    # Blank files are stored without an instrument config and have no peaks:
    # they skip calibration, matching and peak assignment. So is an
    # acquisition of fragmentation scans alone, which skips them for the same
    # reason and is not a blank: its census says which of the two it is.
    is_blank_sample_file = sample_file.instrument_function_id is None
    holds_ms2_only = is_blank_sample_file and records_only_fragmentation_scans(
        scan_streams
    )

    # --- Calibrate every ACQUISITION sample of the file before matching any --- #
    # The m/z calibration belongs to the FILE, not the sample item: applying a
    # fit rescales the whole peak store and removes the matches of every sample
    # item on the file (calibration_mz_apply). A dual-polarity file has one
    # sample item per polarity, so matching one before calibrating the other
    # would lose its matches to the apply.
    ionization_modes = {}
    for sample in acquisition_samples:
        async with async_session() as session:
            ionization_modes[sample["sample_item_id"]] = await session.get(
                IonizationMode, sample["ionization_mode_id"]
            )

    # Each polarity drifts on its own, but a file holds one m/z calibration: a
    # second polarity's fit replaces the first's, so whichever is calibrated
    # last would set the axis for both. Until each polarity can carry its own
    # fit, a file whose samples would calibrate more than once is not
    # calibrated here. With exactly one calibrating sample, its fit rescales
    # the whole file, so the file's other samples are matched on that fit too.
    #
    # A sample of a polarity the census shows no MS1 scan of - a negative
    # acquisition with positive fragmentation scans, stored as `+-` - has
    # nothing to calibrate through, match or assign: it is the item its
    # polarity's fragmentation scans are read through, and every step that
    # reads MS1 scans passes it over, as match_compute_sample refuses it. A
    # file with no census holds none of them (may_record_ms1_scans_of).
    no_ms1_sample_ids = {
        sample_item_id
        for sample_item_id, ionization_mode in ionization_modes.items()
        if ionization_mode
        and not may_record_ms1_scans_of(
            scan_streams, ionization_mode.ionization_mode_polarity
        )
    }
    with_collection = {
        sample_item_id
        for sample_item_id, ionization_mode in ionization_modes.items()
        if ionization_mode
        and ionization_mode.calibration_collection_id
        and not is_blank_sample_file
    }
    calibrating_sample_ids = with_collection - no_ms1_sample_ids
    shared_calibration = len(calibrating_sample_ids) > 1
    # For the file's final status: why it was not calibrated, as a clause, and
    # why samples went unmatched when calibration stopped them.
    not_calibrated_reason: str | None = None
    unmatched_reason: str | None = None
    if not calibrating_sample_ids and with_collection:
        # Every sample with a calibration collection has no MS1 scans of its
        # polarity, so the file has nothing to be calibrated through.
        held = [ionization_modes[sample_item_id] for sample_item_id in with_collection]
        named = ", ".join(
            sorted(
                f"'{mode.ionization_mode_name}' ({mode.ionization_mode_polarity})"
                for mode in held
            )
        )
        not_calibrated_reason = (
            f"the sample of ionization mode {named} has a calibration "
            "collection, but the file records no MS1 scans of its polarity"
            if len(held) == 1
            else f"the samples of ionization modes {named} have a calibration "
            "collection, but the file records no MS1 scans of their polarities"
        )
        # INFO: a data condition, fires for every such file
        runtime.logger.info(
            f"Skipping m/z calibration for '{sample_file.filename}': "
            f"{not_calibrated_reason}."
        )
    elif shared_calibration:
        not_calibrated_reason = (
            f"{len(calibrating_sample_ids)} of its samples have a calibration "
            "collection, and a file holds one m/z calibration for all of them"
        )
        # INFO: a data condition, fires for every such file
        runtime.logger.info(
            f"Skipping m/z calibration for '{sample_file.filename}': "
            f"{not_calibrated_reason}."
        )
        calibrating_sample_ids.clear()
    elif not calibrating_sample_ids and not is_blank_sample_file:
        uncalibrated_modes = sorted(
            {
                f"'{mode.ionization_mode_name}'"
                for mode in ionization_modes.values()
                if mode is not None
            }
        )
        not_calibrated_reason = (
            f"ionization mode {', '.join(uncalibrated_modes)} has no "
            "calibration collection"
            if len(uncalibrated_modes) == 1
            else f"ionization modes {', '.join(uncalibrated_modes)} have no "
            "calibration collection"
        )

    matchable_sample_ids: set[str] = set()
    for sample in acquisition_samples:
        sample_item_id = sample["sample_item_id"]
        ionization_mode = ionization_modes[sample_item_id]

        # Perform calibration only when collection is configured and file is not blank.
        if sample_item_id in calibrating_sample_ids:
            outcome = await calibrate_with_retry(
                sample=sample,
                sample_file_id=sample_file.sample_file_id,
                user_id=user_id,
                process_id=process_id,
            )
            if not outcome.verified:
                # The failed or below-bar record calibrate_with_retry leaves
                # would trip the verified gate in match_compute_sample as a
                # raised warning, failing the whole pipeline; skip matching
                # and assignment explicitly - both assume a calibrated m/z
                # axis.
                runtime.logger.info(
                    "Skipping matching and peak assignment for sample "
                    f"'{sample['sample_item_name']}': m/z calibration not verified."
                )
                unmatched_reason = outcome.reason
                continue
            await record_processing_status(
                sample_file_id,
                ProcessingStatus.CALIBRATED,
                compose_detail(file_note),
            )
        elif is_blank_sample_file:
            # A blank has no peaks, so there is nothing to match or assign
            # either. Held back explicitly, as batch matching does:
            # match_compute_sample refuses a blank with a raised warning, which
            # would end the whole run and report a routine file to the
            # instrument room as a warning.
            kind = "a file with no MS1 scans" if holds_ms2_only else "blank file"
            runtime.logger.info(
                "Skipping m/z calibration, matching and peak assignment for "
                f"{kind} '{sample['sample_item_name']}': it has no peaks."
            )
            continue
        elif sample_item_id in no_ms1_sample_ids:
            # Held back as a blank is: match_compute_sample refuses it with a
            # raised warning, which would end the whole run and leave the
            # file's other samples unmatched.
            runtime.logger.info(
                "Skipping m/z calibration, matching and peak assignment for "
                f"sample '{sample['sample_item_name']}': its file records no "
                "MS1 scans of polarity "
                f"'{ionization_mode.ionization_mode_polarity}'."
            )
            continue
        elif not shared_calibration:
            ionization_mode_name = (
                ionization_mode.ionization_mode_name if ionization_mode else "unknown"
            )
            # INFO: reflects the user's collection configuration and fires for
            # every ingested file while unset
            runtime.logger.info(
                f"Skipping m/z calibration for sample '{sample['sample_item_name']}': "
                "Calibration collection is not set for the ionization mode "
                f"'{ionization_mode_name}'."
            )
        matchable_sample_ids.add(sample_item_id)

    # --- A TOF file whose modes have no calibrants: transfer one --- #
    # From the nearest fitted files of its instrument and polarity, within a
    # window (MAS-187). Only where no sample of the file calibrates: a file
    # whose samples would calibrate more than once is left as it is.
    transferred = False
    if (
        not calibrating_sample_ids
        and not shared_calibration
        and not is_blank_sample_file
        and sample_file.instrument_type == "tof"
    ):
        # Any error, not only an ApiException: the transfer is not an
        # @api_controller, and what it reads is the neighbours' files as well
        # as this one, so an error in it holds this file back with a reason
        # rather than failing its processing.
        try:
            transfer = await calibration_mz_transfer(
                sample_file_id, user_id=user_id, process_id=process_id
            )
        except Exception as error:
            runtime.logger.exception(
                "Failed to transfer an m/z calibration to "
                f"'{sample_file.filename}': {error!r}"
            )
            why = (
                _calibration_error_reason(error)
                if isinstance(error, ApiException)
                else "an unexpected error"
            )
            not_calibrated_reason = (
                f"{not_calibrated_reason}, and the transfer of a neighbouring "
                f"file's calibration failed: {why}"
            )
        else:
            transferred = transfer.applied
            if transferred:
                await record_processing_status(
                    sample_file_id,
                    ProcessingStatus.CALIBRATED,
                    compose_detail(file_note),
                )
            else:
                not_calibrated_reason = (
                    f"{not_calibrated_reason}, and {transfer.reason}"
                )

    # --- Hold back what the match gate would refuse --- #
    # match_compute_sample refuses a sample whose file record is not verified,
    # with a raised warning that ends the whole run - so judge the record here,
    # as calibration left it. A calibration that was not verified leaves the
    # record unverified unless an earlier fit survives it; a skipped
    # calibration leaves whatever an earlier run stored; and a TOF file that
    # was never fitted keeps its converter's record, which matching refuses
    # though the pipeline had no calibrants to fit it with.
    mz_calibration = sample_file.mz_calibration
    if (calibrating_sample_ids or transferred) and matchable_sample_ids:
        mz_calibration = (
            await fetch_sample_file(sample_file_id=sample_file_id)
        ).mz_calibration
    calibration_note: str | None = None
    if matchable_sample_ids and not _is_verified_record(mz_calibration):
        runtime.logger.info(
            "Skipping matching and peak assignment for "
            f"{len(matchable_sample_ids)} sample(s) of '{sample_file.filename}': "
            "the file's m/z calibration is not verified."
        )
        matchable_sample_ids.clear()
        if unmatched_reason is None:
            unmatched_reason = (
                f"Not m/z calibrated: {not_calibrated_reason}. Matching needs a "
                "verified m/z calibration."
                if is_unfitted_record(mz_calibration) and not_calibrated_reason
                else _calibration_failure_detail(mz_calibration)
            )
    elif holds_ms2_only:
        calibration_note = (
            "It records no MS1 scans, so no peaks were detected and there is "
            "nothing to calibrate, match or assign. Its fragmentation scans "
            "are read through its samples."
        )
    elif is_blank_sample_file:
        calibration_note = "Blank measurement: no peaks to calibrate, match or assign."
    elif transferred:
        calibration_note = transfer_note(mz_calibration)
    elif not_calibrated_reason:
        axis = (
            "the acquisition axis"
            if mz_calibration is None
            else "the calibration already on the file"
        )
        calibration_note = f"Not m/z calibrated: {not_calibrated_reason}."
        if shared_calibration:
            calibration_note += f" Matched on {axis}."
    elif mz_calibration is not None and mz_calibration.get("status") == "poor":
        # Verified under a gate that only warns, and matched on.
        calibration_note = _calibration_failure_detail(mz_calibration)
    # A file matched on its calibration says which of its scan ranges that
    # calibration reached only through a neighbour. One held back from
    # matching says why instead, and this note is not part of that.
    calibration_note = compose_detail(
        calibration_note, carried_calibration_note(mz_calibration)
    )

    # --- Match and assign the samples --- #
    for sample in acquisition_samples:
        sample_item_id = sample["sample_item_id"]
        if sample_item_id not in matchable_sample_ids:
            continue

        await match_compute_sample(
            sample_item_id=sample_item_id,
            independent_transaction=False,
            user_id=user_id,
            process_id=gen_id(8),
            parent_id=process_id,
        )

        # Assign peaks (Stage A / database-first only) for the new sample. Runs
        # after matching, isolates its own failures, and lets the parent emit the
        # peak_assignment_reload below.
        await auto_assign_sample_peaks(
            sample_item_id=sample_item_id,
            user_id=user_id,
            parent_id=process_id,
        )

    # --- Schedule rematch tasks for other affected samples --- #
    acquisition_sample_item_ids = {
        sample["sample_item_id"] for sample in acquisition_samples
    }
    # exclude the processed sample
    other_affected_sample_item_ids = (
        all_affected_sample_item_ids - acquisition_sample_item_ids
    )

    if other_affected_sample_item_ids:
        task = asyncio.create_task(
            _rematch_when_slot_free(
                sample_item_ids=other_affected_sample_item_ids,
                independent_transaction=True,  # Handle reloads independently
                user_id=user_id,
                process_id=gen_id(8),
            )
        )
        # asyncio only holds a weak reference to tasks: keep one so the task
        # cannot be garbage-collected mid-run, and observe its outcome so a
        # failure is logged instead of dying as an unretrieved exception.
        _background_tasks.add(task)
        task.add_done_callback(_observe_background_task)

        runtime.logger.info(
            "Started independent rematch task for "
            f"{len(other_affected_sample_item_ids)} affected samples"
        )

    # --- Return processed results with affected IDs for UI reloads --- #
    acquisition_samples = (
        await fetch_affected_sample_data(
            sample_item_ids=[
                sample["sample_item_id"] for sample in acquisition_samples
            ],
            include_objects=True,
        )
    ).affected_samples

    # Recorded last, so that `done` means the run returned: a failure in
    # anything above is recorded as `failed` by the wrapper instead. `done`
    # also means every sample was matched, or a blank, or a sample of a
    # polarity with no MS1 scans, had nothing to match.
    matched = len(matchable_sample_ids)
    unmatched = len(acquisition_sample_item_ids) - matched - len(no_ms1_sample_ids)
    no_ms1_note = compose_detail(
        *(
            f"It records no MS1 scans of polarity '{polarity}': that polarity's "
            "sample is not calibrated, matched or assigned, and its "
            "fragmentation scans are read through it."
            for polarity in sorted(
                {
                    ionization_modes[sample_item_id].ionization_mode_polarity
                    for sample_item_id in no_ms1_sample_ids
                }
            )
        )
    )
    if is_blank_sample_file:
        await record_processing_status(
            sample_file_id,
            ProcessingStatus.DONE,
            compose_detail(calibration_note, file_note),
        )
    elif not unmatched:
        await record_processing_status(
            sample_file_id,
            ProcessingStatus.DONE,
            compose_detail(
                f"Matched {matched} sample{'s' if matched != 1 else ''}."
                if matched
                else None,
                no_ms1_note,
                calibration_note,
                file_note,
            ),
        )
    else:
        skipped = (
            f"Matching and peak assignment were skipped for {unmatched} of its "
            f"{len(acquisition_sample_item_ids)} samples."
            if matched
            else "Matching and peak assignment were skipped."
        )
        await record_processing_status(
            sample_file_id,
            ProcessingStatus.CALIBRATION_FAILED,
            compose_detail(unmatched_reason, skipped, no_ms1_note, file_note),
        )

    return {
        "message": (
            f"Auto-processing complete for {sample_file.filename}, processed "
            f"{len(acquisition_samples) if acquisition_samples else 0} samples."
        ),
        "data": acquisition_samples,
        "_notification_data": {
            "affected_sample_batch_ids": affected_sample_batch_ids,
            "affected_sample_item_ids": list(all_affected_sample_item_ids),
            "instrument": sample_file.instrument,
        },
    }


@api_controller()
async def bind_sample_files(
    sample_file_ids: list[str],
    ionization_mode_ids: list[str],
    user_id: int | None = None,
) -> dict:
    """
    Process files under the ionization modes chosen for them.

    For files whose names bind them to no mode: the ones a ``needs_chemistry``
    status names, one that failed before its samples were made, or one bound
    wrongly by hand. Each file is bound to the chosen mode of each polarity it
    holds and processed as a token would have had it processed - its samples
    created, calibrated and matched - in a detached pipeline per file, behind
    the same ingest gate as every upload. A file that has samples already is
    rebuilt under the chosen modes, as re-processing rebuilds one: its m/z
    calibration is reset, and the pipeline replaces its samples - both once
    the run has bound it, so a file whose chosen mode is deleted before its
    run starts parks with its samples and calibration as they were.
    Re-processing keeps the modes a file bound here has. Neither its
    acquisition record nor its name is asked then, whatever they say:
    choosing here is how a record or a name that says the wrong chemistry is
    overruled, and the choice stands until somebody chooses here again
    (:func:`_chosen_by_a_person`).

    A sample a person made from the file is never touched: the pipeline
    replaces only its own. Such a file - one processed by hand into someone's
    batch, say - keeps its m/z calibration rather than having it reset under
    that sample. If a chosen mode calibrates the file, the new fit marks that
    batch for re-matching, as any new calibration of the file does.

    Each file is claimed - marked ``queued`` - before its pipeline starts, so
    a second choice for the same file is refused rather than starting a second
    run. Refused, each with its reason while the others go ahead: a file
    being processed already, and a file the chosen modes do not fit.

    :param sample_file_ids: The files to bind.
    :type sample_file_ids: list[str]
    :param ionization_mode_ids: The modes chosen, at most one per polarity.
    :type ionization_mode_ids: list[str]
    :param user_id: The person who chose, told how each run ends.
    :type user_id: int | None, optional
    :raises ApiException: 422 when no file could be bound, and a 207 warning
        naming the refused files when only some could be.
    :return: The files started.
    :rtype: dict
    """
    try:
        ionization_modes = await fetch_ionization_modes(ionization_mode_ids)
    except ValueError as e:
        raise ApiException(user_message=str(e), tech_message={}, status_code=422) from e

    async with async_session() as session:
        sample_files = {
            sample_file.sample_file_id: sample_file
            for sample_file in await session.scalars(
                select(SampleFile).where(SampleFile.sample_file_id.in_(sample_file_ids))
            )
        }
        with_user_samples = set(
            await session.scalars(
                select(SampleItem.sample_file_id)
                .where(
                    SampleItem.sample_file_id.in_(sample_file_ids),
                    ~_pipeline_item(),
                )
                .distinct()
            )
        )

    candidates: list[tuple[SampleFile, list[str]]] = []
    refused: list[dict] = []

    def refuse(sample_file_id: str, filename: str | None, message: str) -> None:
        refused.append(
            {"sample_file_id": sample_file_id, "filename": filename, "message": message}
        )

    for sample_file_id in sample_file_ids:
        sample_file = sample_files.get(sample_file_id)
        if sample_file is None:
            refuse(
                sample_file_id,
                None,
                f"Sample file with ID '{sample_file_id}' not found",
            )
            continue
        try:
            chosen = choose_ionization_modes(sample_file, ionization_modes)
        except ValueError as e:
            refuse(sample_file_id, sample_file.filename, str(e))
            continue
        candidates.append((sample_file, [mode.ionization_mode_id for mode in chosen]))

    claimed = set(
        await claim_for_processing(
            [sample_file.sample_file_id for sample_file, _ in candidates],
            "Queued for processing under the chosen chemistry.",
        )
    )
    started = []
    for sample_file, mode_ids in candidates:
        if sample_file.sample_file_id in claimed:
            started.append((sample_file, mode_ids))
        else:
            refuse(
                sample_file.sample_file_id,
                sample_file.filename,
                f"{sample_file.filename} is being processed already",
            )

    reasons = "\n".join(f"{refusal['message']}." for refusal in refused)
    if not started:
        raise ApiException(
            user_message=f"No file could be bound:\n{reasons}",
            tech_message={"refused": refused},
            status_code=422,
        )

    for sample_file, mode_ids in started:
        # A process id of its own, as the single-file process route gives one:
        # without it the run's nested steps have no parent to raise a warning
        # to, so a calibration that finds no calibrant would be reported and
        # swallowed rather than reach the retry loop (calibrate_with_retry).
        await spawn_auto_process_sample_file(
            sample_file_id=sample_file.sample_file_id,
            independent_transaction=True,
            user_id=user_id,
            process_id=gen_id(8),
            instrument=sample_file.instrument,
            ionization_mode_ids=mode_ids,
            reset_calibration=sample_file.sample_file_id not in with_user_samples,
        )

    files = f"{len(started)} file{'' if len(started) == 1 else 's'}"
    message = f"Processing {files} under the chosen chemistry."
    data = {
        "started": [sample_file.sample_file_id for sample_file, _ in started],
        "refused": refused,
    }
    if refused:
        # Partly done, as re-processing and deleting several files report it.
        raise_api_warning(
            f"{message} {len(refused)} could not be bound:\n{reasons}",
            data,
            status_code=207,
        )
    return {"message": message, "data": data}


#: How many failed files a re-processing run's report names one by one before
#: it counts the rest - in its message, and in the notification that carries
#: it. A run takes any number of files, up to every file of an instrument, and
#: a notification is published to every backend process through Redis pub/sub:
#: one that named them all would be the size of the request.
MAX_LISTED_REPROCESS_FAILURES = 10


#: What the status of a file says when a re-processing stopped at detecting
#: its peaks again: the stage, and that its samples are still the ones of its
#: last run.
_PEAKS_NOT_REDETECTED = (
    "Its peaks could not be detected again for re-processing, so its samples "
    "were left as they were."
)

#: What it adds where the m/z calibration those samples were matched on,
#: which the re-processing had reset, could not be put back either.
_CALIBRATION_NOT_RESTORED = (
    "Its m/z calibration could not be put back, so its samples no longer "
    "agree with its peaks. Re-process it again."
)


async def _restore_calibration(
    sample_file: SampleFile, cleared: ClearedMzCalibration
) -> bool:
    """Put back the calibration a re-processing reset, on a file it stopped at.

    A file whose peaks could not be detected again keeps its samples, and
    they were matched on the calibration the reset cleared: without it, the
    m/z each match records is off the file's axis by the factor.

    :param sample_file: The file, as the reset left it.
    :param cleared: What the reset cleared.
    :return: Whether it was put back. A restore that fails is logged here,
        with its error, and not raised: it is one file's, and the run goes
        on to the files after it.
    """
    try:
        await restore_mz_calibration(sample_file, cleared)
    except Exception:  # noqa: BLE001 - one file's failure
        runtime.logger.exception(
            "Could not put back the m/z calibration of sample file "
            f"{sample_file.filename} after its peaks could not be detected "
            "again; its samples no longer agree with its peaks"
        )
        return False
    return True


def _compose_reprocess_failure_message(failed_files: list[dict], header: str) -> str:
    """
    Summarise a re-processing run's failures, naming the files.

    The same shape as the batch calibration and rematch aggregates: the
    header, then one line per failure giving the file and the reason,
    truncated to ``MAX_LISTED_REPROCESS_FAILURES`` entries.

    :param failed_files: Per-file failure records, in the order they failed.
    :type failed_files: list[dict]
    :param header: First line, with the counts.
    :type header: str
    :return: The message naming the files that were not re-processed.
    :rtype: str
    """
    listed = failed_files[:MAX_LISTED_REPROCESS_FAILURES]
    lines = [f"{failed['filename']}: {failed['message']}" for failed in listed]
    remaining = len(failed_files) - len(listed)
    if remaining:
        lines.append(f"...and {remaining} more.")
    return "\n".join([header] + lines)


async def _rewrite_ms2_store(sample_file: SampleFile) -> None:
    """Write a re-processed file's MS2 store again, from its raw file.

    By its census, as the converter writes it: a file whose census holds a
    fragmentation stream gets its store written, one converted before the
    store existed included, and any other has none
    (:func:`mascope_signal.ms2_store.refresh_ms2_store`). A store that cannot
    be written does not stop the re-processing: the file keeps the store it
    had, which a rewrite replaces only whole, and is logged.

    The group inventory then lists the groups of the store the file has now
    (:func:`mascope_backend.api.new.ms2.inventory.write_ms2_inventory`), none
    where it has none; a file whose store could not be written keeps the
    groups it listed. Neither stops the re-processing.

    :param sample_file: The file being re-processed.
    """
    # Read on the loop: an attached ORM instance's attributes are not read in
    # the worker thread.
    filename = sample_file.filename
    sample_file_id = sample_file.sample_file_id
    try:
        await asyncio.to_thread(refresh_ms2_store, filename)
    except Exception:  # noqa: BLE001 - one file's store, never its re-processing
        runtime.logger.opt(exception=True).warning(
            f"Could not write the MS2 store of {filename} again for its "
            "re-processing; it keeps the store it had"
        )
        return
    try:
        await write_ms2_inventory(sample_file_id, filename)
    except Exception:  # noqa: BLE001 - one file's inventory, never its re-processing
        runtime.logger.opt(exception=True).warning(
            f"Could not list the MS2 groups of {filename} again for its "
            "re-processing; the MS2 store backfill lists them"
        )


def _reprocessing_rebuild(
    per_stream: bool | None,
    independent_transaction: bool,
    affected_sample_batch_ids: set[str],
) -> Callable[[SampleFile], Awaitable[str | None]]:
    """What a re-processing does to a file once its run has bound it.

    Handed to the pipeline as its ``rebuild``, which awaits it after the
    binding and before any sample is made, so that a file the run parks - a
    token renamed, a kept mode deleted or a binding moved while the batch
    waited - keeps its calibration, its peaks and its samples. In this order:

    - the m/z calibration is reset. Orbitrap calibration is cumulative (the
      file's m/z axes are rescaled in place), so without this a re-processed
      file silently keeps its previous calibration. A failed reset keeps the
      old calibration, and the file is rebuilt all the same;
    - where ``per_stream`` is not None, the file's peaks are detected again
      under it: after the reset, so on the acquisition axis, as a first
      conversion detects them, and before the samples are cleared, so that a
      file whose peaks could not be detected keeps them;
    - its MS2 store is written again (:func:`_rewrite_ms2_store`), which
      never stops the rebuild;
    - every sample item of the file is cleared
      (:func:`_clear_sample_items_for_reprocessing`), and the batches they
      were in are added to ``affected_sample_batch_ids``.

    Each step is done once: an attempt that raises in a later step is
    retried by the pipeline from that step, with what the reset cleared
    still in hand.

    :param per_stream: The file's decision (:func:`redetection_decision`).
    :param independent_transaction: Whether the clearing emits its own
        deletion events.
    :param affected_sample_batch_ids: The re-processing's batches to reload.
    :return: The rebuild. It returns None once the file is cleared, or the
        message for whoever asked when its peaks could not be detected
        again; the file is then left as it was, its calibration put back,
        and its status says so.
    """
    cleared: ClearedMzCalibration | None = None
    reset = detected = stored = False

    async def rebuild(sample_file: SampleFile) -> str | None:
        nonlocal cleared, reset, detected, stored
        if not reset:
            reset = True
            try:
                cleared = await reset_mz_calibration(sample_file)
            except Exception:  # noqa: BLE001 - reset is best-effort per file
                runtime.logger.exception(
                    "Failed to reset m/z calibration for "
                    f"'{sample_file.filename}' before re-processing; the "
                    "previous calibration remains in effect."
                )
        if per_stream is not None and not detected:
            try:
                await redetect_peaks(sample_file, per_stream)
            except Exception as e:  # noqa: BLE001 - one file's failure
                runtime.logger.exception(
                    "Could not detect the peaks of sample file "
                    f"{sample_file.filename} again for its re-processing"
                )
                # A detection that fails leaves the peak store as it was, on
                # the acquisition axis the reset left. The samples kept were
                # matched on the calibration the reset cleared, so it goes
                # back on, as a parked file keeps the calibration its samples
                # were matched on.
                unrestored = ""
                if cleared is not None and not await _restore_calibration(
                    sample_file, cleared
                ):
                    unrestored = f" {_CALIBRATION_NOT_RESTORED}"
                # The run stops here, and records nothing of how it ended:
                # this does. The error's own text can hold a path, so the
                # status names the stage, and the report adds only the kind
                # of failure, in the words a failed file's status uses.
                await _record_failed(
                    sample_file.sample_file_id,
                    ValueError(f"{_PEAKS_NOT_REDETECTED}{unrestored}"),
                )
                return f"{_PEAKS_NOT_REDETECTED} {_failure_detail(e)}{unrestored}"
            detected = True
        if not stored:
            stored = True
            await _rewrite_ms2_store(sample_file)
        affected_sample_batch_ids.update(
            await _clear_sample_items_for_reprocessing(
                sample_file_id=sample_file.sample_file_id,
                independent_transaction=independent_transaction,
            )
        )
        return None

    return rebuild


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    success_reload=[
        ("match", "affected_sample_batch_ids"),
        ("peak_assignment", "affected_sample_batch_ids"),
    ],
    error_notification_rooms=["user_id"],
    error_reload=[
        ("match", "affected_sample_batch_ids"),
        ("peak_assignment", "affected_sample_batch_ids"),
    ],
)
async def re_process_sample_files(
    sample_file_ids: list[str],
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
) -> dict:
    """
    Re-processes multiple sample files by their unique IDs.

    Steps:
    - Validate all sample files exist and have no user-created samples
    - For each file: ask the acquisition method of one whose samples nothing
      else binds, where the method rung is on, and leave it as it is if the
      method declines; run the auto-process pipeline, which, once it has
      bound the file, resets its calibration, detects its peaks again where
      the deployment's scan-stream setting can give it another peak store
      than it has or the file has outgrown its pooled store, writes its MS2
      store again, and deletes its existing
      sample items (:func:`_reprocessing_rebuild`), so that a file it parks
      keeps them
    - Return aggregated results

    :param sample_file_ids: List of IDs of the sample files to re-process
    :type sample_file_ids: list[str]
    :param independent_transaction: Indicates whether this operation should be treated
                                    as a standalone transaction.
    :type independent_transaction: bool, optional
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking
    :type process_id: str | None, optional
    :return: Processing results with aggregated data
    :rtype: dict
    """
    processed_count = 0
    failed_files = []
    affected_sample_batch_ids = set()

    # --- Validate all sample files exist and collect data --- #
    async with async_session() as session:
        result = await session.execute(
            select(SampleFile).where(SampleFile.sample_file_id.in_(sample_file_ids))
        )
        # In the order the request names them, not in the order the rows come
        # back: a file's acquisition method is asked just before its turn, and
        # the files ahead of it can change the answer, so which files are
        # ahead of it is the request's to say.
        position = {
            sample_file_id: i
            for i, sample_file_id in enumerate(dict.fromkeys(sample_file_ids))
        }
        sample_files = sorted(
            result.scalars().all(), key=lambda sf: position[sf.sample_file_id]
        )

    found_ids = {sf.sample_file_id for sf in sample_files}
    missing_ids = set(sample_file_ids) - found_ids

    for missing_id in missing_ids:
        failed_files.append(
            {
                "sample_file_id": missing_id,
                "filename": "unknown",
                "message": f"Sample file with ID '{missing_id}' not found",
            }
        )

    if not sample_files:
        message = f"None of the {len(sample_file_ids)} sample files found"
        raise ApiException(
            user_message=message,
            tech_message={"failed_files": failed_files[:MAX_LISTED_REPROCESS_FAILURES]},
            status_code=404,
        )

    # --- Check for user-created samples --- #
    async with async_session() as session:
        # Query for found_ids
        result = await session.execute(
            select(SampleItem, SampleBatch)
            .join(
                SampleBatch, SampleItem.sample_batch_id == SampleBatch.sample_batch_id
            )
            .where(
                SampleItem.sample_file_id.in_(found_ids),
                ~_pipeline_item(),
            )
        )
        user_created_samples = result.all()

        # The files with a sample a person chose the chemistry of. One query
        # for the run, so that the modes of a file's samples are read ahead
        # of its record and its name only where there may be a choice to
        # keep, and not for every file selected.
        result = await session.execute(
            select(SampleItem.sample_file_id)
            .where(
                SampleItem.sample_file_id.in_(found_ids),
                _pipeline_item(),
                SampleItem.bound_by == "explicit",
            )
            .distinct()
        )
        hand_chosen = {sample_file_id for (sample_file_id,) in result.all()}

    # Map sample_file_id → (sample_item, batch) for fast lookup
    user_samples_dict = {
        sample_item.sample_file_id: (sample_item, batch)
        for sample_item, batch in user_created_samples
    }

    # --- Validate each file --- #
    valid_sample_files = []
    # Files a person chose the chemistry of, and files nothing binds now,
    # re-processed under the modes their samples have.
    kept_modes: dict[str, KeptModes] = {}
    # Files with samples whose name and samples bind them no longer, where the
    # method rung is on: what their name and their record said, for the
    # reason their method's refusal gives.
    ask_its_method: dict[str, tuple[NoTokenMatchError, str | None]] = {}

    for sample_file in sample_files:
        # Check for user-created samples
        if sample_file.sample_file_id in user_samples_dict:
            sample_item, batch = user_samples_dict[sample_file.sample_file_id]
            failed_files.append(
                {
                    "sample_file_id": sample_file.sample_file_id,
                    "filename": sample_file.filename,
                    "message": (
                        "Cannot re-process file as it is associated with user-created "
                        f"sample in the batch {batch.sample_batch_name}."
                    ),
                }
            )
            continue

        # What a person chose first: the file goes through under the modes
        # they chose, and neither its record nor its name is asked
        # (:func:`_chosen_by_a_person`). Sent to the pipeline with no modes
        # of its own it would be bound by its record or its name again, and
        # the choice would be undone with nothing to say so.
        #
        # Then rung 0, as the pipeline has it. A record that binds the file
        # is read there ahead of the name, so nothing below is asked: the
        # file goes through with no modes of its own, whatever its name says
        # and whatever its record or a token bound it to before.
        #
        # Asked here and not left to the pipeline, because the answer says
        # what the pipeline is started with, and a file started with modes
        # of its own is not asked its record there. A record that binds
        # nothing is no answer, so such a file is judged below as one with
        # no record is, and what its record named goes into the reason if it
        # is refused.
        try:
            modes_it_has = (
                await _kept_modes(sample_file)
                if sample_file.sample_file_id in hand_chosen
                else None
            )
            if _chosen_by_a_person(modes_it_has):
                kept_modes[sample_file.sample_file_id] = modes_it_has
                valid_sample_files.append(sample_file)
                continue
            declared, undeclared = await _modes_its_record_declares(sample_file)
        except Exception:
            # A reading that fails is not taken for "nobody chose" or for a
            # record that binds nothing. Judging the file by its name and
            # its samples instead would be acting on a guess: it undoes a
            # choice, or rebuilds a file under the modes it has while its
            # record names others. Refused with nothing touched, and asked
            # again when Re-process is.
            #
            # The report says which read failed and not what the error said.
            # It goes to whoever pressed Re-process, and a fault's own text
            # can hold SQL with its bound parameters (:func:`_failure_detail`),
            # so that text is left to the log below - here and in the
            # refusals like this one further down.
            failed_files.append(
                {
                    "sample_file_id": sample_file.sample_file_id,
                    "filename": sample_file.filename,
                    # Either read: the modes its samples have come first.
                    "message": (
                        "Failed to read its acquisition record, or the modes "
                        "its samples have, so it was left as it is. "
                        "Re-process it again."
                    ),
                }
            )
            runtime.logger.exception(
                "Unexpected error reading the acquisition record, or the modes "
                f"of the samples, of sample file {sample_file.filename}"
            )
            continue
        if declared:
            valid_sample_files.append(sample_file)
            continue

        # Verify ionization modes are defined properly
        no_token: NoTokenMatchError | None = None
        try:
            await resolve_ionization_modes_by_tokens(sample_file)
        except NoTokenMatchError as e:
            no_token = e
        except ValueError as ve:
            # Tokens that match, but not one mode per polarity: a
            # configuration to fix, which no earlier binding stands in for.
            failed_files.append(
                {
                    "sample_file_id": sample_file.sample_file_id,
                    "filename": sample_file.filename,
                    "message": _beside_the_declaration(undeclared, str(ve)),
                }
            )
            continue
        except Exception:
            # Other unexpected errors
            failed_files.append(
                {
                    "sample_file_id": sample_file.sample_file_id,
                    "filename": sample_file.filename,
                    "message": (
                        "Failed to resolve ionization modes, so it was left "
                        "as it is. Re-process it again."
                    ),
                }
            )
            runtime.logger.exception(
                "Unexpected error resolving ionization modes for sample file "
                f"{sample_file.filename}"
            )
            continue

        if no_token is not None:
            # A file nothing binds now - the token that bound it was renamed,
            # its record's token was taken off the mode, or it was given a
            # chemistry before samples recorded how - keeps the modes its
            # samples were created under. Read before they are cleared, and
            # outside the except clause, where an error would escape the
            # handlers that keep one file's failure its own.
            #
            # No modes to keep is what three files say: one with no samples,
            # one whose samples no longer give a mode per polarity - a mode
            # deleted since leaves them with none, the column being ON DELETE
            # SET NULL - and one whose samples could not be read. Where the
            # method rung is on, the first goes on to the pipeline, the second
            # only once its method has been asked, and the third not at all,
            # so the samples are counted beside the modes.
            #
            # A file of fragmentation scans alone says it too, and goes on
            # whatever the rung: the pipeline files it without a chemistry, so
            # it never waits for one, and the MS2 sample a run clears is filed
            # again by that run. Read off its census, once its samples were
            # read: a file whose samples could not be read is left as it is.
            by_method = routes_on_method_binding()
            try:
                kept = await _kept_modes(sample_file)
                unbound_samples = (
                    await _pipeline_item_count(sample_file.sample_file_id)
                    if kept is None and by_method
                    else 0
                )
                filed_alone = kept is None and records_only_fragmentation_scans(
                    await read_scan_streams(sample_file.filename)
                )
            except Exception as e:  # noqa: BLE001 - one file's failure
                runtime.logger.info(
                    f"Could not read the modes of sample file {sample_file.filename}'s "
                    f"samples: {e}"
                )
                if by_method:
                    # Not taken for a file with no samples: that one is sent
                    # on to be cleared and rebuilt, and this one may have
                    # samples, with modes that still bind it. The error's
                    # own text stays in the log above, as for the record.
                    failed_files.append(
                        {
                            "sample_file_id": sample_file.sample_file_id,
                            "filename": sample_file.filename,
                            "message": (
                                "Failed to read the modes its samples have, so "
                                "it was left as it is. Re-process it again."
                            ),
                        }
                    )
                    continue
                kept, unbound_samples, filed_alone = None, 0, False
            if kept is None and not (by_method or filed_alone):
                failed_files.append(
                    {
                        "sample_file_id": sample_file.sample_file_id,
                        "filename": sample_file.filename,
                        "message": _beside_the_declaration(undeclared, str(no_token)),
                    }
                )
                continue
            if kept is None and unbound_samples and not filed_alone:
                # Samples, and no modes to keep from them. Not left to the
                # method unasked as the file below is: one the method cannot
                # place would be claimed and run only to park, which says
                # less than the method's reason and remedy do. The run binds
                # it before it touches anything of it, so a park would still
                # leave it its samples. Its method is asked first, as the run
                # asks it, just before the file is claimed below rather than
                # here: a file ahead of it in this batch that its record or a
                # token binds teaches its method's binding as it is bound,
                # and can make the method's answer for this file another by
                # then.
                ask_its_method[sample_file.sample_file_id] = (no_token, undeclared)
            elif kept is None:
                # No token, and no samples to keep - but the pipeline can
                # still place the file: this deployment lets an acquisition
                # method bind it, or the file records fragmentation scans
                # alone, which are filed without a chemistry (its MS2 sample,
                # which the rebuild clears, is filed again). So it goes
                # through with no modes of its own and the pipeline decides.
                # The method is not asked here first: such a file has no
                # samples a run could cost it, or only an MS2 part its run
                # files again.
                #
                # It parks again if the method cannot place it, which is where
                # it already is, with a detail naming both reasons instead of
                # the token alone. Refusing it here is what made selecting
                # every parked file and pressing Re-process - the first thing
                # a site does after switching the flag on - report "no tokens"
                # for files the pipeline would have bound.
                runtime.logger.debug(
                    f"{sample_file.filename} has no token and no samples to "
                    "keep; its acquisition method may still bind it, or its "
                    "fragmentation scans be filed without a chemistry"
                )
            else:
                kept_modes[sample_file.sample_file_id] = kept

        # Passed all validations
        valid_sample_files.append(sample_file)

    # --- Process valid files --- #
    # Each file is reset, cleared and rebuilt in its own run, once that run
    # has bound it (_reprocessing_rebuild). Resetting the calibration and
    # deleting the sample items for the whole batch up front would commit
    # destruction the loop has not caught up with yet: a run that stops
    # partway - a worker killed mid-deploy, an unhandled failure - would leave
    # every file it never reached with no sample items at all and no
    # calibration, which is worse than the half-processed state re-processing
    # is meant to repair.
    for sample_file in valid_sample_files:
        try:
            # What the file's peaks are to be detected by, as the deployment
            # is set now: a re-processing is the one run that decides it
            # again. Read before the file is claimed, while refusing it costs
            # it nothing: a file whose streams cannot be read cannot be told
            # from one whose peaks have to be detected apart, so it keeps the
            # status of its last run and all of its samples.
            try:
                per_stream = await redetection_decision(sample_file)
            except Exception:  # noqa: BLE001 - one file's failure
                # The report says which read failed and not what the error
                # said, as the refusals above do: here that text can hold a
                # path of the filestore. INFO, with the error: a file that
                # cannot be read is that file's condition, and whoever asked
                # is told of it in the result.
                runtime.logger.opt(exception=True).info(
                    "Could not read how the peaks of sample file "
                    f"{sample_file.filename} are to be detected for its "
                    "re-processing"
                )
                failed_files.append(
                    {
                        "sample_file_id": sample_file.sample_file_id,
                        "filename": sample_file.filename,
                        "message": (
                            "Could not read its scan streams or its peak "
                            "store, which say how its peaks are to be "
                            "detected, so nothing of it was changed."
                        ),
                    }
                )
                continue
            # The method of a file with samples that nothing else binds, asked
            # as the run asks it and as late as nothing of the file is touched
            # yet: what the files ahead of it taught is in the answer. A file
            # it binds goes on with no modes of its own, and its run asks
            # again; one it declines is left as it is, with the method's
            # reason. A binding that moves between here and the run parks the
            # file with its samples kept, as a token or a kept mode removed
            # meanwhile does.
            if sample_file.sample_file_id in ask_its_method:
                no_token, undeclared = ask_its_method[sample_file.sample_file_id]
                try:
                    _routed, declined = await resolve_modes_by_method_binding(
                        sample_file, await read_scan_streams(sample_file.filename)
                    )
                except Exception:  # noqa: BLE001 - one file's failure
                    # Not taken for a binding or for a refusal: the file is
                    # left as it is. INFO, with the error, as the read of its
                    # peaks' detection above: one file of the batch, which
                    # whoever asked is told of in the result, and whose
                    # fault's text stays in the log.
                    runtime.logger.opt(exception=True).info(
                        "Could not ask the acquisition method of sample file "
                        f"{sample_file.filename} for its re-processing"
                    )
                    failed_files.append(
                        {
                            "sample_file_id": sample_file.sample_file_id,
                            "filename": sample_file.filename,
                            "message": (
                                "Failed to ask its acquisition method, so it "
                                "was left as it is. Re-process it again."
                            ),
                        }
                    )
                    continue
                if declined is not None:
                    failed_files.append(
                        {
                            "sample_file_id": sample_file.sample_file_id,
                            "filename": sample_file.filename,
                            "message": _beside_the_declaration(
                                undeclared,
                                _declined_with_its_samples(no_token, declined),
                            ),
                        }
                    )
                    continue
            # Before its run: until the rebuild records its own stages, the
            # row would still say how the last run ended - `done` on a file
            # with no samples, if a restart cut in - and an in-progress
            # status is what a restart marks failed. A file another run has
            # claimed meanwhile is left to it.
            if not await claim_for_processing(
                [sample_file.sample_file_id], "Queued for re-processing."
            ):
                failed_files.append(
                    {
                        "sample_file_id": sample_file.sample_file_id,
                        "filename": sample_file.filename,
                        "message": f"{sample_file.filename} is being processed already",
                    }
                )
                continue
            # Set for a file a person chose the chemistry of, and for one
            # nothing binds now: it is re-processed under the modes its own
            # samples held, carrying their provenance.
            kept = kept_modes.get(sample_file.sample_file_id)
            result = await auto_process_sample_file(
                sample_file_id=sample_file.sample_file_id,
                independent_transaction=False,
                user_id=user_id,
                process_id=gen_id(8),
                parent_id=process_id,
                ionization_mode_ids=kept.mode_ids if kept else None,
                kept_provenance=kept.provenance if kept else None,
                # Its calibration reset, its peaks detected again and its
                # samples cleared only once the run has bound it: a file the
                # run parks keeps all three.
                rebuild=_reprocessing_rebuild(
                    per_stream, independent_transaction, affected_sample_batch_ids
                ),
            )
            if result.get("status") in ("parked", "failed"):
                # Parked, two ways. What bound it at the validation above - a
                # token in its name, the one its record names, or a mode kept
                # from its samples - was removed while the batch waited; or
                # neither bound it and this deployment routes on method
                # bindings, which is the file the validation lets through on
                # purpose: one with no samples, or one whose method bound it
                # before its claim and no longer did by its run. Either way it
                # needs a chemistry and was not re-processed, and kept what it
                # had; the pipeline's own message says which. Failed: its
                # peaks could not be detected again, and the rebuild left it
                # as it was and says so.
                failed_files.append(
                    {
                        "sample_file_id": sample_file.sample_file_id,
                        "filename": sample_file.filename,
                        "message": result["message"],
                    }
                )
                continue

            processed_count += 1

            # Collect notification data
            file_notification_data = result.get("_notification_data", {})
            if "affected_sample_batch_ids" in file_notification_data:
                affected_sample_batch_ids.update(
                    file_notification_data["affected_sample_batch_ids"]
                )
        except ApiException as ae:
            failed_files.append(
                {
                    "sample_file_id": sample_file.sample_file_id,
                    "filename": sample_file.filename,
                    "message": f"Processing failed: {ae.user_message}",
                }
            )
        except Exception as e:
            # Not the pipeline's: whatever it raises reaches this loop as an
            # ApiException, logged where it was raised and worded for a
            # person. This is the claim failing, a fault
            # nothing else logs, so it is logged here and the report names
            # only its kind, in the words a failed file's status uses.
            runtime.logger.exception(
                f"Unexpected error re-processing sample file {sample_file.filename}"
            )
            failed_files.append(
                {
                    "sample_file_id": sample_file.sample_file_id,
                    "filename": sample_file.filename,
                    "message": f"Processing failed: {_failure_detail(e)}",
                }
            )

    # --- Prepare response --- #
    total_files = len(sample_file_ids)
    failed_count = len(failed_files)
    # Counts and the failures the message names, not a record per file. The
    # batches are what the reloads are addressed to, and they sit under
    # `_notification_data` on the failure paths too: that is where the
    # background-task decorator looks for an error's reload rooms.
    notification_data = {
        "summary": {
            "processed": processed_count,
            "failed": failed_count,
            "total": total_files,
        },
        "failed_files": failed_files[:MAX_LISTED_REPROCESS_FAILURES],
        "affected_sample_batch_ids": list(affected_sample_batch_ids),
    }
    # Determine status and message
    if failed_count == 0:
        message = f"Successfully re-processed {processed_count} sample files."
        return {
            "message": message,
            "_notification_data": notification_data,
        }
    elif processed_count == 0:
        message = _compose_reprocess_failure_message(
            failed_files, f"Failed to re-process all {total_files} sample files."
        )
        raise ApiException(
            user_message=message,
            tech_message={"_notification_data": notification_data},
            status_code=422,
        )
    else:
        message = _compose_reprocess_failure_message(
            failed_files,
            f"Re-processed {processed_count} files successfully, "
            f"{failed_count} files failed.",
        )
        raise_api_warning(
            message, {"_notification_data": notification_data}, status_code=207
        )


async def modes_to_rebind(sample_file_id: str) -> KeptModes | None:
    """The modes to process a file under again, when its samples decide them.

    Two files keep the modes their samples were made under, as re-processing
    keeps them. One is a file a person chose the chemistry of: what they
    chose stands ahead of its acquisition record and of its name, and neither
    is asked (:func:`_chosen_by_a_person`). The other is a file that neither
    its record nor a token binds, which has nothing to bind it again.

    None leaves the binding to the run: the record, a token or, where that
    rung is on, the acquisition method binds the file, or the run finds that
    none does and parks it. The record is asked before the name, as the run
    asks it, so a file its record binds is not rebuilt under whatever it or
    a token bound it to before. A record that cannot be read fails the
    request, which has claimed nothing yet, and so do the modes of the
    file's samples: neither is guessed at.

    Not only a file somebody chose a chemistry for. A file a token bound
    months ago reaches this too, once that token has been renamed or
    deleted - which is why what comes back carries each mode's own
    provenance rather than being treated as a choice.

    **A file with samples that nothing binds is refused.** No modes to keep
    is what a parked file with no samples says, and that one is the run's to
    bind or park again. A file whose samples no longer give a mode per
    polarity says it too - a mode deleted since leaves them with none, the
    column being ``ON DELETE SET NULL`` - and started with no modes, a run
    would park it unless its acquisition method binds it. So the samples are
    counted beside the modes, as re-processing counts them. Where the
    deployment routes on method bindings, the method is asked here as the
    run asks it (:func:`resolve_modes_by_method_binding`, on the file's
    scan-stream census), and a file it binds is left to the run, which asks
    again and rebuilds the file under that chemistry. A file nothing binds -
    the method declines, or the rung is off - is refused here, where nothing
    of it is claimed yet: the request says why at once, with the method's
    own reason where it was asked, and leaves the file's status as it was.
    A run binds a file before it clears anything of it
    (:func:`_delete_partial_acquisition_items`), so a file whose method
    stops binding it between this check and its run parks with its samples
    as they were. Samples that cannot be counted fail the request too, and
    are not taken for none.

    Re-processing asks the method of such a file too, and refuses one it
    declines on the same terms. It asks just before it claims the file
    rather than before its batch starts: it clears a file's samples before
    its run, so a file whose method stops binding it in between parks with
    its samples gone, and a file ahead of it in the batch that its record or
    a token binds teaches its method's binding as it is bound.

    Not refused: a file of fragmentation scans alone with no token. Its
    sample is the MS2 part its run filed without a chemistry, and the run
    files that again (``process/ms2_parts.py``).

    A name whose tokens match, but not one mode per polarity, is refused on
    the same terms, with the rung on or off. It is a configuration to fix,
    which no earlier binding stands in for and the method is never asked
    about, so the modes the file's samples have are not kept: the run would
    park the file on its name.

    :param sample_file_id: The file.
    :raises ApiException: 422 when the file has samples and the run could
        only park it: its record does not bind it, and its name has no
        token while its samples give no modes and the method does not bind
        it either, or has ambiguous tokens.
    :return: The modes its samples have with how each was bound, or None.
    """
    sample_file = await fetch_sample_file(sample_file_id=sample_file_id)
    kept = await _kept_modes(sample_file)
    if _chosen_by_a_person(kept):
        return kept
    declared, undeclared = await _modes_its_record_declares(sample_file)
    if declared:
        return None
    no_token: NoTokenMatchError | None = None
    ambiguous: ValueError | None = None
    try:
        await resolve_ionization_modes_by_tokens(sample_file)
    except NoTokenMatchError as e:
        no_token = e
    except ValueError as e:
        ambiguous = e
    if no_token is None and ambiguous is None:
        return None
    if no_token is not None and kept is not None:
        return kept
    # Read once: it says whether the file holds fragmentation scans alone,
    # and it is what the method rung reads.
    streams = (
        await read_scan_streams(sample_file.filename) if no_token is not None else None
    )
    if no_token is not None and records_only_fragmentation_scans(streams):
        # An acquisition of fragmentation scans alone, which its run files
        # without a chemistry: the sample it has is its MS2 part, which has
        # no mode, and the run files it again after clearing it. Nothing of
        # it waits for a chemistry, so nothing is lost, as it is in
        # re-processing (filed_alone).
        return None
    if not await _pipeline_item_count(sample_file_id):
        return None
    if no_token is not None and routes_on_method_binding():
        # Asked as the run asks it. The run asks again, so the answer here
        # only decides whether the file is refused before it is claimed.
        _routed, declined = await resolve_modes_by_method_binding(sample_file, streams)
        if declined is None:
            return None
        reason = _declined_with_its_samples(no_token, declined)
    elif no_token is not None:
        reason = (
            f"{str(no_token).rstrip('.')}. The ionization modes its samples "
            "were made under no longer bind it either, so it was left as it "
            "is. Choose its chemistry in Raw files to rebuild it."
        )
    else:
        # The two ways out the run's own park offers such a name: its
        # tokens, and a chemistry chosen by hand, which stands ahead of it.
        reason = (
            f"{str(ambiguous).rstrip('.')}. {CHOOSE_CHEMISTRY} It was left as it is."
        )
    raise ApiException(
        user_message=_beside_the_declaration(undeclared, reason),
        tech_message={},
        status_code=422,
    )


async def _kept_modes(sample_file: SampleFile) -> KeptModes | None:
    """The modes a file's samples have, when they still bind it.

    :return: One mode per polarity of the file with the provenance its
        samples recorded, or None when its samples do not give one - it has
        none, or a mode was deleted since.
    """
    held = await _acquisition_item_provenance(sample_file.sample_file_id)
    if not held:
        return None
    try:
        # The current versions: a file is re-processed under its setups as
        # they stand, which may be later versions than its items were bound
        # under. Their provenance is the items' all the same.
        current = await current_ionization_modes(list(held))
        modes = choose_ionization_modes(
            sample_file,
            list({mode.ionization_mode_id: mode for mode in current.values()}.values()),
        )
    except ValueError:
        return None
    provenance = {
        mode.ionization_mode_id: held[held_id] for held_id, mode in current.items()
    }
    mode_ids = [mode.ionization_mode_id for mode in modes]
    return KeptModes(
        mode_ids=mode_ids,
        provenance={mode_id: provenance[mode_id] for mode_id in mode_ids},
    )


async def _clear_sample_items_for_reprocessing(
    sample_file_id: str,
    independent_transaction: bool,
) -> set[str]:
    """Delete one file's sample items immediately before it is re-processed.

    Called per file by :func:`_reprocessing_rebuild`, once the file's run has
    bound it, rather than for the whole batch up front, so the deletion is
    never committed further ahead than the rebuild that follows it, and a
    file the run cannot bind keeps its samples.

    Unlike :func:`_delete_partial_acquisition_items` this removes every sample
    item on the file, not only the ACQUISITION ones - re-processing has already
    refused any file carrying user-created samples.

    :param sample_file_id: File whose sample items are being rebuilt.
    :param independent_transaction: Whether to emit deletion events itself.
    :return: Batch IDs the removed items belonged to, for UI reloads.
    """
    going = SampleItem.sample_file_id == sample_file_id
    async with async_session() as session:
        batch_peaks = await read_members_going(session, going)
        # Read the fields out inside the session: the rows are gone by the time
        # the notifications below are emitted.
        removed = [
            (item.sample_item_id, item.sample_batch_id)
            for item in (
                (await session.execute(select(SampleItem).where(going))).scalars().all()
            )
        ]
        await session.execute(delete(SampleItem).where(going))
        await session.commit()
    await settle_batch_peaks(batch_peaks)

    affected_sample_batch_ids = {batch_id for _, batch_id in removed}
    if independent_transaction:
        for sample_item_id, sample_batch_id in removed:
            await emit_record_deleted(
                record_type="sample",
                record_id=sample_item_id,
                room=sample_batch_id,
            )
    return affected_sample_batch_ids


async def _with_live_bindings(
    provenance: dict[str, ItemProvenance],
) -> dict[str, ItemProvenance]:
    """The same provenance with any vanished binding dropped to None.

    ``ON DELETE SET NULL`` reads as a blanket guarantee and is not one: it
    rewrites rows that exist when the delete runs, and says nothing about a
    row inserted a minute later. A binding id is read before the items are
    written - at the rung, and for a re-process during validation, which can
    be minutes earlier - so a binding deleted in between would fail the whole
    file's processing on the foreign key.

    Losing the id costs an item its link to the binding, which is provenance.
    Failing the insert costs the file its samples. So the id goes and the rung
    stays: "bound by its acquisition method" is still true of that item.

    :param provenance: How each mode came to bind the file.
    :return: The same map, with ids no longer in ``method_binding`` cleared.
    :rtype: dict[str, ItemProvenance]
    """
    wanted = {
        held.method_binding_id
        for held in provenance.values()
        if held.method_binding_id is not None
    }
    if not wanted:
        return provenance
    async with async_session() as session:
        live = set(
            (
                await session.scalars(
                    select(MethodBinding.method_binding_id).where(
                        MethodBinding.method_binding_id.in_(wanted)
                    )
                )
            ).all()
        )
    gone = wanted - live
    if not gone:
        return provenance
    runtime.logger.info(
        f"{len(gone)} method binding(s) were deleted while this file was "
        "processed, so its samples record the rung that bound them and no "
        "binding row"
    )
    return {
        mode_id: (
            held
            if held.method_binding_id in live or held.method_binding_id is None
            else ItemProvenance(held.bound_by, None)
        )
        for mode_id, held in provenance.items()
    }


def acquisition_batch_name(sample_file: SampleFile, mode_name: str) -> str:
    """The name of the daily batch of a file's samples bound to a mode.

    ``"<date> <mode name> acquisition"``, dated off the file's
    instrument-local time. A mode's name is free text, so the batch of MS2
    samples filed without a chemistry is named to end otherwise
    (``process/ms2_parts.py``, ``MS2_BATCH_SUFFIX``). The batch's natural key
    is its dataset, name and polarity, not its mode, so the two must never
    share a name.

    :param sample_file: The file.
    :param mode_name: The name of the mode its samples are bound to.
    :return: The batch name.
    """
    return f"{sample_file.datetime.strftime('%Y-%m-%d')} {mode_name} acquisition"


async def create_acquisition_batches_and_items(
    sample_file: SampleFile,
    dataset_id: str,
    ionization_modes: list[IonizationMode],
    provenance: dict[str, ItemProvenance],
) -> tuple[list[dict], list[dict]]:
    """
    Create ACQUISITION batches and sample items for each ionization mode of sample file.

    For each ionization mode the file was bound to:
    - Get or create daily ACQUISITION batch in provided acquisition dataset
    - Create ACQUISITION sample item within the batch
    - Configure batch with appropriate target collections and ionization mechanisms

    Each item records how it was bound, so that how a file was routed is a
    column rather than a reconstruction
    (``docs/dev/ingest_routing_and_splitting.md``, section 5.2). An item bound
    by its acquisition method also names the binding row that did it; every
    other rung leaves that empty, there being no row to name.

    :param sample_file: Sample file record containing polarities and metadata
    :type sample_file: SampleFile
    :param dataset_id: ID of ACQUISITION dataset to create batches in
    :type dataset_id: str
    :param ionization_modes: The modes the file is bound to, one per polarity
    :type ionization_modes: list[IonizationMode]
    :param provenance: How each mode came to bind this file, by mode id.
        Required rather than defaulted: a caller that forgot it would record
        every item as routed by nothing, which is what NULL already means for
        the items processed before this was recorded. A mode missing from it
        gets exactly that, which is what a mode kept from an item predating
        the column should say.
    :type provenance: dict[str, ItemProvenance]
    :return: Tuple of (created sample items, created/retrieved batches)
    :rtype: tuple[list[dict], list[dict]]
    """
    sample_items_to_create = []
    acquisition_sample_batches = []
    provenance = await _with_live_bindings(provenance)

    # The rows of the file's scan streams, and the one each item below reads
    # (process.streams): its polarity's composite where the file holds one,
    # else the polarity's one stream, else none, which is an item over every
    # MS1 scan of its polarity as before.
    found = await read_store_streams(sample_file.filename)
    rows = (
        await sync_stream_rows(sample_file.sample_file_id, found)
        if found.streams
        else StreamRows()
    )

    for ionization_mode in ionization_modes:
        # --- Generate daily ACQUISITION batch name for this ionization mode ---
        ion_mode_name = ionization_mode.ionization_mode_name
        batch_name = acquisition_batch_name(sample_file, ion_mode_name)

        # --- Get or create daily ACQUISITION batch for this ionization mode ---
        # Get DIAGNOSTICS and CALIBRATION target collections for ACQUISITION
        # batches. Resolved before the call because it only reads attributes of
        # the already-loaded ionization mode - no query - and the get-or-create
        # needs them ready for the branch that inserts.
        target_collection_ids = []
        if ionization_mode.diagnostic_collection_id:
            target_collection_ids.append(ionization_mode.diagnostic_collection_id)
        if ionization_mode.calibration_collection_id:
            target_collection_ids.append(ionization_mode.calibration_collection_id)

        # Mutual exclusion lives in the database: the batch's natural key is
        # constrained by uq_sample_batch_acquisition_natural_key, and
        # get_or_create_acquisition_batch adopts the winner's row when the
        # insert collides. Nothing in this process can do that job - production
        # runs several uvicorn workers and each converted file is its own
        # load-balanced request, so the files of one watcher scan land on
        # different workers.
        batch_result = await get_or_create_acquisition_batch(
            sample_batch=SampleBatchCreate(
                dataset_id=dataset_id,
                sample_batch_name=batch_name,
                sample_batch_description=(
                    "Auto-generated daily acquisition batch "
                    f"for {sample_file.instrument}"
                ),
                sample_batch_type="ACQUISITION",
                polarity=ionization_mode.ionization_mode_polarity,
                target_collection_ids=target_collection_ids,
            ),
            # The version whose collections the batch is made with, so a
            # collection the mode gains later reaches it on its rematch.
            collections_mode_id=ionization_mode.ionization_mode_id,
        )
        acquisition_sample_batch = batch_result.get("data")

        if batch_result.get("created"):
            if not target_collection_ids:
                runtime.logger.info(
                    "No "
                    f"{', '.join(sample_batch_config.ACQUISITION_COLLECTION_TYPES)}"
                    " target collections found for ACQUISITION batch"
                )
            runtime.logger.debug(
                f"Created new ACQUISITION batch: {batch_name} ({ion_mode_name})"
            )
        else:
            runtime.logger.debug(
                f"Using existing ACQUISITION batch: {batch_name} ({ion_mode_name})"
            )
            # The batch was made with the collections of the version of the
            # mode it was made under, and an edit since may have replaced
            # them. Its other samples were matched against the old ones, so
            # the batch waits for a rematch; a pending recalibration stays.
            if await bring_batch_collections_current(
                acquisition_sample_batch["sample_batch_id"],
                [ionization_mode.ionization_mode_id],
            ):
                await update_sample_batch_status(
                    sample_batch_ids=[acquisition_sample_batch["sample_batch_id"]],
                    status="rematch",
                    independent_transaction=True,
                    never_lower=True,
                )

        acquisition_sample_batches.append(acquisition_sample_batch)

        # Prepare ACQUISITION sample item for this ionization mode
        held = provenance.get(ionization_mode.ionization_mode_id, ItemProvenance())
        sample_items_to_create.append(
            AcquisitionItemCreate(
                sample_batch_id=acquisition_sample_batch["sample_batch_id"],
                sample_file_id=sample_file.sample_file_id,
                sample_item_name=sample_file.datetime.strftime("%Y-%m-%d %H:%M:%S"),
                sample_item_type="ACQUISITION",
                sample_item_attributes={},
                polarity=ionization_mode.ionization_mode_polarity,
                ionization_mode_id=ionization_mode.ionization_mode_id,
                bound_by=held.bound_by,
                method_binding_id=held.method_binding_id,
                stream_id=rows.item_stream(ionization_mode.ionization_mode_polarity),
            )
        )
    # Step 3: Create ACQUISITION sample items
    acquisition_samples = (
        await create_sample_items(
            sample_items=sample_items_to_create, independent_transaction=True
        )
    ).get("data", [])

    return acquisition_samples, acquisition_sample_batches, rows, found


async def _record_calibration_failure(
    sample_file_id: str | None,
    error: Exception,
    attempts: int,
    mz_error_tolerance: float | None,
) -> None:
    """
    Persist a failed-calibration marker on the sample file.

    A given-up calibration otherwise leaves ``mz_calibration`` NULL, which is
    indistinguishable from "calibration not applicable" (blank files, modes
    without a calibration collection): the sample silently matches on the
    uncalibrated axis and nothing in the UI points at it. The marker record
    (``status: "failed"``, ``verified: False``) makes the outcome visible to
    the sample browser and trips the verified gate in the match computation.

    Never overwrites an applied fit or an earlier marker: an applied fit must
    survive a later failed re-attempt. The one record it does replace is a
    TOF file's converter record (``is_unfitted_record``), which every TOF
    file has from registration: skipping it left a failed TOF fit without a
    trace. The converter's coefficients are kept on the marker. Best-effort -
    a database error here is logged, not raised, so it cannot fail the
    surrounding pipeline.
    """
    if sample_file_id is None:
        return
    try:
        async with async_session() as session:
            sample_file = await session.get(SampleFile, sample_file_id)
            if sample_file is None:
                return
            existing = sample_file.mz_calibration
            if existing is not None and not is_unfitted_record(existing):
                return
            converter = (
                {key: existing[key] for key in ("mode", "par") if key in existing}
                if existing
                else {}
            )
            sample_file.mz_calibration = {
                **converter,
                "status": "failed",
                "verified": False,
                "error": str(error),
                "attempts": attempts,
                "mz_error_tolerance": mz_error_tolerance,
            }
            await session.commit()
    except SQLAlchemyError:
        runtime.logger.exception(
            f"Failed to record calibration failure for sample file {sample_file_id}"
        )


async def _report_calibration_given_up(
    sample: dict,
    error: ApiException,
    attempts: int,
    mz_error_tolerance: float | None,
    user_id: int | None,
    status: str,
) -> None:
    """
    Tell the user once, at the end, that the sample was not calibrated.

    The nested controllers no longer report each attempt (see
    :func:`api_controller_background_task`): they repeated the same sentence
    once per nesting level per attempt, and none of them said how many
    attempts had been spent or that matching and assignment would be skipped.
    This is the only notification that outlives the loop, so it carries both.

    Deliberately parent-less: the frontend displays only parent-less
    notifications, and this is the one report the user gets - the pipeline's
    own notification still reports plain success for a file whose samples all
    failed to calibrate.
    """
    if user_id is None:
        # Nobody to notify - a pipeline started without a user (tests,
        # background reprocessing). The failure is still logged and persisted.
        return
    reason = _calibration_error_reason(error)
    attempted = f" after {attempts} attempts" if attempts > 1 else ""
    tolerance = (
        f" (m/z error tolerance widened to {mz_error_tolerance:g} ppm)"
        if attempts > 1 and mz_error_tolerance is not None
        else ""
    )
    await emit_user_notification(
        UserNotification(
            process_id=gen_id(8),
            type="mz_calibration",
            status=status,
            message=(
                f"Could not m/z calibrate sample "
                f"'{sample['sample_item_name']}'{attempted}{tolerance}: "
                f"{reason}. Matching and peak assignment were skipped for it."
            ),
            data={
                "sample_item_id": sample["sample_item_id"],
                "filename": sample["filename"],
            },
        ),
        user_id=user_id,
    )


async def _report_calibration_below_bar(
    sample: dict, issues: list[dict], user_id: int | None
) -> None:
    """
    Tell the user that the sample was calibrated, but not well enough to use.

    The counterpart of :func:`_report_calibration_given_up` for a fit that
    was applied and stored unverified (see ``stamp_quality_verdict``).
    Parent-less for the same reason.
    """
    reasons = " ".join(issue["message"] for issue in issues)
    runtime.logger.info(
        f"m/z calibration of sample '{sample['sample_item_name']}' is below the "
        f"quality bar; skipping matching and peak assignment. {reasons}"
    )
    if user_id is None:
        return
    await emit_user_notification(
        UserNotification(
            process_id=gen_id(8),
            type="mz_calibration",
            status="warning",
            message=(
                f"m/z calibration of sample '{sample['sample_item_name']}' does "
                f"not meet the quality bar: {reasons} Matching and peak "
                "assignment were skipped for it. Recalibrate it, or accept the "
                "fit from the calibration dialog."
            ),
            data={
                "sample_item_id": sample["sample_item_id"],
                "filename": sample["filename"],
            },
        ),
        user_id=user_id,
    )


#: Why a sample is not calibrated when its calibration ended without saying
#: whether it applied a verified fit.
_CALIBRATION_GAVE_NO_VERDICT = "The m/z calibration ended without a verified fit."


def widen_mz_error_tolerance(params) -> None:
    """Widen a calibration's m/z error tolerance for its next attempt.

    The tolerance doubles, and the refine window, which has to stay wider
    than the tolerance, follows it once it reaches it. The attempts of
    :func:`calibrate_with_retry` on an Orbitrap file go 5, 10, 20, ... 320
    ppm this way. A TOF file has one attempt (:func:`calibration_attempts`),
    so its tolerance is never widened, in ingest or in the TOF
    re-calibration runner's dry run (``recalibrate_tof``).

    :param params: The attempt's parameters (``MzCalibrationParams`` or
        ``CalibrationFitParams``), changed in place.
    """
    params.mz_error_tolerance *= 2
    if params.refine_window <= params.mz_error_tolerance:
        params.refine_window = params.mz_error_tolerance + 1


def calibration_attempts(filename: str) -> int:
    """How many attempts the automatic calibration makes on a file.

    An Orbitrap file gets :data:`CALIBRATION_ITERATIONS`, its m/z error
    tolerance doubling from one to the next (:func:`widen_mz_error_tolerance`).
    A TOF file gets one, at its own tolerance. On a TOF the tolerance is
    also how closely the calibrants must agree on one axis: the calibrant
    search counts the ions within it of each axis, and the residual rule
    drops a line further off. Since node version 3 the search covers the
    drift of the file's own axis itself, within 250 and then 500 ppm
    whatever the tolerance (``tof_calibrant_search``). So a wider tolerance
    no longer reaches a drifted axis; it only lets calibrants count that
    agree less well. At 120 ppm, a peak 100 ppm from a labelled calibrant
    line the files did not carry passed as that line: the third ion of a fit
    that missed the quality bar on its residual. In an internal server's dry
    run, no TOF fit that needed a wider tolerance cleared the bar (MAS-1765).

    :func:`calibrate_with_retry` and the TOF re-calibration's dry run
    (``recalibrate_tof.dry_fit``) both read it, so the two cannot differ.

    :param filename: The sample file's name.
    :return: The number of attempts, at least one.
    """
    if m_name.get_instrument_type(filename) == "tof":
        return 1
    return CALIBRATION_ITERATIONS


async def calibrate_with_retry(
    sample: dict,
    sample_file_id: str | None = None,
    user_id: int | None = None,
    process_id: str | None = None,
    before_apply: BeforeApply | None = None,
) -> CalibrationOutcome:
    """Calibrate sample with retry logic

    On an Orbitrap file, if no matching calibration peaks are found, the m/z
    error tolerance is doubled and the calibration is retried, up to
    CALIBRATION_ITERATIONS times. Only the failures a wider tolerance can
    clear are retried (see RETRYABLE_CALIBRATION_STATUS); any other failure
    stops the loop at once. A TOF file is fitted at its own tolerance only
    (:func:`calibration_attempts`): one that finds too few calibrants gives
    up at once, and keeps the axis it has.

    When every attempt fails, the outcome is persisted on the sample file via
    :func:`_record_calibration_failure`, reported to the user once via
    :func:`_report_calibration_given_up`, and an unverified outcome is
    returned so the caller can skip steps that assume a calibrated m/z axis
    (matching, assignment). A fit that is applied but misses the quality bar
    returns an unverified outcome too, after its own report, without
    retrying. Either carries the reason, for the file's processing detail.

    :param sample: Sample dict to calibrate
    :type sample: dict
    :param sample_file_id: Sample file to mark when calibration fails
    :type sample_file_id: str | None, optional
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking
    :type process_id: str | None, optional
    :param before_apply: Asked about the fit of the attempt that made one,
        before it is applied (``calibration_mz_calibrate_sample``). A fit it
        turns down ends the loop with nothing applied and nothing recorded:
        a wider tolerance would only offer it worse calibrants. None, as the
        pipeline calls it, applies every fit.
    :type before_apply: BeforeApply | None, optional
    :return: Whether a verified fit was applied, and why not when it was not.
    :rtype: CalibrationOutcome
    """
    mz_calibration_params = calibration_params_factory(sample["filename"])
    attempts = calibration_attempts(sample["filename"])
    for i in range(1, attempts + 1):
        try:
            # No ``manual``: this is the automatic pipeline, which has no
            # opinion on whether the file's previous calibration was right, so
            # an acquisition-drift marker already on the record is carried
            # forward (see ``carry_acquisition_drift``).
            result = await calibration_mz_calibrate_sample(
                sample_item_id=sample["sample_item_id"],
                mz_calibration_params=mz_calibration_params,
                before_apply=before_apply,
                independent_transaction=False,
                user_id=user_id,
                process_id=gen_id(8),
                parent_id=process_id,
            )
            data = (result or {}).get("data") or {}
            if data.get("withheld"):
                return CalibrationOutcome(
                    verified=False, reason=_CALIBRATION_WITHHELD, withheld=True
                )
            if "verified" not in data:
                # No verdict: the fit's warning was reported and swallowed by
                # a step that had no parent to raise it to, or the result came
                # back empty. Nothing says a fit was applied, so the sample is
                # not matched on an axis nobody checked.
                runtime.logger.warning(
                    "m/z calibration of sample item "
                    f"{sample['sample_item_name']} returned no verdict"
                )
                return CalibrationOutcome(
                    verified=False,
                    reason=_CALIBRATION_GAVE_NO_VERDICT,
                )
            if data["verified"]:
                return CalibrationOutcome(verified=True)
            # Applied, but below the quality bar: the record says so and the
            # verified gate keeps the sample out of matching. A wider
            # tolerance only admits worse calibrants, so no retry.
            issues = data.get("quality_issues") or []
            await _report_calibration_below_bar(sample, issues, user_id=user_id)
            return CalibrationOutcome(
                verified=False,
                reason=_calibration_failure_detail(
                    {"status": "poor", "quality_issues": issues}
                ),
            )
        except ApiException as e:
            if e.status_code not in RETRYABLE_CALIBRATION_STATUS:
                # A fault rather than a data condition: a wider tolerance
                # cannot clear it, so stop here instead of burning the
                # remaining attempts on it.
                runtime.logger.exception(
                    "Failed to m/z calibrate sample item "
                    f"{sample['sample_item_name']}: {e}"
                )
                await _record_calibration_failure(
                    sample_file_id,
                    e,
                    attempts=i,
                    mz_error_tolerance=mz_calibration_params.mz_error_tolerance,
                )
                await _report_calibration_given_up(
                    sample,
                    e,
                    attempts=i,
                    mz_error_tolerance=mz_calibration_params.mz_error_tolerance,
                    user_id=user_id,
                    status="error",
                )
                return CalibrationOutcome(
                    verified=False,
                    reason=f"The m/z calibration failed: {_calibration_error_reason(e)}.",
                    fault=True,
                )
            if i == attempts:
                # INFO: an expected data condition (a spectrum too poor to
                # yield calibration peaks), and this fires per sample of every
                # upload. The nested attempts report nothing themselves, so the
                # summary below is the user's only notice that this sample was
                # left uncalibrated.
                runtime.logger.info(
                    "Gave up m/z calibration at m/z error tolerance "
                    f"{mz_calibration_params.mz_error_tolerance} "
                    f"for sample item {sample['sample_item_name']}: {e}"
                )
                await _record_calibration_failure(
                    sample_file_id,
                    e,
                    attempts=i,
                    mz_error_tolerance=mz_calibration_params.mz_error_tolerance,
                )
                await _report_calibration_given_up(
                    sample,
                    e,
                    attempts=i,
                    mz_error_tolerance=mz_calibration_params.mz_error_tolerance,
                    user_id=user_id,
                    status="warning",
                )
                return CalibrationOutcome(
                    verified=False,
                    reason=f"The m/z calibration failed: {_calibration_error_reason(e)}.",
                )
            else:
                old_tolerance = mz_calibration_params.mz_error_tolerance
                widen_mz_error_tolerance(mz_calibration_params)
                # INFO: a retry that usually succeeds; the give-up above is
                # INFO too - only a non-retryable status logs at ERROR
                runtime.logger.info(
                    "Not enough calibration peaks with m/z error tolerance "
                    f"{old_tolerance}, retrying m/z calibration for sample "
                    f"{sample['sample_item_name']} with "
                    f"mz_error_tolerance={mz_calibration_params.mz_error_tolerance}."
                )
    # Unreachable: the final iteration always returns above. Kept so the
    # signature honestly never yields None.
    return CalibrationOutcome(verified=False, reason="The m/z calibration failed.")
