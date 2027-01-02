import asyncio
import json
import math
import os
import shutil
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import BackgroundTasks, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import (
    Select,
    String,
    and_,
    any_,
    bindparam,
    exists,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import undefer

import mascope_signal.compute as m_compute
import mascope_signal.metadata as m_metadata
from mascope_backend.acquisition_record import record_ids
from mascope_backend.api.controllers.dataset.acquisition.service import (
    create_acquisition_datasets,
    delete_acquisition_datasets,
)
from mascope_backend.api.controllers.sample.files.process.status import (
    read_pooled_streams_note,
)
from mascope_backend.api.controllers.sample.lib.fetch_affected_sample_data import (
    fetch_affected_sample_data,
)
from mascope_backend.api.controllers.samples.lib.samples_peaks import (
    extract_file_peaks,
)
from mascope_backend.api.controllers.samples.samples_controller import get_samples
from mascope_backend.api.lib.api_features import (
    ClosingStreamingResponse,
    api_controller,
    api_controller_background_task,
)
from mascope_backend.api.lib.datetimes import as_utc
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
    raise_api_warning,
)
from mascope_backend.api.lib.sorting import count_rows, order_by_column
from mascope_backend.api.models.sample.files.config import ProcessingStatus
from mascope_backend.api.models.sample.files.sample_file_pydantic_model import (
    SampleFileCreate,
    SampleFileSortColumn,
    SampleFileUpdate,
)
from mascope_backend.api.new.instruments import get_instruments
from mascope_backend.api.new.instruments.registry import (
    instrument_id_for,
    record_instrument_seen,
    vendor_in_props,
)
from mascope_backend.api.new.ms2.inventory import write_ms2_inventory
from mascope_backend.api.new.notifications.service import (
    resolve_processing_notifications,
)
from mascope_backend.api.new.peak_assignments.member_removal import (
    read_members_going,
    settle_batch_peaks,
)
from mascope_backend.db import (
    AgentDevice,
    Dataset,
    SampleBatch,
    SampleFile,
    SampleItem,
    User,
    Workspace,
    WorkspaceMember,
    async_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.runtime import runtime
from mascope_backend.socket import event_emitter
from mascope_backend.socket.notifications import (
    UserNotification,
    emit_user_notification,
)
from mascope_backend.socket.records.service import (
    emit_record_created,
    emit_record_deleted,
    emit_record_updated,
)
from mascope_backend.socket.storage.services import is_service_connected
from mascope_file.io import load_peak_data, read_props
from mascope_file.name import (
    filename_to_datafile_path,
    forget_instrument_type,
    get_instrument_name,
    get_sample_file_type,
    parse_path_from_item_filename,
    validate_instrument_name,
)
from mascope_file.runtime import runtime as file_runtime
from mascope_signal.peak import get_peaks


async def ensure_converter_available() -> None:
    """Refuse work with 503 unless the file-converter service is connected.

    The converter learns of an upload or a peak-detection request only through
    the socket payload emitted when the work is accepted, so admitting it while
    no converter is connected would strand it (the watcher quarantines files it
    has no context for). Callers gate on this *before* accepting the work - and,
    for transfers, before the transfer starts: a refusal only after the bytes
    have moved cannot un-accept them.
    """
    if not await is_service_connected("file-converter"):
        raise HTTPException(
            status_code=503,
            detail="File converter service is not available or not running.",
        )


def file_upload_name(
    uploaded_name: str, reported_instrument: str | None
) -> tuple[str, str]:
    """The name an upload is stored under, and the instrument it is filed under.

    The instrument is the first underscore-separated segment of a stored
    name, and everything that files, reads or lists a sample relies on that.
    An agent that reports the instrument it watches therefore gets its
    uploads stored under ``<instrument>_<name>``, unless the name already
    starts with that instrument - the agent's own upload prefix, or an
    acquisition setup that names files that way - in which case nothing is
    added. Without a reported instrument the name is stored as it arrived,
    and its first segment is the instrument, as before.

    :param uploaded_name: The file's name as uploaded (base name only)
    :type uploaded_name: str
    :param reported_instrument: The instrument the uploader reported, cleaned,
        or None
    :type reported_instrument: str | None
    :return: The stored name and the instrument it is filed under
    :rtype: tuple[str, str]
    """
    if not reported_instrument:
        return uploaded_name, get_instrument_name(uploaded_name)
    if get_instrument_name(uploaded_name) == reported_instrument:
        return uploaded_name, reported_instrument
    return f"{reported_instrument}_{uploaded_name}", reported_instrument


def reported_instrument_or_none(value: str | None) -> str | None:
    """A reported instrument name the server can file under, or None.

    The agent validates the name before it starts, so a bad one here is a
    bug on the far side rather than a user error - and the upload has already
    been accepted, so it is filed by its name as before, with a warning, rather
    than dropped.

    :param value: The instrument named in the upload's metadata, if any
    :type value: str | None
    :return: The cleaned name, or None
    :rtype: str | None
    """
    instrument = (value or "").strip()
    if not instrument:
        return None
    try:
        validate_instrument_name(instrument)
    except ValueError as e:
        runtime.logger.warning(
            f"Ignoring the instrument reported with an upload and filing the "
            f"file by its name instead: {e}"
        )
        return None
    return instrument


async def _register_file_with_converter(
    filename: str,
    user: User,
    access_token: str,
    device_id: int | None,
    instrument_timezone: str | None,
    source_filename: str | None = None,
    acquisition: dict | None = None,
    sha256: str | None = None,
    browser_timezone: str | None = None,
) -> None:
    """Tell the converter who uploaded a file, before the file is stored.

    Both upload paths call this before they move any bytes, so the context is
    in place before the file can become visible to the converter's watcher.
    Emitting after publication races the watcher's poll and strands the file in
    ``failed_files``; emitting between staging and publication would put this
    call's await where a cancellation destroys the only copy of the file. See
    :func:`upload_sample_file` for both.

    Ordering is all this buys. It is not a delivery guarantee and must not be
    read as one: ``event_emitter.emit`` logs a handler's failure and returns,
    and the socket emit under it reaches nobody when no converter is connected.
    So this returning tells the caller only that the event was published, and
    an upload whose converter drops between the availability check and this
    call still lands with no context behind it.

    :param filename: The file's final name in the filestreams folder.
    :type filename: str
    :param user: The authenticated user performing the upload.
    :type user: User
    :param access_token: Pre-validated access token for the converter.
    :type access_token: str
    :param device_id: The paired device behind the upload, for attribution.
    :type device_id: int | None
    :param instrument_timezone: IANA timezone the uploading machine reported.
    :type instrument_timezone: str | None
    :param source_filename: The file's name on the uploading machine, when the
        server stores it under another.
    :type source_filename: str | None
    :param acquisition: The acquisition record sent with the upload.
    :type acquisition: dict | None
    :param sha256: The file's SHA-256, where its uploader reported one and
        the bytes received have it.
    :type sha256: str | None
    :param browser_timezone: IANA timezone of the browser a web upload came
        from, a weaker hint than the agent's zone.
    :type browser_timezone: str | None
    """
    await event_emitter.emit(
        "file-converter.auth",
        {
            "filename": filename,
            "user_id": user.id,
            "username": user.username,
            "role_id": user.role_id,
            "access_token": access_token,
            "device_id": device_id,
            "instrument_timezone": instrument_timezone,
            "browser_timezone": browser_timezone,
            "source_filename": source_filename,
            "acquisition": acquisition,
            "sha256": sha256,
        },
    )


async def request_peak_detection(
    sample_file_id: str,
    filename: str,
    user: User,
    access_token: str,
    process_id: str | None = None,
) -> None:
    """Ask the file converter to rebuild a sample file's peak data.

    The request is queued, not performed: the converter's socket handler
    enqueues it (rejecting a duplicate for a file already in flight), a pool of
    worker threads runs the detection, and on completion the worker rematches
    every sample item of the file. So a caller asks and must not wait - the
    samples repair themselves and come back matched on their own.

    Callers gate on :func:`ensure_converter_available` first; with no converter
    connected the request would be stranded.

    :param sample_file_id: The sample file whose peaks are to be rebuilt.
    :type sample_file_id: str
    :param filename: That file's filename, as the converter addresses it.
    :type filename: str
    :param user: The user the work is done on behalf of; the converter calls
        back into this API as them.
    :type user: User
    :param access_token: That user's file-converter access token.
    :type access_token: str
    :param process_id: Process identifier the progress is reported under.
    :type process_id: str | None
    :return: None
    """
    (
        affected_sample_item_ids,
        _,
        *_,
    ) = await fetch_affected_sample_data(sample_file_ids=[sample_file_id])

    # --- Emit peak detection request to file converter service via Socket.IO event ---
    await event_emitter.emit(
        "file-converter.peak_detection_request",
        {
            "filename": filename,
            "sample_file_id": sample_file_id,
            "affected_sample_item_ids": affected_sample_item_ids,
            "process_id": process_id,
            "user_id": user.id,
            "username": user.username,
            "role_id": user.role_id,
            "access_token": access_token,
        },
    )

    # Send an immediate "pending" notification so the UI shows a progress
    # bar as soon as the request is accepted.
    pending_notification = UserNotification(
        process_id=process_id,
        type="compute_sample_file_peaks",
        status="pending",
        message=f"Peak detection queued for '{filename}'...",
        data={
            "filename": filename,
            "sample_file_id": sample_file_id,
        },
        progress=5,  # Start with 5% to indicate it's in progress
    )
    await emit_user_notification(notification=pending_notification, user_id=user.id)


# TODO_configuration Default sample file upload params
FILE_UPLOAD_CHUNK_SIZE = 2 * 1024 * 1024  # 2 MB


def _items_the_caller_can_open(
    stmt: Select, caller_id: int, caller_is_superuser: bool
) -> Select:
    """Keep the sample items of ``stmt`` that sit in a workspace the caller
    can open.

    ``stmt`` selects from ``SampleItem``. It comes back joined to each item's
    batch and dataset, whose columns the caller may then read, and, unless the
    caller is a superuser, to the caller's membership of the dataset's
    workspace (one row at most: ``uq_workspace_member_pair``).

    That is the scope ``GET /api/workspaces`` lists and the workspace ACL
    (``_enforce``) admits: the workspaces the caller is a member of, every
    workspace for a superuser. It is narrower than who sees a file in Raw
    files. A global admin sees every file there
    (``accessible_acquisition_instruments``), but is refused in a workspace
    they are not a member of, so their items there are not counted, returned
    or named. The count on each Raw files row and the items it opens both go
    through here, so the two cannot disagree.

    :param stmt: A select from ``SampleItem``.
    :type stmt: Select
    :param caller_id: The caller's user id.
    :type caller_id: int
    :param caller_is_superuser: Whether the caller is a superuser.
    :type caller_is_superuser: bool
    :return: ``stmt``, joined and narrowed.
    :rtype: Select
    """
    stmt = stmt.join(
        SampleBatch, SampleBatch.sample_batch_id == SampleItem.sample_batch_id
    ).join(Dataset, Dataset.dataset_id == SampleBatch.dataset_id)
    if caller_is_superuser:
        return stmt
    return stmt.join(
        WorkspaceMember,
        and_(
            WorkspaceMember.workspace_id == Dataset.workspace_id,
            WorkspaceMember.user_id == caller_id,
        ),
    )


async def _count_items_by_file(
    session,
    sample_file_ids: list[str],
    caller_id: int,
    caller_is_superuser: bool,
) -> dict[str, int]:
    """How many of each file's sample items the caller can open.

    One grouped query over a page's files, sent after the page and apart from
    it, so the list's count, order and pagination statement, and the index
    plan ``tests/integration/api/sample/test_sample_file_list_plan.py`` pins,
    stay as they are. ``ix_sample_item_sample_file_id`` serves it. The ids are
    bound as one array rather than one parameter each: a list asked for with
    no page can hold more files than the driver takes parameters.

    :param session: The session the page was read in.
    :param sample_file_ids: The page's files.
    :type sample_file_ids: list[str]
    :param caller_id: The caller's user id.
    :type caller_id: int
    :param caller_is_superuser: Whether the caller is a superuser.
    :type caller_is_superuser: bool
    :return: The count of each file that has any; a file with none is absent.
    :rtype: dict[str, int]
    """
    if not sample_file_ids:
        return {}
    stmt = select(SampleItem.sample_file_id, func.count()).select_from(SampleItem)
    stmt = (
        _items_the_caller_can_open(stmt, caller_id, caller_is_superuser)
        .where(
            SampleItem.sample_file_id
            == any_(bindparam("sample_file_ids", sample_file_ids, type_=ARRAY(String)))
        )
        .group_by(SampleItem.sample_file_id)
    )
    result = await session.execute(stmt)
    return {sample_file_id: count for sample_file_id, count in result.all()}


@api_controller()
async def get_sample_files(
    datetime_min: datetime | None = None,
    datetime_max: datetime | None = None,
    instrument: str | None = None,
    filename: str | None = None,
    filename_contains: str | None = None,
    source_filename: str | None = None,
    registered_within: int | None = None,
    uploaded_by_device_id: int | None = None,
    uploaded_by_user_id: int | None = None,
    processing_status: list[str] | None = None,
    processing_updated_min: datetime | None = None,
    sort: str = "datetime_utc",
    order: str = "asc",
    page: int | None = None,
    limit: int | None = None,
    allowed_instruments: set[str] | None = None,
    user_id: int | None = None,
    caller_id: int | None = None,
    caller_is_superuser: bool = False,
) -> dict:
    """
    Retrieves a paginated list of sample files, optionally filtered by date range,
    instrument, filename or processing status, and sorted by a specified column.

    With ``caller_id``, each row also carries ``sample_item_count``: how many
    of the file's sample items the caller can open, 0 for none. That is a
    narrower scope than the list's own (``_items_the_caller_can_open``), so it
    is not derived from ``allowed_instruments`` or ``user_id``. Without it the
    rows are the files' records alone, as internal callers read them.

    :param datetime_min: Minimum date and time for filtering sample files, optional.
    :param datetime_max: Maximum date and time for filtering sample files, optional.
    :param instrument: Instrument name for filtering sample files, optional.
    :param filename: Filename for filtering sample files, optional: an exact
        match, as the duplicate check on create and the calibration route ask.
    :param filename_contains: Text the filename must contain, in any case,
        optional: the Raw files search. LIKE's wildcards in it, and the escape
        character, match themselves.
    :param source_filename: The name a file had on the machine that uploaded
        it, optional.
    :param registered_within: Only files registered in the last this many
        seconds, by the server's clock, optional.
    :param uploaded_by_device_id: Only files uploaded through this paired
        device, optional.
    :param uploaded_by_user_id: Only files uploaded by this account, optional.
    :param processing_status: Processing statuses to keep, optional; a file
        matches when its status is any of them.
    :param processing_updated_min: Earliest time a file's processing status
        was recorded, optional.
    :param sort: Column to sort by, defaults to "datetime_utc".
    :param order: Sorting order, "asc" for ascending or "desc" for descending.
    :param page: Page number for pagination, defaults to None (no pagination).
    :param limit: Number of items per page, defaults to None (no pagination).
    :param allowed_instruments: Set of instrument names the user may see via
        acquisition workspace membership.  ``None`` means no filtering (superuser).
    :param user_id: When set, also includes files linked to sample items in
        workspaces the user is a member of (item-based access).
    :param caller_id: The user the rows' ``sample_item_count`` is counted
        for, optional; given by both list routes, a privileged caller's too.
    :param caller_is_superuser: Whether that user is a superuser, who can open
        every workspace's items.
    :return: A dictionary containing the total count and list of sample files.
    """
    async with async_session() as session:
        # --- Construct query
        stmt = select(SampleFile)

        # --- Apply access filters
        if allowed_instruments is not None:
            # Build OR: instrument in allowed set, or file linked to user's workspaces.
            # Matched as the workspace is, on the trimmed lower case: a file
            # recorded as "orbihel" belongs to "Acquisitions OrbiHel" too.
            instrument_filter = (
                func.lower(func.trim(SampleFile.instrument)).in_(
                    {name.strip().lower() for name in allowed_instruments}
                )
                if allowed_instruments
                else None
            )
            item_filter = (
                exists(
                    select(SampleItem.sample_item_id)
                    .join(
                        SampleBatch,
                        SampleBatch.sample_batch_id == SampleItem.sample_batch_id,
                    )
                    .join(Dataset, Dataset.dataset_id == SampleBatch.dataset_id)
                    .join(
                        WorkspaceMember,
                        WorkspaceMember.workspace_id == Dataset.workspace_id,
                    )
                    .where(
                        SampleItem.sample_file_id == SampleFile.sample_file_id,
                        WorkspaceMember.user_id == user_id,
                    )
                )
                if user_id is not None
                else None
            )
            conditions = [c for c in (instrument_filter, item_filter) if c is not None]
            if not conditions:
                return {
                    "message": "Sample files retrieved successfully.",
                    "results": 0,
                    "data": [],
                }
            stmt = stmt.where(or_(*conditions))
        if datetime_min:
            stmt = stmt.where(SampleFile.datetime_utc >= as_utc(datetime_min))
        if datetime_max:
            stmt = stmt.where(SampleFile.datetime_utc <= as_utc(datetime_max))
        if instrument:
            stmt = stmt.where(SampleFile.instrument == instrument)
        if filename:
            stmt = stmt.where(SampleFile.filename == filename)
        if filename_contains:
            stmt = stmt.where(
                SampleFile.filename.icontains(filename_contains, autoescape=True)
            )
        if source_filename:
            stmt = stmt.where(SampleFile.source_filename == source_filename)
        if registered_within:
            stmt = stmt.where(
                SampleFile.sample_file_utc_created
                >= func.now() - timedelta(seconds=registered_within)
            )
        if uploaded_by_device_id is not None:
            stmt = stmt.where(SampleFile.uploaded_by_device_id == uploaded_by_device_id)
        if uploaded_by_user_id is not None:
            stmt = stmt.where(SampleFile.uploaded_by_user_id == uploaded_by_user_id)
        if processing_status:
            stmt = stmt.where(
                SampleFile.processing_status.in_(
                    [str(status) for status in processing_status]
                )
            )
        if processing_updated_min:
            stmt = stmt.where(
                SampleFile.processing_updated_utc >= processing_updated_min
            )

        # --- Count, before ordering: a count needs no order, and counting an
        # ordered statement sorts every row it keeps.
        total = await count_rows(session, stmt)

        # --- Apply sorting
        # The id breaks ties in the sort's own direction, so pages of rows
        # that share a value neither repeat nor skip any. A column older rows
        # leave NULL sorts them last in either direction, so the newest come
        # first on a descending sort; a NOT NULL column keeps Postgres' own
        # order. That is what `ix_sample_file_datetime_utc` and
        # `ix_sample_file_instrument_datetime_utc` (models.SampleFile) are
        # declared to serve, read forwards or backwards with no sort: change
        # this order and those indexes together, as
        # tests/integration/api/sample/test_sample_file_list_plan.py checks.
        sort_by = order_by_column(SampleFile, sort, order, SampleFileSortColumn)
        if SampleFile.__table__.c[sort].nullable:
            sort_by = sort_by.nulls_last()
        tiebreak = SampleFile.sample_file_id
        stmt = stmt.order_by(sort_by, tiebreak.desc() if order == "desc" else tiebreak)

        # --- Apply pagination
        if page is not None and limit is not None:
            stmt = stmt.offset(page * limit).limit(limit)

        # --- Execute query and fetch results
        result = await session.execute(stmt)
        sample_files = result.scalars().all()
        rows = [sample_file.to_dict() for sample_file in sample_files]

        # --- Count each file's samples the caller can open. Here, not in the
        # record: a socket event carries `to_dict()` to a whole instrument's
        # room, and this count is the caller's own.
        if caller_id is not None:
            counts = await _count_items_by_file(
                session,
                [sample_file.sample_file_id for sample_file in sample_files],
                caller_id,
                caller_is_superuser,
            )
            for sample_file, row in zip(sample_files, rows):
                row["sample_item_count"] = counts.get(sample_file.sample_file_id, 0)

        # --- Return results
        return {
            "message": "Sample files retrieved successfully.",
            "results": total,
            "data": rows,
        }


@api_controller()
async def get_sample_file(sample_file_id: str) -> dict:
    """
    Retrieves a single sample file by its unique ID.

    Steps:
    1. Execute a query to fetch the sample file with the specified ID.
    2. Check if the sample file exists. If not, raise a NotFoundException.
    3. Return the sample file's details as a dictionary.

    :param sample_file_id: Unique identifier of the sample file to retrieve.
    :type sample_file_id: str
    :raises NotFoundException: If the sample file with the given ID is not found.
    :return: The requested sample file's details.
    :rtype: dict
    """
    async with async_session() as session:
        # Step 1: Fetch sample file by ID, with its acquisition record: the
        # one place the whole record is read, since a listing leaves it out.
        sample_file = await session.get(
            SampleFile, sample_file_id, options=[undefer(SampleFile.acquisition)]
        )

        # Step 2: Check existence
        if not sample_file:
            raise NotFoundException(f"Sample file with ID '{sample_file_id}' not found")

        # Step 3: Return sample file details
        return {
            "message": f"Sample file '{sample_file.filename}' retrieved successfully.",
            "data": sample_file.to_dict(),
        }


@api_controller()
async def get_sample_file_items(sample_file_id: str, user: User) -> dict:
    """The sample items made from one file that ``user`` can open, each with
    its chain: batch, dataset and workspace.

    One flat row per item, so a client groups them as it needs. Scoped as the
    ``sample_item_count`` of the file's Raw files row is
    (``_items_the_caller_can_open``), so the list is as long as that count
    says. Workspaces are not filtered by status: the workspace list returns
    archived ones too, and ``workspace_status`` lets a client mark them.

    Ordered so the caller's own work comes first: items in non-system
    workspaces before those in system (acquisition) ones, then by workspace,
    dataset and batch name, then by ``t0``. Ties on a dataset or batch name
    break on its id, and the item's id comes last, so each batch's items stay
    together and the order is the same on every call.

    :param sample_file_id: The file whose items to list.
    :type sample_file_id: str
    :param user: The caller.
    :type user: User
    :raises NotFoundException: When no such file exists. Only a caller who
        passes the route's access check without a membership reaches this.
    :return: The items and their count.
    :rtype: dict
    """
    stmt = select(
        SampleItem.sample_file_id,
        SampleItem.sample_item_id,
        SampleItem.sample_item_name,
        SampleItem.sample_item_type,
        SampleItem.polarity,
        SampleItem.t0,
        SampleItem.t1,
        SampleBatch.sample_batch_id,
        SampleBatch.sample_batch_name,
        SampleBatch.sample_batch_type,
        Dataset.dataset_id,
        Dataset.dataset_name,
        Workspace.workspace_id,
        Workspace.workspace_name,
        Workspace.is_system.label("workspace_is_system"),
        Workspace.workspace_status,
    ).select_from(SampleItem)
    stmt = (
        _items_the_caller_can_open(stmt, user.id, user.is_superuser)
        .join(Workspace, Workspace.workspace_id == Dataset.workspace_id)
        .where(SampleItem.sample_file_id == sample_file_id)
        .order_by(
            Workspace.is_system,
            # Unique (ix_workspace_name_ci), so a workspace's items come
            # together without its id.
            Workspace.workspace_name,
            # Dataset and batch names are not: a user dataset can share the
            # name of an ACQUISITION one (uq_dataset_workspace_name_ci leaves
            # those out), and batches of one name can sit in one dataset. The
            # ids keep look-alikes apart, so each one's items come together.
            Dataset.dataset_name,
            Dataset.dataset_id,
            SampleBatch.sample_batch_name,
            SampleBatch.sample_batch_id,
            SampleItem.t0,
            # A total order, so the list reads the same on every open.
            SampleItem.sample_item_id,
        )
    )
    async with async_session() as session:
        rows = [dict(row) for row in (await session.execute(stmt)).mappings()]
        # A file nobody can open items of and a file that is not there read
        # the same above; only the second is a 404.
        if not rows and not await session.scalar(
            select(exists().where(SampleFile.sample_file_id == sample_file_id))
        ):
            raise NotFoundException(f"Sample file with ID '{sample_file_id}' not found")

    return {
        "message": "Sample items of the file retrieved successfully.",
        "results": len(rows),
        "data": rows,
    }


async def _record_to_keep(
    session, filename: str, document: dict | None, source_filename: str | None
) -> tuple[dict | None, dict[str, str]]:
    """The acquisition record to store with a file, and its identifier columns.

    Never raises, and never keeps a file from being registered: a record that
    cannot be kept is left out with a line in the log.

    **An acquisition is one file.** ``acquisition_id`` is unique, so a record
    naming an acquisition another file already is cannot be stored, and it is
    the newcomer's that is left out - the file itself is kept. That is a
    control program that gave one id to two files, or one file uploaded under
    two names, and either is worth a line somebody reads.

    :param session: The session the file is being registered in.
    :param filename: The file's stored name, for the log.
    :type filename: str
    :param document: The record the registration carries, if any.
    :type document: dict | None
    :param source_filename: The name the file had where it was written, when
        the registration says.
    :type source_filename: str | None
    :return: The record to store and the value of each identifier column;
        None and no columns when nothing is kept.
    :rtype: tuple[dict | None, dict[str, str]]
    """
    if document is None:
        return None, {}
    try:
        ids = record_ids(document, source_filename)
    except ValueError as unusable:
        runtime.logger.warning(
            f"The acquisition record of '{filename}' is not kept, as "
            f"{unusable}; storing the file without it"
        )
        return None, {}
    other = await session.scalar(
        select(SampleFile.filename).where(
            SampleFile.acquisition_id == ids["acquisition_id"]
        )
    )
    if other is not None:
        runtime.logger.warning(
            f"The acquisition record of '{filename}' names acquisition "
            f"{ids['acquisition_id']}, which '{other}' already is, and an "
            "acquisition is one file; storing the file without the record"
        )
        return None, {}
    return document, ids


def _vendor_of_stored_file(filename: str, instrument_type: str | None) -> str | None:
    """Who made the instrument of a file whose registration does not say.

    Blocking; run it in a thread.

    :param filename: The sample file's stored name.
    :param instrument_type: The class it is registered as.
    :return: :func:`vendor_in_props` of its props, or of a file without any.
    """
    try:
        props = read_props(filename)
    except (OSError, ValueError):
        props = None
    return vendor_in_props(props, instrument_type)


def _refuses_the_row(refused: DBAPIError) -> bool:
    """Whether the database refused a row for what the row holds.

    Read off the SQLSTATE, which the driver hands on from the database. Class
    23 is a constraint the row breaks, and class 22 a value the database
    cannot hold. Every other failure is the database's own, or the way to
    it: a connection lost at the commit has no SQLSTATE at all, says nothing
    of the row, and the same row is as good the next time it is sent.

    :param refused: What the driver raised.
    :type refused: DBAPIError
    :rtype: bool
    """
    sqlstate = getattr(refused.orig, "sqlstate", None)
    return isinstance(sqlstate, str) and sqlstate[:2] in ("22", "23")


async def _list_ms2_groups(sample_file_id: str, filename: str) -> None:
    """List a registered file's MS2 groups in the group inventory.

    Never fails the registration: a file whose groups could not be listed
    keeps its MS2 store, which its routes read, and the MS2 store backfill
    lists them.
    """
    try:
        await write_ms2_inventory(sample_file_id, filename)
    except Exception:  # noqa: BLE001 - one file's inventory, never its record
        runtime.logger.opt(exception=True).warning(
            f"Could not list the MS2 groups of {filename} in the group "
            "inventory; the MS2 store backfill lists them"
        )


@api_controller()
async def create_sample_file(
    sample_file_create: SampleFileCreate,
    background_tasks: BackgroundTasks,
    user_id: int | None = None,
    process_id: str | None = None,
) -> dict:
    """
    Creates a new sample file with the given data.

    Steps:
    1. Check if a sample file with the given filename already exists.
    2. Construct a new SampleFile object with provided data and add it to the session.
    3. Commit the transaction to persist the new sample file in the database.
    4. Refresh the instance to get the created data from the database.
    5. Reload instruments and create acquisition datasets if needed
    6. Trigger automatic processing of the sample file
    7. Return the created sample file data.

    :param sample_file_create: Data for creating the sample file.
    :type sample_file_create: SampleFileCreate
    :param background_tasks:  Background tasks for triggering an automatic processing for sample file after creation.
    :type background_tasks: BackgroundTasks
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking the background task.
    :type process_id: str | None
    :raises NotFoundException: If the new sample file is not found after creation.
    :return: The created sample file data.
    :rtype: dict
    """
    # Step 1: Check if a sample file with the given filename already exists
    existing_files = await get_sample_files(filename=sample_file_create.filename)

    if existing_files["results"] > 0:
        raise HTTPException(
            status_code=409,
            detail=f"Sample file with filename '{sample_file_create.filename}' already exists",
        )

    async with async_session() as session:
        # Step 1: Get instruments
        instruments_response = await get_instruments()
        instruments = instruments_response["data"]
        initial_instruments = [i["instrument"] for i in instruments]

        # The device travels in the body because the converter writes this
        # record back on its own (unbound) token, long after the agent's
        # request ended - so it cannot be derived from the caller's binding.
        # It is therefore only honoured when the caller IS the machine account
        # that device authenticates as; anything else would let any editor
        # stamp a file with another site's instrument. Attribution must never
        # fail an ingest, so a rejected or vanished id degrades to
        # unattributed rather than raising.
        device_id = sample_file_create.uploaded_by_device_id
        if device_id is not None:
            device = await session.get(AgentDevice, device_id)
            if device is None:
                runtime.logger.warning(
                    f"Upload of '{sample_file_create.filename}' referenced "
                    f"unknown device {device_id}; storing without device "
                    "attribution"
                )
                device_id = None
            elif device.machine_user_id != user_id:
                runtime.logger.warning(
                    f"Upload of '{sample_file_create.filename}' claimed device "
                    f"{device_id}, which user {user_id} does not authenticate "
                    "as; storing without device attribution"
                )
                device_id = None

        # A calibration record at registration is the converter's reading of
        # the acquisition's own m/z axis (TOF coefficients), never a fit. It
        # is stamped as such, and nothing else the body carries is kept, so a
        # registration cannot claim a verified axis. See
        # ``is_unfitted_record`` in the calibration controller.
        mz_calibration = sample_file_create.mz_calibration
        if mz_calibration is not None:
            mz_calibration = {
                **{k: v for k, v in mz_calibration.items() if k in ("mode", "par")},
                "status": "unfitted",
                "verified": False,
            }

        # Step 2: Construct new sample file. The uploading user comes from
        # the authenticated request (user_id), not from the request body.
        # Registered means converted: auto-processing takes it from here.
        acquisition, acquisition_ids = await _record_to_keep(
            session,
            sample_file_create.filename,
            sample_file_create.acquisition,
            sample_file_create.source_filename,
        )
        streams_note = await read_pooled_streams_note(sample_file_create.filename)
        vendor = sample_file_create.vendor or await asyncio.to_thread(
            _vendor_of_stored_file,
            sample_file_create.filename,
            sample_file_create.instrument_type,
        )

        async def seen() -> str | None:
            return await record_instrument_seen(
                session,
                sample_file_create.instrument,
                instrument_type=sample_file_create.instrument_type,
                vendor=vendor,
                model=sample_file_create.instrument_model,
            )

        def row(
            record: dict | None, record_ids: dict[str, str], instrument_id: str | None
        ) -> SampleFile:
            return SampleFile(
                sample_file_id=gen_id(16),
                **sample_file_create.model_dump(
                    exclude={
                        "uploaded_by_device_id",
                        "mz_calibration",
                        "acquisition",
                        "vendor",
                        "instrument_model",
                    }
                ),
                instrument_id=instrument_id,
                mz_calibration=mz_calibration,
                acquisition=record,
                **record_ids,
                uploaded_by_device_id=device_id,
                uploaded_by_user_id=user_id,
                processing_status=ProcessingStatus.CONVERTED.value,
                processing_detail=streams_note,
                processing_updated_utc=datetime.now(timezone.utc),
            )

        new_sample_file = row(acquisition, acquisition_ids, await seen())
        session.add(new_sample_file)

        # Step 3: Commit transaction
        try:
            await session.commit()
        except DBAPIError as refused:
            if acquisition is None or not _refuses_the_row(refused):
                # Not the record's doing, or not the row's at all. Raised as
                # it is: the converter sends the registration again, with
                # the record on it.
                raise
            # The database would not have the row with its record on it: two
            # registrations of one acquisition that both got past the check
            # above, or something about a record that only storing it finds.
            # The file is what must not be lost, so it is registered without
            # the record. Whatever else was wrong with the row is wrong again
            # and is raised then.
            await session.rollback()
            runtime.logger.warning(
                f"Registering '{sample_file_create.filename}' with its "
                f"acquisition record was refused by the database "
                f"({type(refused.orig).__name__}); storing the file without "
                "the record"
            )
            # The rollback took the instrument row's touch with it.
            new_sample_file = row(None, {}, await seen())
            session.add(new_sample_file)
            await session.commit()

        # Step 4: Refresh instance
        await session.refresh(new_sample_file)

        # The converter wrote the file's MS2 store before asking for the
        # record, which its groups need.
        await _list_ms2_groups(new_sample_file.sample_file_id, new_sample_file.filename)

        # Step 5. Emit creation event and handle instrument changes
        await emit_record_created(
            record_type="acquisition",
            record_id=new_sample_file.sample_file_id,
            record=new_sample_file.to_dict(),
            room=new_sample_file.instrument,
        )

        if new_sample_file.instrument not in initial_instruments:
            # New instrument detected - create datasets and emit instrument events
            await create_acquisition_datasets(
                user_id=user_id, instruments_expected=True
            )

        # Step 6: Trigger automatic processing of the sample file
        from mascope_backend.api.controllers.sample.files.process.service import (
            spawn_auto_process_sample_file,
        )

        #  TODO Most likely can be moved to module imports after removing circular import
        # with process_instrument_config https://github.com/ultra-trace-systems/mascope/issues/1248

        background_tasks.add_task(
            spawn_auto_process_sample_file,
            sample_file_id=new_sample_file.sample_file_id,
            independent_transaction=True,
            user_id=user_id,
            process_id=process_id,
            instrument=new_sample_file.instrument,
        )

        # Step 7: Return created sample file
        return {
            "message": f"Sample file '{new_sample_file.filename}' created successfully.",
            "data": new_sample_file.to_dict(),
        }


# ---------------------
# Sample file deletion
# ---------------------


@api_controller()
async def delete_sample_file_db_record(sample_file_id: str) -> dict[str, str]:
    """
    Deletes a sample file database record by its unique identifier.

    Steps:
    - Fetch the sample file by its ID from the database.
    - If the sample file is found, delete it from the session and commit the changes to the database.
    - Recompute the batch peaks its sample items, deleted with it, were members of.

    :param sample_file_id: The unique identifier of the sample file to delete.
    :type sample_file_id: str
    :raises NotFoundException: If no sample file is found with the provided ID.
    :return: Dictionary with status and success message.
    :rtype: dict[str, str]
    """
    # --- Fetch the sample file ---
    async with async_session() as session:
        sample_file = await session.get(SampleFile, sample_file_id)
        if not sample_file:
            raise NotFoundException(f"Sample file with ID '{sample_file_id}' not found")

        filename = sample_file.filename

        # --- Delete the sample file and commit changes ---
        # Its sample items go with it by cascade, and their members with them.
        batch_peaks = await read_members_going(
            session, SampleItem.sample_file_id == sample_file_id
        )
        await session.delete(sample_file)
        await session.commit()

    await settle_batch_peaks(batch_peaks)

    # --- Emit deletion event when db record was deleted ---
    await emit_record_deleted(
        record_type="acquisition",
        record_id=sample_file_id,
        room=sample_file.instrument,
    )
    # The file left its digests with it, and may have been the last one in
    # their state.
    await resolve_processing_notifications(sample_file.instrument)

    return {
        "status": "success",
        "message": f"Sample file '{filename}' deleted from database successfully.",
    }


async def delete_sample_file_from_filestore(filename: str) -> dict[str, str]:
    """
    Removes a sample file from the filestore directory.

    Steps:
    1. Parse the filestore path from the filename.
    2. Check if the filestore directory exists.
    3. Remove the directory if it exists.

    :param filename: The filename to construct the filestore path.
    :type filename: str
    :return: Dictionary with status and message.
    :rtype: dict[str, str]
    """
    # Step 1: Parse filestore path from filename
    try:
        filestore_path = parse_path_from_item_filename(filename)
    except Exception as e:
        runtime.logger.exception(f"Failed to parse filestore path for '{filename}'")
        return {
            "status": "error",
            "message": f"Failed to parse filestore path for '{filename}': {e}",
        }

    # Step 2: Check if filestore directory exists
    if not os.path.exists(filestore_path):
        runtime.logger.debug(f"Filestore directory {filestore_path} does not exist.")
        raise NotFoundException(f"{filename} does not exist in filestore.")

    # Step 3: Remove the directory
    try:
        # Deleting a sample directory means unlinking every zarr chunk in it,
        # which is thousands of syscalls for a large file.
        await asyncio.to_thread(shutil.rmtree, filestore_path)
        # The props went with the directory, and the name is free again.
        forget_instrument_type(filename)
        runtime.logger.info(f"Deleted filestore directory: {filestore_path}")
        return {
            "status": "success",
            "message": f"Filestore directory for '{filename}' deleted successfully.",
        }
    except Exception as e:
        runtime.logger.exception(
            f"Failed to delete filestore directory for '{filename}'"
        )
        return {
            "status": "error",
            "message": f"Failed to delete filestore directory for '{filename}': {e}",
        }


@api_controller()
async def delete_sample_file(
    sample_file_id: str | None = None, filename: str | None = None
) -> dict[str, str]:
    """
    Deletes a sample file by either ID or filename, removing both database record and filestore file.
    Performs sample item association check for safety.

    Steps:
    - Validate that exactly one parameter is provided.
    - If sample_file_id is provided, fetch sample file and get filename.
    - If filename is provided, try to find corresponding database record.
    - Check for associated sample items and block deletion if found.
    - Delete database record if exists.
    - Delete filestore file.

    :param sample_file_id: The ID of the sample file to delete (optional).
    :type sample_file_id: str | None
    :param filename: The filename of the sample file to delete (optional).
    :type filename: str | None
    :raises ValueError: If both or neither parameters are provided.
    :raises NotFoundException: If sample_file_id is provided but not found.
    :raises HTTPException: If sample items are associated with this file.
    :return: Dictionary with status and message.
    :rtype: dict[str, str]
    """
    # --- Validate parameters ---
    if not (sample_file_id or filename) or (sample_file_id and filename):
        raise ValueError(
            "Exactly one parameter must be provided: either sample_file_id or filename"
        )
    target_filename = filename

    # --- Handle sample_file_id case ---
    if sample_file_id:
        sample_file_data = (await get_sample_file(sample_file_id))["data"]
        target_filename = sample_file_data["filename"]

    # --- Handle filename case - try to find database record ---
    elif filename:
        async with async_session() as session:
            stmt = select(SampleFile).where(SampleFile.filename == filename)
            result = await session.execute(stmt)
            if sample_file := result.scalar_one_or_none():
                sample_file_id = sample_file.sample_file_id

    # --- Safety check - verify no associated sample items exist ---
    if associated_samples := (await get_samples(filename=target_filename))["data"]:
        sample_item_ids = [sample["sample_item_id"] for sample in associated_samples]
        message = (
            f"Cannot delete sample file '{target_filename}' because it is associated with "
            f"{len(sample_item_ids)} sample item(s). Delete the sample items first."
        )
        data = {"sample_item_ids": sample_item_ids}
        raise_api_warning(message, data, status_code=207)
        return {"status": "error", "message": message}

    # --- Delete database record if exists ---
    db_record_deleted = False
    if sample_file_id:
        try:
            db_record_deleted = (await delete_sample_file_db_record(sample_file_id))[
                "status"
            ] == "success"
        except NotFoundException:
            # Record doesn't exist, continue with filestore deletion
            pass

    # --- Delete filestore file ---
    filestore_deleted = False
    try:
        filestore_result = await delete_sample_file_from_filestore(target_filename)
        filestore_deleted = filestore_result["status"] == "success"
    except NotFoundException:
        pass

    # --- Determine overall status and message ---
    match (db_record_deleted, filestore_deleted):
        case (True, True):
            status = "success"
            message = f"Sample file '{target_filename}' deleted successfully from database and filestore."
        case (True, False):
            status = "partial"
            message = f"Sample file '{target_filename}' deleted from database but filestore deletion failed."
        case (False, True):
            status = "partial"
            message = f"Sample file '{target_filename}' deleted from filestore but no database record found."
        case (False, False):
            status = "error"
            message = (
                f"Sample file '{target_filename}' not found in database or filestore."
            )

    return {"status": status, "message": message}


@api_controller()
async def delete_sample_files(
    sample_file_ids: list[str] | None = None, filenames: list[str] | None = None
) -> dict[str, str | dict]:
    """
    Deletes multiple sample files by their unique IDs or filenames and removes the corresponding filestore directories.
    Only deletes files that don't have existing sample items associated with them.

    Steps:
    - Collect all sample file data and check associations upfront.
    - Delete files that have no associations.
    - Emit socket events for instruments and acquisitions.
    - Return results with information about deleted and skipped files.

    :param sample_file_ids: List of IDs of the sample files to delete (optional).
    :type sample_file_ids: list[str] | None
    :param filenames: List of filenames of the sample files to delete (optional).
    :type filenames: list[str] | None
    :raises ValueError: If both or neither parameters are provided.
    :raises NotFoundException: If any of the sample files with the given IDs are not found.
    :raises ApiException: If any files were skipped due to associated sample items.
    :return: Dictionary with information about deleted and skipped files.
    :rtype: dict[str, str | dict]
    """
    deleted_files = []
    skipped_files_associations = []  # Files skipped due to sample item associations
    skipped_files_not_found = []  # Files skipped because they don't exist
    all_sample_item_ids = []
    instruments_affected = set()
    files_to_delete = []

    # --- Process by sample_file_ids ---
    if sample_file_ids:
        for sample_file_id in sample_file_ids:
            try:
                # Get sample file data
                sample_file_data = (await get_sample_file(sample_file_id))["data"]
                filename, instrument = (
                    sample_file_data["filename"],
                    sample_file_data["instrument"],
                )

                # Check for associated sample items
                if associated_samples := (await get_samples(filename=filename))["data"]:
                    skipped_files_associations.append(sample_file_id)
                    all_sample_item_ids.extend(
                        [sample["sample_item_id"] for sample in associated_samples]
                    )
                else:
                    files_to_delete.append(
                        {
                            "sample_file_id": sample_file_id,
                            "filename": filename,
                            "instrument": instrument,
                        }
                    )

            except NotFoundException:
                skipped_files_not_found.append(sample_file_id)

    # --- Process by filenames ---
    elif filenames:
        for filename in filenames:
            # Check for associated sample items
            if associated_samples := (await get_samples(filename=filename))["data"]:
                skipped_files_associations.append(filename)
                all_sample_item_ids.extend(
                    [sample["sample_item_id"] for sample in associated_samples]
                )
            else:
                # Try to find database record for instrument info
                instrument = None
                async with async_session() as session:
                    stmt = select(SampleFile).where(SampleFile.filename == filename)
                    result = await session.execute(stmt)
                    if sample_file := result.scalar_one_or_none():
                        instrument = sample_file.instrument

                files_to_delete.append(
                    {
                        "sample_file_id": None,
                        "filename": filename,
                        "instrument": instrument,
                    }
                )

    # --- Delete files without sample_item associations ---
    for file_data in files_to_delete:
        try:
            # Call delete_sample_file with appropriate parameter
            if file_data["sample_file_id"]:
                result = await delete_sample_file(
                    sample_file_id=file_data["sample_file_id"]
                )
            else:
                result = await delete_sample_file(filename=file_data["filename"])

            if result["status"] in ["success", "partial"]:
                deleted_files.append(
                    {
                        "sample_file_id": file_data["sample_file_id"],
                        "filename": file_data["filename"],
                    }
                )
                if file_data["instrument"]:
                    instruments_affected.add(file_data["instrument"])
            if result["status"] == "error":
                identifier = file_data["sample_file_id"] or file_data["filename"]
                skipped_files_not_found.append(identifier)

        except Exception:
            identifier = file_data["sample_file_id"] or file_data["filename"]
            runtime.logger.exception(
                f"Unexpected error deleting sample file {identifier}"
            )
            skipped_files_not_found.append(identifier)

    # --- Emit reload events if instruments were affected ---
    if instruments_affected:
        # Get current instruments list after deletions
        final_instruments = [
            instrument["instrument"] for instrument in (await get_instruments())["data"]
        ]

        # Check if any affected instruments are now missing from the database
        # This happens when we deleted the last sample file for an instrument
        if any(
            instrument not in final_instruments for instrument in instruments_affected
        ):
            # Clean up orphaned datasets and emit instrument deletion events
            await delete_acquisition_datasets()

    # --- Prepare response data and message ---
    skipped_files = skipped_files_associations + skipped_files_not_found
    data = {
        "deleted": deleted_files,
        "skipped_files": skipped_files,
        "sample_item_ids": all_sample_item_ids,
    }

    message_parts = []
    if deleted_files:
        count = len(deleted_files)
        plural = "s" if count > 1 else ""
        message_parts.append(f"Deleted {count} sample file{plural}")

    if skipped_files_associations:
        count = len(skipped_files_associations)
        plural = "s" if count > 1 else ""
        item_count = len(all_sample_item_ids)
        item_text = f"{item_count} sample items" if item_count > 1 else "a sample item"
        message_parts.append(
            f"Skipped {count} sample file{plural} because {'they are' if count > 1 else 'it is'} associated with {item_text}"
        )

    if skipped_files_not_found:
        count = len(skipped_files_not_found)
        plural = "s" if count > 1 else ""
        message_parts.append(
            f"Skipped {count} sample file{plural} because {'they were' if count > 1 else 'it was'} not found"
        )

    message = ". ".join(message_parts) + "." if message_parts else "No files deleted."

    # Determine response based on results
    if skipped_files and deleted_files:
        # Partial success - some deleted, some skipped -> 207 Multi-Status
        raise_api_warning(message, data, status_code=207)
    elif skipped_files and not deleted_files:
        # Complete failure - nothing deleted, everything skipped -> 422 Error
        raise ApiException(user_message=message, tech_message=data, status_code=422)
    else:
        # Complete success - all files deleted, nothing skipped -> 200 OK
        return {"message": message, "data": data}


@api_controller()
async def update_sample_file(
    sample_file_id: str,
    sample_file_update_data: SampleFileUpdate,
    user_id: int | None = None,
) -> dict:
    """
    Updates an existing sample file with new data.

    :param sample_file_id: The ID of the sample file to update.
    :type sample_file_id: str
    :param sample_file_update_data: New data for updating the sample file.
    :type sample_file_update_data: SampleFileUpdate
    :raises NotFoundException: If the sample file with the given ID is not found.
    :return: The updated sample file data.
    :rtype: dict
    """
    async with async_session() as session:
        initial_instruments = set(
            [i["instrument"] for i in (await get_instruments())["data"]]
        )

        sample_file = await session.get(SampleFile, sample_file_id)
        if not sample_file:
            raise NotFoundException(f"Sample file with ID '{sample_file_id}' not found")

        # --- Update properties ---
        for key, value in sample_file_update_data.model_dump(
            exclude_unset=True
        ).items():
            setattr(sample_file, key, value)
        sample_file.instrument_id = await instrument_id_for(
            session, sample_file.instrument
        )

        await session.commit()
        await session.refresh(sample_file)

    # --- Emit acquisition updated event to instrument room ---
    await emit_record_updated(
        record_type="acquisition",
        record_id=sample_file.sample_file_id,
        record=sample_file.to_dict(),
        room=sample_file.instrument,
    )

    # --- Trigger instruments reload ---
    final_instruments = set(
        [i["instrument"] for i in (await get_instruments())["data"]]
    )
    # Handle instrument changes and handle acquisition datasets creation/deletion
    if final_instruments > initial_instruments:  # Check for added instruments
        await create_acquisition_datasets(user_id=user_id, instruments_expected=True)
    if initial_instruments > final_instruments:  # Check for removed instruments
        await delete_acquisition_datasets()

    return {
        "message": f"Sample file '{sample_file.filename}' updated successfully.",
        "data": sample_file.to_dict(),
    }


# ---------------------
# Sample file upload
# ---------------------


@api_controller()
async def upload_sample_files(
    files: list[UploadFile],
    user: User,
    access_token: str,
    device_id: int | None = None,
    instrument_timezone: str | None = None,
) -> dict:
    """
    Handles upload of multiple sample files to the `filestreams` directory.

    This controller is used by the file upload POST endpoint.

    :param files: List of uploaded files to process.
    :type files: list[UploadFile]
    :param user: The authenticated user performing the upload.
    :type user: User
    :param access_token: Pre-validated user's access token for file converter service.
    :type access_token: str
    :param device_id: The paired device behind the upload, for attribution.
    :type device_id: int | None, optional
    :param instrument_timezone: IANA timezone the uploading machine reported.
    :type instrument_timezone: str | None, optional
    :return: Dictionary with files upload results.
    :rtype: dict
    """
    # Fail before writing anything to the filestore. This endpoint receives the
    # whole request body up front, so this is the earliest point it can refuse.
    await ensure_converter_available()

    successful_uploads: list[dict] = []
    failed_uploads: list[dict] = []

    # Check if filestreams directory exists
    os.makedirs(runtime.config.filestreams, exist_ok=True)

    # Process files sequentially to avoid I/O bottlenecks
    for file in files:
        filename = file.filename

        try:
            file_path = os.path.join(runtime.config.filestreams, filename)

            # The filestreams folder is polled by the file converter's watcher,
            # which queues a file once its size is stable across two ~1s scans.
            # A write that stalls under I/O load therefore gets picked up (and
            # its remaining bytes lost) if it lands under its final name, so
            # write to a temp name the watcher patterns cannot match and
            # publish with an atomic rename.
            #
            # The staging name carries a unique suffix. It used to be a plain
            # "<final>.part", which two uploads of the same filename share - and
            # a client that restarts an interrupted transfer produces exactly
            # that. The second mover then overwrote the first's staged bytes,
            # the first's rename consumed them, and the second's rename failed
            # on a path that was no longer there.
            # Register the file with the converter before staging anything -
            # see upload_sample_file for why the context has to be in place
            # first, and why this belongs before the bytes move rather than
            # between staging and publication.
            await _register_file_with_converter(
                filename=filename,
                user=user,
                access_token=access_token,
                device_id=device_id,
                instrument_timezone=instrument_timezone,
                source_filename=filename,
            )

            tmp_path = f"{file_path}.{uuid4().hex}.part"
            try:
                # Write file in chunks to manage memory usage
                with open(tmp_path, "wb") as f:
                    while chunk := file.file.read(FILE_UPLOAD_CHUNK_SIZE):
                        f.write(chunk)

                os.replace(tmp_path, file_path)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

            successful_uploads.append(
                {
                    "filename": filename,
                    "message": f"Successfully uploaded {filename}",
                }
            )

            runtime.logger.debug(f"Successfully uploaded file: {filename}")

        except ApiException as e:
            failed_uploads.append(
                {
                    "filename": filename,
                    "error": e.user_message,
                    "message": f"Failed to upload {filename}: {e.user_message}",
                }
            )
            # INFO: the ApiException was already logged by the exception
            # pipeline when it was processed; this only adds per-file context
            runtime.logger.info(f"Failed to upload file {filename}: {e.user_message}")
        except Exception as e:
            error_msg = str(e)
            failed_uploads.append(
                {
                    "filename": filename,
                    "error": error_msg,
                    "message": f"Failed to upload {filename}: {error_msg}",
                }
            )
            runtime.logger.exception(f"Failed to upload file {filename}")

        finally:
            # Check if file handle is properly closed
            if hasattr(file, "file") and file.file:
                file.file.close()

    # Calculate results
    total_files = len(files)
    successful_count = len(successful_uploads)
    failed_count = len(failed_uploads)

    # Determine status and message
    if failed_count == 0:
        status = "success"
        message = f"Successfully uploaded all {successful_count} files"
    elif successful_count == 0:
        status = "error"
        message = f"Failed to upload all {failed_count} files"
    else:
        status = "partial"
        message = f"Uploaded {successful_count} of {total_files} files successfully"

    return {
        "message": message,
        "status": status,
        "results": successful_count,
        "data": {
            "total_files": total_files,
            "successful_uploads": successful_uploads,
            "failed_uploads": failed_uploads,
            "summary": {
                "successful": successful_count,
                "failed": failed_count,
                "total": total_files,
            },
        },
    }


@api_controller()
async def upload_sample_file(
    file_path: str,
    user: User,
    access_token: str,
    device_id: int | None = None,
    instrument_timezone: str | None = None,
    source_filename: str | None = None,
    acquisition: dict | None = None,
    sha256: str | None = None,
    browser_timezone: str | None = None,
) -> dict:
    """
    Handles upload of a single sample file from a given file path to the `filestreams` directory.

    This controller is used by the TUS file upload endpoint.
    The file is moved to the specified directory as defined in the runtime configuration.

    :param file_path: Path to the file to upload.
    :type file_path: str
    :param user: The authenticated user performing the upload.
    :type user: User
    :param access_token: Pre-validated user's access token for file converter service.
    :type access_token: str
    :param device_id: The paired device behind the upload, for attribution.
    :type device_id: int | None, optional
    :param instrument_timezone: IANA timezone the uploading machine reported.
    :type instrument_timezone: str | None, optional
    :param source_filename: The file's name on the uploading machine, when
        the server stores it under another (see :func:`file_upload_name`).
    :type source_filename: str | None, optional
    :param acquisition: The acquisition record sent with the upload.
    :type acquisition: dict | None, optional
    :param sha256: The file's SHA-256, where its uploader reported one and
        the bytes received have it.
    :type sha256: str | None, optional
    :param browser_timezone: IANA timezone of the browser a web upload came
        from, a weaker hint than the agent's zone.
    :type browser_timezone: str | None, optional
    :return: Dictionary with file upload result.
    :rtype: dict
    """
    # No converter-availability gate here. This is the tus completion handler,
    # run only after the whole file has transferred; tuspyserver has already
    # marked the upload complete, so raising now cannot un-accept it - the
    # client reads the upload as done and the staged bytes are orphaned. The
    # gate runs up front in the tus pre_create hook instead (see
    # sample_files_routes). If a converter that was present at creation dropped
    # mid-transfer, the file still lands in the filestore, where the converter's
    # watcher recovers it on reconnect, rather than being lost.

    # Check if filestreams directory exists
    os.makedirs(runtime.config.filestreams, exist_ok=True)

    filename = os.path.basename(file_path)
    dest_path = os.path.join(runtime.config.filestreams, filename)

    try:
        # Register the file with the converter BEFORE any of its bytes move.
        #
        # The converter learns who uploaded a file only from this event, and it
        # keeps the context in memory keyed by filename. Its watcher queues a
        # file once the size is stable across two ~1s polls, so an event
        # emitted after the rename is racing that pickup. The emit is not local
        # - it crosses Redis pub/sub to whichever worker holds the converter's
        # socket - so under load it can land after the converter has already
        # dequeued the file. _get_file_context then finds nothing, raises, and
        # the file is quarantined into failed_files, where nothing retries it:
        # the watcher globs filestreams/*.raw without recursing.
        #
        # It belongs here rather than between the staging move and the publish,
        # even though the staged name is already invisible to the watcher's
        # *.raw / *.h5 patterns. This is the only await on the path, and
        # awaiting between those two steps means awaiting while the staged file
        # is the only copy there is: the source has been moved away and nothing
        # is published yet, so a cancellation at that await - a client dropping
        # the connection, a worker shut down mid-request - runs the cleanup
        # below on it. The emit is the slowest step here, and slowest under
        # exactly the load this ordering exists for; tuspyserver has already
        # marked the upload complete by the time this handler runs, so the
        # client reads it as stored either way. Ahead of the move, staging and
        # publication have no await between them and cannot be interrupted
        # partway.
        #
        # The cost is that an upload which then fails to store leaves the
        # converter holding a context for a file that never appears. That is
        # harmless: the entry is overwritten by the next upload of that name,
        # and cleared after processing.
        await _register_file_with_converter(
            filename=filename,
            user=user,
            access_token=access_token,
            device_id=device_id,
            instrument_timezone=instrument_timezone,
            source_filename=source_filename,
            acquisition=acquisition,
            sha256=sha256,
            browser_timezone=browser_timezone,
        )

        # A cross-filesystem move degrades to a non-atomic copy, which the
        # converter's polling watcher can pick up half-written under its final
        # name. Stage under a temp name the watcher patterns cannot match, then
        # publish with an atomic rename.
        #
        # The staging name carries a unique suffix; see upload_sample_files for
        # the collision a shared "<final>.part" causes when a client restarts
        # an interrupted transfer.
        tmp_path = f"{dest_path}.{uuid4().hex}.part"
        try:
            shutil.move(file_path, tmp_path)
            os.replace(tmp_path, dest_path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        runtime.logger.debug(f"Successfully uploaded file: {filename}")

        return {
            "message": f"Successfully uploaded {filename}",
            "status": "success",
            "data": {
                "filename": filename,
                "file_path": dest_path,
            },
        }

    except ApiException as e:
        # INFO: already logged by the exception pipeline when processed
        runtime.logger.info(f"Failed to upload file {filename}: {e.user_message}")
        return {
            "message": f"Failed to upload {filename}: {e.user_message}",
            "status": "error",
            "error": e.user_message,
        }
    except Exception as e:
        error_msg = str(e)
        runtime.logger.exception(f"Failed to upload file {filename}")
        return {
            "message": f"Failed to upload {filename}: {error_msg}",
            "status": "error",
            "error": error_msg,
        }


# ---------------------
# Sample file peaks controllers
# ---------------------


def finite_or_none(values: list) -> list:
    """
    Replace non-finite floats (NaN, +/-inf) with ``None`` for JSON transport.

    Peak arrays can legitimately carry NaN (e.g. quantities a given instrument
    type does not produce), but strict JSON has no representation for them and
    ``json.dumps`` raises - the whole peaks response used to 400 on a single
    NaN. ``None`` serializes as ``null``, which chart consumers treat as a gap.

    :param values: Peak values as plain Python floats.
    :return: The same list with every non-finite entry replaced by ``None``.
    """
    return [v if v is None or math.isfinite(v) else None for v in values]


def _sync_load_sample_file_peaks(
    filename: str, areas: bool, heights: bool, average: bool
) -> dict:
    """Load a sample file's peaks and materialize them into plain lists.

    Every peak of the file, from its stored sums, as the sample's own peak
    listing reads them (:func:`extract_file_peaks`): a peak's per-scan
    timeseries is computed only once something asks for it, so a read of
    the timeseries gave no value for most peaks of a file.

    Kept as one synchronous unit so the caller can hand the whole thing to a
    worker thread: ``load_peak_data`` returns a dask-backed dataset, so the
    store reads happen at the ``.tolist()`` calls rather than at the load.

    :param filename: Sample file filename
    :param areas: Include peak areas
    :param heights: Include peak heights
    :param average: Average over time instead of summing
    :raises FileNotFoundError: No such sample file, or it is unprocessed
    :return: Response payload with mz, and area/height/sparsity as requested
    """
    peaks = extract_file_peaks(filename, areas=areas, heights=heights, average=average)
    response_data = {"mz": peaks.mz_values}
    if areas:
        response_data["area"] = peaks.areas
    if heights:
        response_data["height"] = peaks.heights
    response_data["sparsity"] = peaks.sparsity
    return response_data


def _sync_load_peak_timeseries(filename: str, peak_mz: float):
    """Load one peak's timeseries and materialize it.

    Same reasoning as :func:`_sync_load_sample_file_peaks`: the ``.compute()``
    has to sit inside the offloaded unit, not after it.

    :param filename: Sample file filename
    :param peak_mz: m/z of the peak to select, nearest match
    :raises FileNotFoundError: No such sample file, or it is unprocessed
    :return: Computed peak timeseries for the nearest m/z
    """
    sample_file = load_peak_data(filename)
    peaks = get_peaks(sample_file, "height")
    return peaks.sel(mz=peak_mz, method="nearest").compute()


def _sync_get_sum_spectrum(
    filename: str,
    t_min: float | None,
    t_max: float | None,
    mz_min: float | None,
    mz_max: float | None,
) -> tuple[list, list]:
    """Compute the summed spectrum and materialize it into plain lists.

    This is the path that takes the cross-process zarr write lock on a cache
    miss (``mascope_signal.compute._write_cached_sum_signal``), so it is the
    one that most needs to be off the event loop.

    :param filename: Sample file filename
    :param t_min: Start of the time window
    :param t_max: End of the time window
    :param mz_min: Start of the m/z window, or None for all
    :param mz_max: End of the m/z window, or None for all
    :return: (mz values, intensity values) as plain lists
    """
    spectrum = m_compute.get_sum_signal(filename, t_min, t_max, average=True)
    if mz_min is not None and mz_max is not None:
        spectrum = spectrum.sel(mz=slice(mz_min, mz_max)).compute()
    return spectrum.mz.values.tolist(), spectrum.values.tolist()


@api_controller()
async def get_sample_file_peaks(
    sample_file_id: str, areas: bool, heights: bool, average: bool = True
) -> dict:
    """
    Retrieves peaks from a specified sample file, with options to include areas and/or heights.
    The data is averaged across the time dimension by default.

    Steps:
    1. Fetch the sample file details using the provided ID.
    2. Validate whether peak areas and/or heights are requested.
    3. Load the sample file data based on the selected options (areas, heights).
    4. Extract and format the peak data for each requested type.
    5. Return the data in a columnar format with a message.

    :param sample_file_id: The ID of the sample file.
    :type sample_file_id: str
    :param areas: If True, include peak areas in the response.
    :type areas: bool
    :param heights: If True, include peak heights in the response.
    :type heights: bool
    :param average: If True, return averaged peak data, defaults to True.
    :type average: bool, optional
    :raises NotFoundException: If the sample file is not found or hasn't been processed (no peak data available).
    :return: A dictionary with the peak data dict in columnar format:
        - "mz": list of mass/charge (m/z) values for each peak.
        - "area": list of peak areas (if requested).
        - "height": list of peak heights (if requested).
    :rtype: dict
    """

    # Step 1: Fetch the sample file details
    sample_file_data = await get_sample_file(sample_file_id)
    filename = sample_file_data.get("data").get("filename")

    # Step 2-4: Load and format the peak data in one worker thread. The whole
    # block has to be offloaded together, not just load_peak_data: the dataset
    # is dask-backed, so the chunk reads happen at the .tolist() calls below.
    try:
        response_data = await asyncio.to_thread(
            _sync_load_sample_file_peaks, filename, areas, heights, average
        )
    except FileNotFoundError as e:
        raise NotFoundException(
            f"Sample file with name '{filename}' was not found or has not been processed"
        ) from e

    # Step 5: Format the response for the case where no peaks were detected
    if not response_data["mz"]:
        message = (
            f"No peaks found in sample file '{filename}'. "
            f"The file was processed, but no peaks were detected in the target m/z range. "
            f"Consider adjusting the targets or computing all peaks."
        )
        return {
            "message": message,
            "results": 0,
            "data": {
                "mz": [],
                "area": [] if areas else None,
                "height": [] if heights else None,
                "sparsity": [],
            },
        }

    # Step 6: Remove empty fields from the response (if only one type is requested)
    if not areas:
        response_data.pop("area", None)
    if not heights:
        response_data.pop("height", None)

    # Step 7: Make the payload JSON-safe: peak arrays can carry NaN (e.g.
    # quantities the instrument type does not produce) and strict JSON
    # serialization rejects non-finite floats.
    response_data = {
        key: finite_or_none(values) for key, values in response_data.items()
    }

    message = f"Successfully loaded {len(response_data['mz'])} peaks from sample file '{filename}'"
    return {
        "message": message,
        "results": len(response_data["mz"]),
        "data": response_data,
    }


# The success path is quiet on purpose: no success_notification_rooms. This
# task only hands the request to the file converter, and its process id is the
# one the converter reports progress and the outcome under. The frontend's
# notification store ends a process on its first packet that is not pending,
# so a success packet sent here, before any detection has run, closed the
# progress bar at once, logged a success for work not yet done, and left the
# converter's progress to open a second bar. The request's own pending packet
# (request_peak_detection) acknowledges it, and the converter's
# peak_detection_* handlers send the outcome to the same user. A request that
# fails before it reaches the converter still tells its user: the error rooms
# stay.
@api_controller_background_task(
    error_notification_rooms=["user_id"],
)
async def compute_sample_file_peaks(
    sample_file_id: str,
    user: User,
    user_id: int,
    access_token: str,
    independent_transaction: bool = False,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """
    Computes all peak data for a specific sample file, performing the operation as a background task.

    Steps:
    - Fetch the sample file details using the provided ID.
    - Check if File Converter service is connected and get access token for the user.
    - Emit a Socket.IO event to the File Converter service to start peak detection for the sample file.
    - Send an immediate "pending" notification to the user to indicate that peak detection has been queued.

    :param sample_file_id: ID of the sample file for which peaks are to be computed.
    :type sample_file_id: str
    :param user: The authenticated user performing the operation, used for notifications.
    :type user: User
    :param user_id: ID of that user. The decorator addresses the error
        notification to it: it reads ``user_id`` from the kwargs and never
        from ``user``, and an error has no result to carry one.
    :type user_id: int
    :param access_token: Pre-validated user's access token for file converter service.
    :type access_token: str
    :param independent_transaction: Flag to indicate if the operation should be treated as an independent transaction.
    :type independent_transaction: bool, optional
    :param process_id: Optional identifier for the processing task, used for tracking.
    :type process_id: Optional[str]
    :param parent_id: Optional identifier of the parent task, if this task is part of a larger workflow.
    :type parent_id: Optional[str]
    :return: A dictionary containing a message with the outcome and the data about the peaks detected.
    :rtype: dict
    """
    # --- Fetch the sample file details using the provided ID ---
    sample_file_data = await get_sample_file(sample_file_id)
    filename = sample_file_data.get("data").get("filename")

    # --- Check if File Converter service is connected ---
    await ensure_converter_available()

    await request_peak_detection(
        sample_file_id=sample_file_id,
        filename=filename,
        user=user,
        access_token=access_token,
        process_id=process_id,
    )

    return {
        "message": f"Peak detection requested for sample file '{filename}'",
        "_notification_data": {
            "sample_file_id": sample_file_id,
            "filename": filename,
        },
    }


@api_controller()
async def get_sample_file_peak_timeseries(
    sample_file_id: str, peak_mz: float, peak_mz_tolerance_ppm: float
) -> dict:
    """Get timeseries of a given peak in a given sample file.

    Returns the timeseries of a closest peak to a given m/z, if found
    within given m/z tolerance.

    Steps:
    1. Fetch the sample file details using the provided ID.
    2. Load the sample file data from its filename.
    3. Select the nearest peak to the requested m/z within the specified tolerance.
    4. Extract and return the timeseries data of the selected peak.

    :param sample_file_id: Sample file ID
    :type sample_file_id: str
    :param peak_mz: m/z of the peak to get timeseries for
    :type peak_mz: float
    :param peak_mz_tolerance_ppm: Tolerance for m/z difference
        for the requested peak and the nearest one found from data
    :type peak_mz_tolerance_ppm: float
    :raises HTTPException: Raised if sample file is not found
    :return: Dictionary with keys:
        "mz": m/z of the peak in sample file (None if no peak within tolerance)
        "height": peak height at time points (empty if no peak within tolerance)
        "time": time coordinates (empty if no peak within tolerance)
    :rtype: dict

    TODO: Remove this function after all notebooks are updated to use get_sample_peak_timeseries
    This is kept for backwards compatibility with existing notebooks
    The new sample-based `get_sample_peak_timeseries` endpoint provides filtering with sample polarity and time limits
    """
    # Step 1: Fetch the sample file details using the provided ID.
    sample_file_data = await get_sample_file(sample_file_id)
    filename = sample_file_data.get("data").get("filename")
    # Step 2-3: Load the sample file and select the nearest peak, in one
    # worker thread - the dataset is lazy, so the read lands on .compute().
    try:
        peak_timeseries = await asyncio.to_thread(
            _sync_load_peak_timeseries, filename, peak_mz
        )
    except FileNotFoundError:
        raise NotFoundException(f"Sample file with name '{filename}' not found")
    peak_mz_data = peak_timeseries.mz.item()
    # Calculate difference of the sample peak m/z to requested peak m/z
    mz_diff = peak_mz_data - peak_mz  # [Th]
    mz_diff_ppm = mz_diff / peak_mz * 1e6  # [ppm]

    # Step 4: Extract and return timeseries data
    if abs(mz_diff_ppm) > peak_mz_tolerance_ppm:
        # No peak found within given m/z tolerance
        return {
            "results": 0,
            "data": {
                "mz": None,
                "height": [],
                "time": [],
            },
        }

    # A peak's heights are NaN placeholders until its timeseries is computed,
    # which this route does not do. get_peaks drops such peaks only for files
    # without a source data file, so the nearest peak can be one of them.
    return {
        "message": f"Successfully retrieved timeseries for peak m/z {peak_mz} in '{filename}'.",
        "results": len(peak_timeseries.time.values),
        "data": {
            "mz": peak_mz_data,
            "height": finite_or_none(peak_timeseries.values.tolist()),
            "time": peak_timeseries.time.values.tolist(),
        },
    }


# ---------------------
# Sample file spectrum controllers
# ---------------------


@api_controller()
async def get_sample_file_spectrum(
    sample_file_id: str,
    t_min: float = None,
    t_max: float = None,
    mz_min: float = None,
    mz_max: float = None,
) -> dict:
    """
    Retrieves the averaged spectrum from a specified sample file within optional time and m/z ranges.

    Steps:
    1. Fetch the sample file details using the provided ID.
    2. Compute averaged spectrum in the time range.
    3. Filter by m/z range if provided.
    4. Extract m/z values and their corresponding intensities from the spectrum.
    5. Return the spectrum data, including the total number of m/z points and optional metadata.

    :param sample_file_id: Unique identifier for the sample file from which to retrieve the spectrum.
    :type sample_file_id: str
    :param t_min: Start of the optional time range, defaults to None.
    :type t_min: float, optional
    :param t_max: End of the optional time range, defaults to None.
    :type t_max: float, optional
    :param mz_min: Start of the optional m/z range, defaults to None.
    :type mz_min: float, optional
    :param mz_max: End of the optional m/z range, defaults to None.
    :type mz_max: float, optional
    :return: A dictionary containing the total number of m/z points, optional spectrum metadata,
    and arrays of m/z values and their corresponding intensities.
    :rtype: dict
    """
    # Step 1: Fetch sample file info from the database
    sample_file_data = await get_sample_file(sample_file_id)
    filename = sample_file_data.get("data").get("filename")
    intensity_unit = "counts/s"

    # Step 2-4: Compute the averaged spectrum, filter it and materialize it,
    # all in one worker thread. This is the path that takes the cross-process
    # zarr write lock on a cache miss.
    mz_values, intensity_values = await asyncio.to_thread(
        _sync_get_sum_spectrum, filename, t_min, t_max, mz_min, mz_max
    )

    # Step 5: Return the total count, optional spectrum count, and data
    message = f"Retrieved spectrum data with {len(mz_values)} m/z points from sample file '{filename}'."
    return {
        "message": message,
        "results": len(mz_values),
        "data": {
            "mz": mz_values,
            "intensity": intensity_values,
            "intensity_unit": intensity_unit,
        },
    }


# ---------------------
# Sample file metadata controller
# ---------------------


def _metadata_body(
    message: str, head: str, centroids: Iterator[str], filename: str
) -> Iterator[str]:
    """The metadata response with its centroids, as JSON text in pieces.

    The envelope every route answers in, around the document ``head`` opens
    and ``centroids`` completes one scan at a time. Starlette takes each piece
    in a worker thread and sends it before asking for the next, so no more
    than one scan's centroids is held, and none of it is read on the event
    loop.

    :param message: The response's message.
    :param head: The document's first piece: everything but the centroids.
    :param centroids: The rest of the document, a scan's centroids per piece.
    :param filename: The sample file's name, for the log.
    :return: The pieces of the response body.
    """
    yield '{"message":' + json.dumps(message, ensure_ascii=False) + ',"data":' + head
    try:
        yield from centroids
    except Exception:
        # The status line left with the first piece, so a 200 it stays. What
        # tells the client is the document: it stops inside centroids_meta,
        # unclosed, and no parser reads it as complete. The response itself
        # is finished properly all the same - the app's http middleware keeps
        # the error, ends the body with its final chunk and only then raises
        # it again - so a client that saves the body without parsing it, the
        # proxy and the access log all see a success. Logged here because
        # nothing else will: no handler is left to answer an error once the
        # response has started.
        runtime.logger.exception(
            f"Reading the centroids of sample file '{filename}' failed part "
            "way through its metadata response; the response went out as a "
            "200 whose JSON stops there"
        )
        raise
    yield "}"


@api_controller()
async def get_sample_file_metadata(
    sample_file_id: str,
    include_centroids: bool = True,
    exclude: tuple[str, ...] = (),
) -> dict | ClosingStreamingResponse:
    """
    Retrieves metadata for a specific sample file.

    Steps:
    1. Fetch the sample file details using the provided ID.
    2. Extract metadata from the file.
    3. Return the metadata: as a dictionary without the centroids, and with
       them as a response that is written one scan at a time.

    :param sample_file_id: Unique identifier for the sample file.
    :type sample_file_id: str
    :param include_centroids: Whether to include ``centroids_meta``, every
        centroid of every scan.
    :type include_centroids: bool, optional
    :param exclude: Names of the centroid flags whose centroids are left out
        of ``centroids_meta`` (``mascope_thermo.backend.CENTROID_FLAGS``).
    :type exclude: tuple[str, ...], optional
    :raises NotFoundException: If the sample file or its metadata is not found.
    :raises HTTPException: 422 when the sample file has no Orbitrap raw file
        to read the metadata from.
    :return: Dictionary containing the sample file metadata, or the streamed
        response that carries the same document with its centroids.
    :rtype: dict | ClosingStreamingResponse
    """
    # Step 1: Fetch sample file info from the database
    sample_file_data = await get_sample_file(sample_file_id)
    filename = sample_file_data.get("data").get("filename")

    # Step 2: Get metadata. It is read from an Orbitrap raw file, so asking it
    # of any other sample file - a TOF file, or one whose raw file is not
    # kept - is refused as the request it is, not reported as a fault here.
    if await asyncio.to_thread(get_sample_file_type, filename) != "orbi_raw":
        raise HTTPException(
            status_code=422,
            detail=(
                "Metadata is read from an Orbitrap raw file, and sample file "
                f"'{filename}' has none"
            ),
        )
    # With the centroids the document runs to hundreds of megabytes, so it is
    # never built whole: only its first piece is taken here. That piece is the
    # only one the scan table and the trailers are read for, so a file that
    # cannot be read is still answered with an error status rather than a
    # body cut short.
    try:
        metadata = m_compute.get_metadata(filename)
        if include_centroids:
            pieces = metadata.iter_json(exclude)
            head = await asyncio.to_thread(next, pieces)
        else:
            metadata_dict = await asyncio.to_thread(
                metadata.to_dict, include_centroids=False
            )
    except Exception as e:
        # str(e) can carry internal file paths; the cause is logged server-side
        # (with traceback) by the @api_controller error handling.
        raise HTTPException(
            status_code=500, detail="Could not read metadata from the sample file."
        ) from e

    # Step 3: Return the metadata
    message = f"Metadata for sample file '{filename}' retrieved successfully."
    if not include_centroids:
        return {"message": message, "data": metadata_dict}
    # Started here, so it has to be closed even when its response never
    # reads it to the end (ClosingStreamingResponse).
    return ClosingStreamingResponse(
        _metadata_body(message, head, pieces, filename),
        media_type="application/json",
    )


def stored_data_file(filename: str) -> str | None:
    """The path of the source data file a sample file keeps, if it keeps one.

    :param filename: Sample file name.
    :type filename: str
    :return: The path of ``data.raw`` or ``data.h5`` in the sample's
        directory, or None when it keeps neither (only its zarr is left), its
        kind cannot be told, the name is not one path segment, or the path it
        leads to is not inside the filestore.
    :rtype: str | None
    """
    # The name is the last segment of the sample's directory. Upload keeps
    # only a name's base, so a stored one never holds a separator; one that
    # did, such as "./<another sample's name>", would lead to another sample's
    # directory inside the filestore, which the check below cannot tell. A
    # name such as ".." has no timestamp, so the path below cannot be made.
    if os.path.basename(filename) != filename:
        return None
    try:
        path = filename_to_datafile_path(filename)
    except (OSError, ValueError):
        return None
    # The directory's other segments come from the name too: its instrument
    # part, before the first "_", is the first one, so a name such as
    # ".._<date>" would still lead out of the filestore through it.
    store = os.path.normpath(file_runtime.filestore())
    if os.path.commonpath([store, os.path.normpath(path)]) != store:
        return None
    return path if os.path.isfile(path) else None


@api_controller()
async def get_sample_file_raw(sample_file_id: str) -> FileResponse:
    """
    The source data file of a sample file as it was uploaded, streamed from
    the filestore.

    The file is sent from where it is stored, read a piece at a time: nothing
    is copied, and a file of hundreds of megabytes is never held in memory.

    :param sample_file_id: Unique identifier for the sample file.
    :type sample_file_id: str
    :raises NotFoundException: If the sample file is not found, or keeps no
        source data file.
    :return: The file, with its length and the name it was uploaded under.
    :rtype: FileResponse
    """
    sample_file_data = await get_sample_file(sample_file_id)
    filename = sample_file_data.get("data").get("filename")

    path = await asyncio.to_thread(stored_data_file, filename)
    if path is None:
        raise NotFoundException(
            f"Sample file '{filename}' keeps no source data file to download"
        )
    extension = os.path.splitext(path)[1]
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{filename}{extension}",
    )


@api_controller()
async def get_sample_file_scans(
    sample_file_id: str,
    fields: list[str] | None = None,
    first_scan: int | None = None,
    last_scan: int | None = None,
    t_min: float | None = None,
    t_max: float | None = None,
    polarity: str | None = None,
) -> dict:
    """
    Retrieves the scan table of a sample file: every scan's statistics and
    trailer, without its centroids.

    Steps:
    1. Fetch the sample file details using the provided ID.
    2. Read the scans asked for from the file's scan table. No peak is read.
    3. Return the scans with the file's statistics.

    :param sample_file_id: Unique identifier for the sample file.
    :type sample_file_id: str
    :param fields: The entries to keep of every scan, optional; every entry
        when None. ``ScanNumber`` is always kept.
    :type fields: list[str] | None, optional
    :param first_scan: Only the scans from this scan number on, optional.
    :type first_scan: int | None, optional
    :param last_scan: Only the scans up to this scan number, optional.
    :type last_scan: int | None, optional
    :param t_min: Only the scans starting at this time [s] or later, optional.
    :type t_min: float | None, optional
    :param t_max: Only the scans starting at this time [s] or earlier, optional.
    :type t_max: float | None, optional
    :param polarity: Only the scans of this polarity, optional.
    :type polarity: str | None, optional
    :raises NotFoundException: If the sample file is not found.
    :raises HTTPException: 422 when the sample file has no Orbitrap raw file
        to read the scans from.
    :return: A dictionary with the number of scans returned and the scan table.
    :rtype: dict
    """
    # Step 1: Fetch sample file info from the database
    sample_file_data = await get_sample_file(sample_file_id)
    filename = sample_file_data.get("data").get("filename")

    # Step 2: Read the scan table. It is read from an Orbitrap raw file, so
    # asking it of any other sample file is refused as the request it is,
    # before anything is read, as /metadata and the per-scan centroids are.
    if await asyncio.to_thread(get_sample_file_type, filename) != "orbi_raw":
        raise HTTPException(
            status_code=422,
            detail=(
                "Scans are read from an Orbitrap raw file, and sample file "
                f"'{filename}' has none"
            ),
        )
    try:
        table = await asyncio.to_thread(
            m_metadata.scan_table,
            filename,
            polarity=polarity,
            t_min=t_min,
            t_max=t_max,
            first_scan=first_scan,
            last_scan=last_scan,
            fields=fields,
        )
    except Exception as e:
        # str(e) can carry internal file paths; the cause is logged server-side
        # (with traceback) by the @api_controller error handling.
        raise HTTPException(
            status_code=500, detail="Could not read the scans of the sample file."
        ) from e

    # Step 3: Return the scans. The table is built whole and encoded on the
    # event loop, like any other route's body. With every entry of a row (92
    # on the largest measured) that costs about 1.2 s of jsonable_encoder per
    # 10,000 scans, and near 170,000 scans its json.dumps, one call that no
    # other thread of the worker runs beside, passes 5 s: the supervisor
    # kills a worker that misses its 5 s health check, as it killed the ones
    # rendering /metadata whole. The longest file measured has 1,486 scans,
    # and `fields` keeps a long one far below both.
    results = len(table["stats_per_scan"])
    return {
        "message": f"Retrieved {results} scans of sample file '{filename}'.",
        "results": results,
        "data": table,
    }
