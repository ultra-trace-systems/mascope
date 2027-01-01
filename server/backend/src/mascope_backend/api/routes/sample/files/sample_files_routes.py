import asyncio
import json
import os
import shutil
import time
from datetime import datetime, timedelta, timezone

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from tuspyserver import create_tus_router

from mascope_backend.acquisition_record import (
    file_sha256,
    record_from_upload,
    reported_sha256,
)
from mascope_backend.api.controllers.dataset.acquisition.service import (
    instrument_type_of,
    recorded_instrument_type,
)
from mascope_backend.api.controllers.sample.files.process.service import (
    bind_sample_files,
    modes_to_rebind,
    re_process_sample_files,
    spawn_auto_process_sample_file,
)
from mascope_backend.api.controllers.sample.files.process.status import (
    claim_for_processing,
)
from mascope_backend.api.controllers.sample.files.sample_files_controller import (
    compute_sample_file_peaks,
    create_sample_file,
    delete_sample_file,
    delete_sample_files,
    ensure_converter_available,
    file_upload_name,
    get_sample_file,
    get_sample_file_items,
    get_sample_file_metadata,
    get_sample_file_peak_timeseries,
    get_sample_file_peaks,
    get_sample_file_raw,
    get_sample_file_scans,
    get_sample_file_spectrum,
    get_sample_files,
    reported_instrument_or_none,
    update_sample_file,
    upload_sample_file,
    upload_sample_files,
)
from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.lib.centroid_flags import centroid_exclusion
from mascope_backend.api.lib.disk_floor import disk_shortfall
from mascope_backend.api.lib.rate_limit import enforce_user_rate_limit
from mascope_backend.api.models.sample.files.sample_file_pydantic_model import (
    BindSampleFilesBody,
    DeleteSampleFilesBody,
    GetRecentSampleFilesQueryParams,
    GetSampleFilePeaksQueryParams,
    GetSampleFilePeakTimeseriesBody,
    GetSampleFileScansQueryParams,
    GetSampleFilesQueryParams,
    GetSpectrumQueryParams,
    ReprocessSampleFilesBody,
    SampleFileCreate,
    SampleFilesUpload,
    SampleFileUpdate,
)
from mascope_backend.api.new.auth.access_token.service import get_access_token
from mascope_backend.api.new.auth.dependencies import current_active_user
from mascope_backend.api.new.auth.devices.service import record_reported_instrument
from mascope_backend.api.new.auth.exceptions import ForbiddenAccessException
from mascope_backend.api.new.axis_fingerprint.routes import (
    sample_file_axis_fingerprint_router,
)
from mascope_backend.api.new.workspaces.dependencies import (
    accessible_acquisition_instruments,
    check_instrument_workspace_access,
    check_sample_file_instrument_access,
    check_sample_file_instrument_access_bulk,
)
from mascope_backend.db.id import gen_id
from mascope_backend.runtime import runtime
from mascope_file.name import (
    INSTRUMENT_TYPE_BY_EXTENSION,
    FilestorePathError,
    get_instrument_name,
    resolve_instrument_type,
    validate_instrument_name,
    validate_item_filename,
)


sample_files_router = APIRouter(prefix="/api/sample/files", tags=["Sample Files"])
sample_files_router.include_router(sample_file_axis_fingerprint_router)


@sample_files_router.get("")
@api_route(token_access=True)
async def get_sample_files_route(
    request: Request,
    query_params: GetSampleFilesQueryParams = Query(),
    user=Depends(current_active_user),
):
    """Retrieve a list of sample files with optional filtering and pagination.

    Results include files whose instrument belongs to an acquisition workspace
    the user is a member of, plus files linked to sample items in any workspace
    the user has access to.  Superusers and global admins see all files.

    Each file carries `sample_item_count`: how many of its sample items are in
    workspaces the user is a member of (every workspace, for a superuser), so
    `GET /api/sample/files/{sample_file_id}/items` returns that many. A global
    admin sees every file but is counted only their own workspaces' items.

    :param request: The request, for the device behind its token.
    :param query_params: Query parameters for filtering, sorting, and pagination.
    :param user: Authenticated user.
    :return: A dictionary with total count and list of sample files.
    """
    allowed = await accessible_acquisition_instruments(user)
    return await get_sample_files(
        **query_params.model_dump(exclude={"uploaded_by_me"}),
        **_uploaded_by(request, user, query_params.uploaded_by_me),
        allowed_instruments=allowed,
        user_id=None if allowed is None else user.id,
        caller_id=user.id,
        caller_is_superuser=user.is_superuser,
    )


@sample_files_router.get("/recent")
@api_route()
async def get_recent_sample_files_route(
    request: Request,
    query_params: GetRecentSampleFilesQueryParams = Query(),
    user=Depends(current_active_user),
):
    """Retrieve recent sample files within a specified date range.

    Recent by acquisition time, or by when each file's processing status was
    last recorded (``recent_by``): a file uploaded or re-processed long after
    it was acquired is recent by the second. Each file carries
    `sample_item_count`, as in `GET /api/sample/files`.

    :param request: The request, for the device behind its token.
    :param query_params: Query parameters including date range in days.
    :param user: Authenticated user.
    :return: A dictionary with recent sample files matching criteria.
    """
    since = datetime.now(timezone.utc) - timedelta(days=query_params.days)
    query_params_dict = query_params.model_dump(
        exclude={"days", "recent_by", "uploaded_by_me"}
    )
    allowed = await accessible_acquisition_instruments(user)
    query_params_dict.update(
        {
            **_uploaded_by(request, user, query_params.uploaded_by_me),
            (
                "processing_updated_min"
                if query_params.recent_by == "processing"
                else "datetime_min"
            ): since,
            "allowed_instruments": allowed,
            "user_id": None if allowed is None else user.id,
            "caller_id": user.id,
            "caller_is_superuser": user.is_superuser,
        }
    )

    return await get_sample_files(**query_params_dict)


@sample_files_router.get("/{sample_file_id}")
@api_route()
async def get_sample_file_route(
    sample_file_id: str,
    user=Depends(current_active_user),
):
    """Retrieve details of a specific sample file by ID.

    :param sample_file_id: ID of the sample file to retrieve.
    :param user: Authenticated user.
    :return: Details of the specified sample file.
    """
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file(sample_file_id)


@sample_files_router.post("")
@api_route(status_code=201, token_access=True)
async def create_sample_file_route(
    sample_file_create: SampleFileCreate,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
):
    """Create a new sample file record.

    Checks that the user has editor access to the instrument's acquisition
    workspace before creating the record and triggering auto-processing.

    :param sample_file_create: Data required for creating a sample file.
    :param background_tasks: Background tasks for triggering an automatic processing for
                             sample file after creation.
    :param user: Authenticated user with editor access to the instrument workspace.
    :return: The created sample file's details.
    """
    await check_instrument_workspace_access(
        sample_file_create.instrument, user, "editor", allow_new=True
    )
    validate_instrument_name(sample_file_create.instrument)
    return await create_sample_file(
        sample_file_create=sample_file_create,
        background_tasks=background_tasks,
        user_id=user.id,
        process_id=gen_id(8),
    )


async def _check_stored_pair(sample_file_id: str, update: SampleFileUpdate) -> None:
    """Refuse an update that would store a name of another instrument.

    Access checks read a row's ``instrument`` and data paths its ``filename``,
    so the row as it will be stored must have a name that is one segment
    starting with ``<instrument>_``. Both fields are required on the body, so
    the pair sent is the pair stored. A row that already breaks the rule can
    still have its other fields patched: the rule applies once either of the
    two changes.

    :param sample_file_id: The row being updated
    :param update: The update body
    :raises HTTPException: 422 when the stored pair would break the rule
    """
    stored = (await get_sample_file(sample_file_id))["data"]
    if (update.filename, update.instrument) == (
        stored["filename"],
        stored["instrument"],
    ):
        return
    try:
        validate_item_filename(update.filename, update.instrument)
    except FilestorePathError as refused:
        raise HTTPException(status_code=422, detail=str(refused)) from refused


@sample_files_router.patch("/{sample_file_id}")
@api_route()
async def update_sample_file_route(
    sample_file_id: str,
    sample_file: SampleFileUpdate,
    user=Depends(current_active_user),
):
    """Update details of an existing sample file.

    :param sample_file_id: ID of the sample file to update.
    :param sample_file: Data for updating the sample file.
    :param user: Authenticated user with admin access to the file's instrument.
    :return: Updated details of the sample file.
    """
    await check_sample_file_instrument_access_bulk([sample_file_id], user, "admin")

    # Before the workspace check, so a malformed name is answered as the client
    # error it is rather than as "no permission on that workspace". Unconditional
    # because the field is required: the guard below only skips an empty string,
    # which is exactly a name that must not reach the column. A row whose
    # instrument the name rules reject is not merely untidy - every later
    # instrument sweep validates each stored name, so one such row makes
    # acquisition-dataset creation fail for the whole deployment.
    validate_instrument_name(sample_file.instrument)
    await _check_stored_pair(sample_file_id, sample_file)

    # If the instrument is being changed, also require admin on the target
    if sample_file.instrument:
        await check_instrument_workspace_access(sample_file.instrument, user, "admin")

    return await update_sample_file(sample_file_id, sample_file, user_id=user.id)


@sample_files_router.delete("/{sample_file_id}")
@api_route()
async def delete_sample_file_route(
    sample_file_id: str,
    user=Depends(current_active_user),
):
    """Delete a specific sample file by ID.

    :param sample_file_id: ID of the sample file to delete.
    :param user: Authenticated user with admin access to the file's instrument.
    :return: Confirmation message on deletion.
    """
    await check_sample_file_instrument_access_bulk([sample_file_id], user, "admin")
    await delete_sample_file(sample_file_id)


@sample_files_router.post("/delete")
@api_route(token_access=True)
async def delete_sample_files_route(
    body: DeleteSampleFilesBody,
    user=Depends(current_active_user),
):
    """Delete multiple sample files by their IDs or filenames.

    Only deletes files that don't have existing sample items associated with them.
    Returns information about which files were deleted and which were skipped.

    :param body: Request body containing either list of IDs or filenames to delete.
    :param user: Authenticated user with admin access to each file's instrument.
    :return: Information about deleted and skipped files.
    """
    if body.sample_file_ids:
        await check_sample_file_instrument_access_bulk(
            body.sample_file_ids, user, "admin"
        )
    elif body.filenames:
        # The body refuses a name that is not a bare stored name, so the name
        # authorised here is the name deleted below.
        instruments = {get_instrument_name(f) for f in body.filenames}
        for instrument in instruments:
            validate_instrument_name(instrument)
            await check_instrument_workspace_access(instrument, user, "admin")
    return await delete_sample_files(**body.model_dump())


@sample_files_router.get("/{sample_file_id}/peaks")
@api_route(token_access=True)
async def get_sample_file_peaks_route(
    sample_file_id: str,
    query_params: GetSampleFilePeaksQueryParams = Depends(),
    user=Depends(current_active_user),
):
    """Retrieve peaks for a specific sample file.

    :param sample_file_id: ID of the sample file.
    :param query_params: Parameters for retrieving peaks.
    :param user: Authenticated user.
    :return: Peak data for the sample file.
    """
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file_peaks(sample_file_id, **query_params.model_dump())


@sample_files_router.get("/{sample_file_id}/items")
@api_route()
async def get_sample_file_items_route(
    sample_file_id: str,
    user=Depends(current_active_user),
):
    """Retrieve the sample items made from a sample file, each with its batch,
    dataset and workspace.

    Only items in workspaces the user is a member of (every workspace, for a
    superuser) are returned: as many as the file's `sample_item_count` in
    `GET /api/sample/files`. One flat row per item: `sample_file_id`,
    `sample_item_id`, `sample_item_name`, `sample_item_type`, `polarity`,
    `t0`, `t1`, `sample_batch_id`, `sample_batch_name`, `sample_batch_type`,
    `dataset_id`, `dataset_name`, `workspace_id`, `workspace_name`,
    `workspace_is_system` and `workspace_status` (archived workspaces are
    included). Items in non-system workspaces come first, then by workspace,
    dataset and batch name, then by `t0`.

    :param sample_file_id: ID of the sample file.
    :param user: Authenticated user.
    :return: The file's items the user can open.
    """
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file_items(sample_file_id, user)


@sample_files_router.post("/{sample_file_id}/peaks/compute")
@api_route(status_code=202)
async def compute_sample_file_peaks_route(
    sample_file_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
):
    """Delegate peak computation for a sample file to the File Converter service.

    :param sample_file_id: ID of the sample file to compute peaks for.
    :param background_tasks: FastAPI background task manager
    :param user: Authenticated user with admin access to the file's instrument.
    :return: Process initiation message.
    """
    await check_sample_file_instrument_access_bulk([sample_file_id], user, "admin")
    process_id = gen_id(8)
    access_token = await get_access_token(user=user, service_name="file-converter")

    background_tasks.add_task(
        compute_sample_file_peaks,
        sample_file_id=sample_file_id,
        user=user,
        user_id=user.id,
        access_token=access_token,
        process_id=process_id,
        independent_transaction=True,
    )

    return {
        "message": (
            f"Peak detection requested for sample file with ID '{sample_file_id}'. "
            "The file converter service will process it."
        ),
        "process_id": process_id,
    }


@sample_files_router.post("/{sample_file_id}/peaks/timeseries")
@api_route(token_access=True)
async def get_sample_file_peak_timeseries_route(
    sample_file_id: str,
    body: GetSampleFilePeakTimeseriesBody,
    user=Depends(current_active_user),
):
    """Retrieve timeseries for a specific peak in a sample file.

    :param sample_file_id: ID of the sample file.
    :param body: Data including peak m/z and tolerance.
    :param user: Authenticated user.
    :return: Timeseries data for the specified peak.
    """
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file_peak_timeseries(
        sample_file_id=sample_file_id,
        peak_mz=body.peak_mz,
        peak_mz_tolerance_ppm=body.peak_mz_tolerance_ppm,
    )


@sample_files_router.get("/{sample_file_id}/spectrum")
@api_route(token_access=True)
async def get_sample_file_spectrum_route(
    sample_file_id: str,
    query_params: GetSpectrumQueryParams = Depends(),
    user=Depends(current_active_user),
):
    """Retrieve spectrum data for a sample file within a specific range.

    :param sample_file_id: ID of the sample file.
    :param query_params: Parameters for spectrum range.
    :param user: Authenticated user.
    :return: Spectrum data for the sample file.
    """
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file_spectrum(sample_file_id, **query_params.model_dump())


@sample_files_router.get("/{sample_file_id}/metadata")
@api_route(token_access=True)
async def get_sample_file_metadata_route(
    sample_file_id: str,
    include_centroids: bool = Query(
        True,
        description=(
            "Include `centroids_meta`, every centroid of every scan. It is "
            "nearly all of the response - hundreds of megabytes for a long "
            "acquisition - and is written one scan at a time. Without it the "
            "response is the scans' statistics and trailers alone."
        ),
    ),
    exclude: tuple[str, ...] = Depends(centroid_exclusion),
    user=Depends(current_active_user),
):
    """
    Retrieve metadata for a specific sample file.

    The statistics and trailer of each MS1 scan a selection would take, the
    file's own statistics and, unless `include_centroids` is false, every
    centroid of every scan. `GET /api/sample/files/{sample_file_id}/scans`
    serves the scans alone, of every MS order, and can narrow them.

    Each scan's entry in `centroids_meta.data` holds `scan` (the scan
    number) and, per centroid, `mzs`, `intensities`, `resolutions`, `noises`
    and `flags`: the sum of the instrument's marks on the centroid, 2
    fragmented (a lobe of a split weak peak), 4 merged, 8 exception (a weak
    side-lobe peak), 16 reference (the lock-mass peak the scan was corrected
    with), 0 for an unflagged one. Every stored centroid is served unless
    `exclude` names its flag.

    :param sample_file_id: ID of the sample file.
    :param include_centroids: Whether to include every scan's centroids.
    :param exclude: The flags whose centroids are left out.
    :param user: Authenticated user.
    :return: Metadata for the sample file.
    """
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file_metadata(sample_file_id, include_centroids, exclude)


@sample_files_router.get("/{sample_file_id}/scans")
@api_route(token_access=True)
async def get_sample_file_scans_route(
    sample_file_id: str,
    query_params: GetSampleFileScansQueryParams = Query(),
    user=Depends(current_active_user),
):
    """
    Retrieve the scan table of a sample file: every scan's statistics and
    trailer, without its centroids.

    `stats_per_scan` holds one row per scan under its scan number, with the
    scan's statistics and its trailer under the instrument's own labels
    (`FT Resolution:`, `Conversion Parameter B:`), and `stats_per_file` the
    file's statistics, both as `/metadata` gives them. The rows describe the
    file: scans of every MS order are included (`MsType` says which), and
    none is left out. No peak is read, so the response stays small and quick
    for a file whose centroids run to hundreds of megabytes.

    `stats_per_file` also says which mass calibration the file was acquired
    on, for every scan of the file whatever the filters keep:

    - `calibrations`, per stream key: the median `b` and `c` of the trailer's
      Conversion Parameters B and C, `c_over_b2` (C/B², the median, with
      `c_over_b2_min` and `c_over_b2_max`) and `scans`, the scans counted.
      C/B² is fixed by the calibration: within one it spreads by about
      2e-13, and two differ by 1.3e-10 or more. Files share a calibration
      when their C/B² agree **to within 1e-11**; compare the numbers with that
      tolerance, never as printed digits, which can round the files of one
      calibration apart. Grouping files is the client's.
    - `calibration_status`, where the reader gives the instrument's status
      log: for `first_scan` and `last_scan`, the `overdue` mass calibrations
      the log names (`polarity`, and `calibrated`, the time of the
      calibration in the instrument's local time, as recorded). The
      instrument names one once it is older than 25 h, so an empty list says
      none was. Left out when the reader gives no status log.

    :param sample_file_id: ID of the sample file.
    :param query_params: Which scans to describe, and which entries of each.
    :param user: Authenticated user.
    :return: The scan table of the sample file.
    """
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file_scans(sample_file_id, **query_params.model_dump())


#: The window of the raw download budget. How many source files one account
#: may download in it is `[backend] raw_download_limit` (60 by default, 0 for
#: no limit), read per request. A file runs to hundreds of megabytes, so a
#: client looping over every id it holds is held to a pace a shared server can
#: carry; a client working through a batch one file at a time stays well under
#: it. Counted in Redis, so the limit holds across workers.
RAW_DOWNLOAD_WINDOW_SECONDS = 600


@sample_files_router.get("/{sample_file_id}/raw")
@api_route(token_access=True)
async def get_sample_file_raw_route(
    sample_file_id: str,
    user=Depends(current_active_user),
):
    """
    Download the source data file of a sample file: the Orbitrap `.raw` or
    the TOF `.h5` it was converted from, byte for byte as it is stored.

    The file is streamed from the filestore with its `Content-Length`, under
    the name it was uploaded with (`Content-Disposition`). A sample file that
    keeps no source file - only its converted data is left - answers 404.
    Each account may start at most `[backend] raw_download_limit` downloads
    in ten minutes (60 by default; 0 sets no limit); past that the route
    answers 429.

    The web app asks for files with `POST /api/file/download`. Several come
    back as one zip in the user's temp store; a single one is named by its id
    and fetched from here, so it is never copied, and counts towards the
    same limit.

    :param sample_file_id: ID of the sample file.
    :param user: Authenticated user.
    :return: The source data file.
    """
    limit = runtime.config.raw_download_limit
    if limit:
        await enforce_user_rate_limit(
            user.id,
            times=limit,
            seconds=RAW_DOWNLOAD_WINDOW_SECONDS,
            scope="sample-file-raw",
        )
    await check_sample_file_instrument_access(sample_file_id, user, "guest")
    return await get_sample_file_raw(sample_file_id)


@sample_files_router.post("/{sample_file_id}/process")
@api_route(status_code=202)
async def process_sample_item_route(
    sample_file_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
):
    """Process a sample item, including creation, calibration, and matching.

    :param body: The data for processing the sample item.
    :param background_tasks: Background tasks for processing the item.
    :param user: Authenticated user with editor access to the file's instrument.
    :return: A dictionary confirming the processing has started.
    """
    await check_sample_file_instrument_access_bulk([sample_file_id], user, "editor")

    # Verify the existence of sample file
    sample_file = (await get_sample_file(sample_file_id)).get("data")

    # Get data for notifications
    process_id = gen_id(8)

    # A file a person chose the chemistry of, and one nothing binds now,
    # keep the modes their own samples hold, and how each of them was bound
    # - which is not necessarily anybody's choice: a token that has since
    # been renamed bound some of them. A file with samples that nothing
    # binds - no mode any longer, and no acquisition method that answers
    # for it - or with samples and an ambiguous name, is refused here with
    # nothing of it claimed: the run could only park the file.
    kept = await modes_to_rebind(sample_file_id)
    # The run clears what an earlier run left once it has bound the file,
    # and until it records its own stages the row would still say how that
    # run ended. A file another run has claimed is left to it.
    if not await claim_for_processing([sample_file_id], "Queued for processing."):
        raise HTTPException(
            status_code=409,
            detail=f"'{sample_file.get('filename')}' is being processed already",
        )
    background_tasks.add_task(
        spawn_auto_process_sample_file,
        sample_file_id=sample_file_id,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
        instrument=sample_file.get("instrument"),
        ionization_mode_ids=kept.mode_ids if kept else None,
        kept_provenance=kept.provenance if kept else None,
    )

    return {
        "message": f"Processing file '{sample_file.get('filename')}', please wait.",
        "process_id": process_id,
    }


@sample_files_router.post("/bind")
@api_route(status_code=202)
async def bind_sample_files_route(
    body: BindSampleFilesBody,
    user=Depends(current_active_user),
):
    """Process files that need a chemistry under ionization modes chosen for them.

    For files whose names carry no token of a configured mode. Each is bound
    to the chosen mode of each polarity it holds and processed as a token
    would have had it processed. A file that has samples already is rebuilt
    under the chosen modes, as re-processing rebuilds one, and a sample a
    person made from it is left as it is. An editor may choose.

    :param body: The files, and the modes chosen for them.
    :param user: The current authenticated user with editor permissions.
    :return: The files started and the files refused, with why.
    """
    await check_sample_file_instrument_access_bulk(body.sample_file_ids, user, "editor")
    return await bind_sample_files(
        sample_file_ids=body.sample_file_ids,
        ionization_mode_ids=body.ionization_mode_ids,
        user_id=user.id,
    )


@sample_files_router.post("/reprocess")
@api_route(status_code=202)
async def reprocess_sample_files_route(
    body: ReprocessSampleFilesBody,
    background_tasks: BackgroundTasks,
    user=Depends(current_active_user),
):
    """Reprocess sample files, including calibration and matching.

    :param body: Request body containing sample file IDs to reprocess.
    :param background_tasks: Background tasks for processing the files.
    :param user: The current authenticated user with admin permissions.
    :return: A dictionary confirming the processing has started.
    """
    await check_sample_file_instrument_access_bulk(body.sample_file_ids, user, "admin")

    # Get data for notifications
    process_id = gen_id(8)

    background_tasks.add_task(
        re_process_sample_files,
        sample_file_ids=body.sample_file_ids,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )

    return {
        "message": "Re-processing sample files, please wait.",
        "process_id": process_id,
    }


def _request_device_id(request: Request) -> int | None:
    """The paired device behind the request's bearer token, if any.

    Read from the value the auth layer resolved and validated for this request
    (see auth/backend.py), not from the raw header: one derivation, one
    lookup, and the same answer authentication acted on. Cookie-authenticated
    (web) requests and unbound tokens yield None; the upload is then
    attributed to the user alone.

    :param request: The incoming request.
    :return: The bound device id, or None when the request has none.
    :rtype: int | None
    """
    return getattr(request.state, "token_device_id", None)


def _uploaded_by(request: Request, user, mine: bool) -> dict:
    """The file-list filter ``uploaded_by_me`` asks for, as its keywords.

    The paired device behind the request's token when it has one: an agent
    is told about its own uploads, not about another agent's file of the same
    name. A request with no device is answered by its account.

    :param request: The request.
    :param user: The account it authenticated as.
    :param mine: Whether the asker wants only its own uploads.
    :return: ``get_sample_files`` keywords, none when ``mine`` is false.
    """
    if not mine:
        return {}
    device_id = _request_device_id(request)
    if device_id is not None:
        return {"uploaded_by_device_id": device_id}
    return {"uploaded_by_user_id": user.id}


async def check_instrument_taken_from_a_file_name(instrument: str) -> None:
    """Refuse an upload whose file name names no instrument the server knows.

    An instrument's name no longer has to say whether it is an Orbitrap or a
    TOF - the reader records that when it converts the file. But that only
    helps an upload that says which instrument it is *for*: a File Agent
    reports one, and the server files under it. An upload that carries only a
    file name has nothing else to go on, so its first segment still has to
    resolve - to an instrument the server already has files for, or to a name
    that says its own class. Otherwise a file called ``ambient_....raw``
    would quietly bring an instrument called "ambient" into being, with a
    workspace and a year's dataset behind it.

    :param instrument: The instrument read off the uploaded file name.
    :type instrument: str
    :raises ValueError: The name is not one the server can file under.
    """
    validate_instrument_name(instrument)
    if resolve_instrument_type(instrument, throw=False) is not None:
        # The name says its own class, as every name had to until now. No
        # lookup needed, and none of the existing sites pays for one.
        return
    if await instrument_type_of(instrument) is None:
        raise ValueError(
            f"Cannot tell what instrument '{instrument}' is. A file uploaded "
            "without a reported instrument is filed under the first segment of "
            "its name, which has to be an instrument this server already holds "
            "files for, or a name that says its own class (one containing "
            "'orbi', 'tof' or 'api'). Name the file for the instrument it came "
            "from, or upload it from a File Agent configured with the "
            "instrument it watches."
        )


async def check_upload_matches_the_instrument_class(
    instrument: str, uploaded_name: str
) -> None:
    """Refuse a file the other reader would have to open.

    An instrument is one kind of thing, and its class is its acquisition
    files': a ``.raw`` is an Orbitrap acquisition and a ``.h5`` a TOF one.
    Filing both under one name would leave that name with no class at all -
    the instrument list, the match defaults, the isotope resolution and the
    spectrum window each pick one, and they would not have to pick the same
    one. Refusing the second kind at the door is what keeps the question from
    arising, and it is the upload that is wrong: whoever pointed an agent at
    this instrument named someone else's.

    :param instrument: The instrument the upload is filed under.
    :type instrument: str
    :param uploaded_name: The uploaded file's name, extension included.
    :type uploaded_name: str
    :raises ValueError: The file's class contradicts the instrument's own.
    """
    extension = os.path.splitext(uploaded_name)[1].lower()
    uploaded_class = INSTRUMENT_TYPE_BY_EXTENSION.get(extension)
    if uploaded_class is None:
        # Not a source data file. Which extensions may be uploaded at all is
        # SampleFilesUpload's question, and it has already been asked.
        return
    recorded = await recorded_instrument_type(instrument)
    if recorded is not None and recorded != uploaded_class:
        raise ValueError(
            f"Instrument '{instrument}' is a {recorded} instrument, and "
            f"'{uploaded_name}' is a {uploaded_class} acquisition. One "
            "instrument records one kind of file, so this upload belongs "
            "under another instrument - check which one the uploading agent "
            "is configured to watch."
        )


async def check_upload_access(instrument: str, user) -> None:
    """Refuse an upload from an account that may not add to the instrument.

    An instrument with a workspace asks for editor in it. One without asks for
    the global editor role: the upload creates its workspace, and makes the
    account its owner.

    :param instrument: The instrument the upload is filed under.
    :type instrument: str
    :param user: The uploading account.
    :raises ForbiddenAccessException: 403, saying which role is missing.
    """
    try:
        await check_instrument_workspace_access(
            instrument, user, "editor", allow_new=True
        )
    except ForbiddenAccessException as refused:
        raise ForbiddenAccessException(
            f"Uploading files of instrument '{instrument}' needs the editor "
            "role in its workspace, or your account's own role to be editor "
            "when the instrument is new to this server."
        ) from refused


async def check_upload_admission(
    uploaded_name: str, reported: str | None, user
) -> tuple[str, str]:
    """Where an upload is filed, once it may be filed there.

    Asked when a resumable upload is created, before any of its bytes are
    sent, and again when it completes, since the answer can change in between.

    The role comes before what is said of the instrument, so an account that
    may not upload to it is told nothing else about it.

    :param uploaded_name: The file's name as uploaded (base name only).
    :type uploaded_name: str
    :param reported: The instrument the uploader reported, cleaned, or None.
    :type reported: str | None
    :param user: The uploading account.
    :return: The name the file is stored under and its instrument.
    :rtype: tuple[str, str]
    :raises ForbiddenAccessException: The account may not upload to it.
    :raises ValueError: The name places no instrument, or the file is of
        another class than the instrument's.
    """
    # The upload is filed under the instrument the agent reports with it,
    # and stored under a name that starts with it; without one, under the
    # first segment of its name, as before (see file_upload_name).
    stored_name, instrument = file_upload_name(uploaded_name, reported)
    validate_instrument_name(instrument)
    await check_upload_access(instrument, user)
    # A reported instrument is the agent's to name, whatever it is called; one
    # read off the file name has to be one the server can already place.
    if not reported:
        await check_instrument_taken_from_a_file_name(instrument)
    await check_upload_matches_the_instrument_class(instrument, uploaded_name)
    return stored_name, instrument


def _uploaded_name(metadata: dict) -> str:
    """The base name of an upload, from either key it may come under.

    The keys are those `_reject_incomplete_metadata` lets an upload in with.
    Only the base name is taken, so that a name cannot carry a path.
    """
    return os.path.basename(metadata.get("filename") or metadata["name"])


@sample_files_router.post("/upload")
@api_route(status_code=201, token_access=True)
async def upload_sample_files_route(
    request: Request,
    files: list[UploadFile] = File(..., description="Multiple files to upload"),
    instrument_timezone: str | None = Form(
        None,
        alias="timezone",
        description="IANA timezone of the uploading machine (agents send this)",
    ),
    user=Depends(current_active_user),
) -> dict:
    """
    Uploads multiple sample files to the server in a single batch operation.

    Checks that the user has editor access to each file's instrument workspace
    before uploading.  The instrument is derived from the filename prefix.

    :param request: The incoming request (for upload attribution).
    :param files: List of files to be uploaded via multipart form data
    :param instrument_timezone: IANA timezone reported by the uploading machine
    :param user: The authenticated user
    :return: A dict response with sample files upload results
    """
    # Check per-instrument access for each file
    for f in files:
        if not f.filename:
            raise ValueError("Upload filename must not be empty")
        # Normalize to basename to prevent path traversal
        f.filename = os.path.basename(f.filename)
        await check_upload_admission(f.filename, None, user)

    # Validate files using Pydantic model
    validated_files = SampleFilesUpload(files=files)

    # Single token validation for the entire upload process
    access_token = await get_access_token(user=user, service_name="file-converter")

    return await upload_sample_files(
        files=validated_files.files,
        user=user,
        access_token=access_token,
        device_id=_request_device_id(request),
        instrument_timezone=instrument_timezone,
    )


async def _provenance_of_upload(
    path: str, metadata: dict, uploaded_name: str
) -> tuple[dict | None, str | None]:
    """What a finished upload carries to say where its file came from.

    Its acquisition record, and its hash once the bytes received have been
    found to have it. Never raises: the transfer is over and accepted, so
    there is nobody left to refuse, and the file matters more than what was
    said about it.

    :param path: Where the uploaded file is.
    :type path: str
    :param metadata: The upload's metadata.
    :type metadata: dict
    :param uploaded_name: The name the file was uploaded under, for the log.
    :type uploaded_name: str
    :return: The record to keep and the verified SHA-256, None for each the
        upload does not give.
    :rtype: tuple[dict | None, str | None]
    """
    try:
        record = record_from_upload(metadata)
    except ValueError as unusable:
        # Refused when the upload was created, so this is a record that was
        # acceptable then and is not now - a worker updated in between.
        runtime.logger.warning(
            f"The acquisition record sent with '{uploaded_name}' is not kept, "
            f"as {unusable}; the file is stored without it"
        )
        record = None

    reported = reported_sha256(metadata)
    if reported is None:
        return record, None
    try:
        received = await asyncio.to_thread(file_sha256, path)
    except OSError as error:
        runtime.logger.warning(
            f"Could not hash '{uploaded_name}' to check it against the hash "
            f"it was uploaded with ({error}); its hash is not recorded"
        )
        return record, None
    if received != reported:
        # Nothing can un-accept the upload now. Saying so is what is left:
        # the file the server holds is not the file its uploader hashed.
        runtime.logger.warning(
            f"'{uploaded_name}' did not arrive as it was sent: its uploader "
            f"reported SHA-256 {reported} and the bytes received have "
            f"{received}. The file is stored and processed, and no hash is "
            "recorded for it."
        )
        return record, None
    return record, received


def get_upload_handler(
    request: Request,
    user=Depends(current_active_user),
):
    """Get the upload handler for TUS file uploads.

    Checks that the user has editor access to the instrument workspace
    derived from the uploaded filename before processing.

    :param request: The incoming request (for upload attribution).
    :param user: The current authenticated user.
    :return: A callable that handles the file upload.
    """

    async def handler(file_path: str, metadata: dict):
        uploaded_name = _uploaded_name(metadata)
        source_filename = os.path.basename(
            metadata.get("source_filename") or uploaded_name
        )

        # Asked at the upload's creation too. What it was told then may have
        # changed while the bytes arrived: a role taken away, an instrument
        # that has since been given the other class.
        reported = reported_instrument_or_none(metadata.get("instrument"))
        stored_name, _ = await check_upload_admission(uploaded_name, reported, user)

        # Rename file from temporary name to the name it is stored under
        dest_path = os.path.join(os.path.dirname(file_path), stored_name)
        shutil.move(file_path, dest_path)

        acquisition, sha256 = await _provenance_of_upload(
            dest_path, metadata, uploaded_name
        )

        # Single token validation for the entire upload process
        access_token = await get_access_token(user=user, service_name="file-converter")
        # Process the uploaded file
        await upload_sample_file(
            dest_path,
            user=user,
            access_token=access_token,
            device_id=_request_device_id(request),
            instrument_timezone=metadata.get("timezone"),
            browser_timezone=metadata.get("browser_timezone"),
            source_filename=source_filename,
            acquisition=acquisition,
            sha256=sha256,
        )
        # The instrument the agent says it watches, kept on its device row so
        # Paired machines shows where its data goes. Attribution must never
        # fail an ingest, so a failure here is logged, not raised.
        try:
            await record_reported_instrument(
                _request_device_id(request), metadata.get("instrument")
            )
        except Exception:
            runtime.logger.exception(
                "Could not record the instrument reported by the uploading device"
            )

    return handler


# In-flight tus uploads get their own subdirectory so they never share a
# namespace with the per-user download dirs under temp/ (served by /api/temp).
# Created eagerly: tuspyserver touches the upload file before running its own
# makedirs (TusUploadFile.__init__ calls create() first), so on a fresh
# environment the very first upload would 500. Every worker imports this
# module after the startup temp reset, so the dir is in place before any
# request.
_tus_files_dir = runtime.env.path("temp", "tus")
os.makedirs(_tus_files_dir, exist_ok=True)

# Cap for a single tus upload, advertised to clients as Tus-Max-Size. The cap
# is per upload - it does not bound how many files a client may transfer -
# and exists so one runaway transfer cannot fill the disk. nginx only bounds
# individual PATCH chunk bodies, so the accumulated upload size must be
# enforced here. It lives in [meta] rather than [backend] because the web
# uploader sizes its own client-side restriction from the same value.
_tus_max_upload_bytes = runtime.meta.tus_max_upload_gb * 1024**3

# Free space that must remain on the spool's filesystem once an upload is
# admitted: `[backend] tus_min_free_disk_gb`, read through
# mascope_backend.api.lib.disk_floor, which a raw-file bundle for download is
# held to as well. The cap above bounds one transfer; it does not bound N
# concurrent ones, which is how a disk fills with entirely legitimate uploads,
# so the bytes admitted uploads have yet to send count against it too.
# Same house pattern as the update guard's MASCOPE_UPDATE_MIN_FREE_GB (the
# CLI's auto_update) and MIN_FREE_GB in tooling/disk-check.sh - the default
# matches the latter, so uploads start being refused around the point the disk
# monitor already alerts.

# How long a tus spool entry may go untouched before it is treated as
# abandoned. Keyed on mtime, not on the creation-time expiry tuspyserver
# writes into <uid>.info: a PATCH rewrites the data file, so a slow but live
# multi-hour transfer can never be swept, while tuspyserver's own expiry is
# fixed at creation and would reap it.
_TUS_PARTIAL_MAX_AGE_S = 24 * 60 * 60


def _sweep_abandoned_partials() -> None:
    """Delete spool entries untouched for `_TUS_PARTIAL_MAX_AGE_S`.

    A client that starts an upload and never comes back leaves a partial (and
    its .info sidecar) behind. tuspyserver ships a gc for them but nothing
    calls it, and temp/ is otherwise cleared only by the startup reset, so on a
    long-lived deployment partials accumulate until the free-space floor below
    starts refusing everything. Swept at admission rather than on a timer: it
    is the moment the space is about to be needed, it needs no scheduler, and
    upload traffic throttles it naturally.
    """
    cutoff = time.time() - _TUS_PARTIAL_MAX_AGE_S
    try:
        entries = list(os.scandir(_tus_files_dir))
    except OSError as error:
        runtime.logger.warning(f"Could not sweep {_tus_files_dir}: {error}")
        return
    for entry in entries:
        try:
            if not entry.is_file() or entry.stat().st_mtime >= cutoff:
                continue
            os.remove(entry.path)
        except FileNotFoundError:
            continue  # another worker swept it first
        except OSError as error:
            runtime.logger.warning(f"Could not remove {entry.path}: {error}")
        else:
            runtime.logger.info(f"Removed abandoned tus partial: {entry.name}")


def _unwritten_upload_bytes() -> int:
    """The bytes the uploads in the spool have declared and not yet written.

    An upload claims its declared length from its creation, and each chunk
    that lands moves bytes from the claim to the disk. The claim is read off
    the spool itself, so every worker sees the same one and nothing has to
    give it back: it ends when the upload's data file leaves the spool. That
    is when the upload completes and is moved out to be processed, when its
    client deletes it, when `_sweep_abandoned_partials` drops it after
    `_TUS_PARTIAL_MAX_AGE_S` without a byte, or when a restart clears temp/.
    An upload whose bytes have all arrived claims nothing, wherever it is.

    The .info sidecar outlives a completed upload until the sweep, so it
    counts only beside its data file. One that cannot be read counts for
    nothing: tuspyserver answers 404 for such an upload, so no more of its
    bytes can come. Nor can a negative declared length, which the protocol
    forbids and the library lets through, take from the others' claims.

    :return: The bytes still to come, 0 when the spool cannot be read.
    :rtype: int
    """
    try:
        names = os.listdir(_tus_files_dir)
    except OSError as error:
        runtime.logger.warning(f"Could not read {_tus_files_dir}: {error}")
        return 0
    claimed = 0
    for name in names:
        path = os.path.join(_tus_files_dir, name)
        try:
            with open(f"{path}.info", encoding="utf-8") as info:
                declared = json.load(info)["size"]
            claimed += max(0, declared - os.path.getsize(path))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # a sidecar, finished meanwhile, or no usable record
    return claimed


#: The Upload-Metadata fields tuspyserver insists on, each under either of two
#: keys: the field's name and the keys the library takes for it, first the one
#: this repository's clients send.
_TUS_REQUIRED_METADATA = (
    ("file name", ("filename", "name")),
    ("file type", ("filetype", "type")),
)


def _reject_incomplete_metadata(metadata: dict) -> None:
    """Refuse a tus upload whose metadata lacks a field the library needs.

    tuspyserver takes any metadata at creation, and only its HEAD route
    insists on a file name (``filename`` or ``name``) and a file type
    (``filetype`` or ``type``), answering 400 there and logging an error that
    carries the upload's id. A client that resumes with HEAD, as the SDK
    does, therefore creates the upload, is refused at the next step, and
    leaves a stranded partial behind, one error report per file. Refused
    here instead, the upload never exists and the client reads which field
    to send. An empty value counts as missing under every key. That is
    stricter than the library, which lets an empty ``name`` or ``type`` pass.

    A partial upload of the concatenation extension would be exempt at HEAD,
    but its final upload declares no Upload-Length and is refused by
    `_reject_oversized_upload`, so no partial can come to anything here.

    :param metadata: The upload's decoded metadata.
    :type metadata: dict
    :raises HTTPException: 400, naming each missing field and its key.
    """
    missing = [
        f"the {field} ('{keys[0]}')"
        for field, keys in _TUS_REQUIRED_METADATA
        if not any(metadata.get(key) for key in keys)
    ]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Upload-Metadata must carry {' and '.join(missing)}. "
                "mascope-sdk's upload sends both."
            ),
        )


def _reject_oversized_upload(metadata: dict, upload_info: dict) -> None:
    """Refuse to create a tus upload that would exceed, or could evade, the cap.

    A declared length over the cap fails creation with 413 so the client
    reports a clear error. A creation that omits Upload-Length (a deferred
    length) is refused with 411: tuspyserver never re-checks the length such an
    upload declares on a later PATCH against ``max_size``, and its streaming
    guard truncates silently (a swallowed 413) instead of erroring, so a
    deferred upload could bypass the cap or complete truncated. No shipped
    client defers length, so requiring it up front closes that gap.
    """
    size = upload_info.get("size")
    if size is None:
        raise HTTPException(
            status_code=411,
            detail="Resumable uploads must declare Upload-Length at creation.",
        )
    if size > _tus_max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Upload of {size / 1024**3:.1f} GB exceeds the per-upload "
                f"limit of {_tus_max_upload_bytes / 1024**3:.1f} GB"
            ),
        )


def _reject_when_disk_is_low(upload_info: dict) -> None:
    """Refuse a creation that cannot fit alongside the free-space floor.

    Call after `_reject_oversized_upload`, which guarantees a declared size.
    The floor's rules are :mod:`~mascope_backend.api.lib.disk_floor`'s: off at
    0, and never refusing when the free space cannot be read. What the uploads
    already admitted have yet to write counts as taken
    (`_unwritten_upload_bytes`), so uploads created together cannot each be
    promised the same space.

    The refusal is 507 rather than 413: the request is fine, the server has
    nowhere to put it, and the condition clears when space is freed. Clients
    treat 5xx as retryable, so an instrument agent keeps trying rather than
    setting an irreplaceable raw file aside.
    """
    claimed = _unwritten_upload_bytes()
    shortfall = disk_shortfall(
        _tus_files_dir, upload_info.get("size") or 0, claimed=claimed
    )
    if shortfall is None:
        return
    runtime.logger.warning(shortfall.log_line("upload", _tus_files_dir))
    raise HTTPException(status_code=507, detail=shortfall.message("upload"))


def _reject_unusable_acquisition_record(metadata: dict) -> None:
    """Refuse an upload whose acquisition record cannot be kept.

    Here, when the upload is created, because this is the one moment the
    uploader can do something about it: the agent that sent the record reads
    the reason, says it where the operator of the instrument will see it, and
    sends the file again without the record. Accepted and dropped in silence,
    the record would be lost with nobody the wiser.

    :param metadata: The upload's metadata.
    :type metadata: dict
    :raises HTTPException: 422, naming what is wrong with the record.
    """
    try:
        record_from_upload(metadata)
    except ValueError as unusable:
        raise HTTPException(
            status_code=422,
            detail=(
                "The acquisition record sent with this upload is not kept, as "
                f"{unusable}. Send the file without it."
            ),
        ) from unusable


async def _tus_pre_create_hook(metadata: dict, upload_info: dict, user) -> None:
    """Refuse a tus upload at creation, before any bytes are transferred.

    tuspyserver marks an upload complete once its final chunk is written and
    only then runs the completion hook, so a refusal at completion cannot
    un-accept the transfer: the client reads the recreated file's offset as done
    and reports success while the bytes are stranded. Every admission check
    therefore runs here, at creation - the metadata fields an upload needs
    later, the per-upload size cap, the free-space floor (with a sweep of
    abandoned partials first, so reclaimed space counts toward it), an
    acquisition record that cannot be kept, the account's role and the
    instrument the upload names (`check_upload_admission`), and converter
    availability, so an upload started while no converter is connected is
    turned away up front instead of transferred in full and then dropped.

    The free-space floor comes last, after every check that awaits.
    tuspyserver creates the spool entry right after this hook without giving
    up the event loop, so no other creation in this worker can be admitted
    between the floor's reading of the claims and this upload's own claim.
    """
    _reject_incomplete_metadata(metadata)
    _reject_oversized_upload(metadata, upload_info)
    _reject_unusable_acquisition_record(metadata)
    await check_upload_admission(
        _uploaded_name(metadata),
        reported_instrument_or_none(metadata.get("instrument")),
        user,
    )
    _sweep_abandoned_partials()
    await ensure_converter_available()
    _reject_when_disk_is_low(upload_info)


async def _carries_a_body(request: Request) -> bool:
    """Whether a request has a body, reading no more of it than that takes.

    A declared length answers it unread. A chunked body declares none, so its
    first bytes do: a proxy may forward an empty body as chunked, and that is
    no body.
    """
    length = request.headers.get("content-length")
    if length is not None:
        return int(length) > 0
    async for chunk in request.stream():
        if chunk:
            return True
    return False


async def get_tus_pre_create_hook(request: Request, user=Depends(current_active_user)):
    """The admission checks for a creation, which must carry no body.

    tuspyserver takes a creation's body as the upload's first bytes (the
    protocol's creation-with-upload extension): it reads the whole body into
    memory and writes it to the spool without comparing it with the declared
    Upload-Length or the cap, so those bytes would be held to nothing that
    was checked. Refused here, where the request is at hand and before any of
    it is read. This repository's clients create first and send every byte in
    a PATCH.

    :param request: The creation request.
    :param user: The account creating the upload, which the hook checks.
    :return: The hook tuspyserver runs on the upload's metadata and size.
    :raises HTTPException: 400 when the request carries a body.
    """
    if await _carries_a_body(request):
        raise HTTPException(
            status_code=400,
            detail=(
                "A resumable upload is created without a body. Send the "
                "file's bytes in PATCH requests to the upload's location."
            ),
        )

    async def admit(metadata: dict, upload_info: dict) -> None:
        await _tus_pre_create_hook(metadata, upload_info, user)

    return admit


_tus_upload_router = create_tus_router(
    files_dir=_tus_files_dir,
    upload_complete_dep=get_upload_handler,
    prefix="api/sample/files/upload/tus",
    max_size=_tus_max_upload_bytes,
    pre_create_dep=get_tus_pre_create_hook,
)

# The TUS routes are generated by tuspyserver, so they cannot take the
# @api_route decorator. Stamp their endpoints token-accessible so agents
# (file-agent, instrument-agent, tof-agent) can upload with a Bearer token,
# exactly like on the legacy POST /upload route; the web app authenticates with
# its cookie either way. Without the stamp, get_enabled_backends rejects every
# Bearer-token request to these routes with 401. Stamp the generated routes
# directly (the wrapper below serves these same endpoint functions).
for _route in _tus_upload_router.routes:
    _route.endpoint.token_access = True

# Authenticates every generated tus route before the route body runs, and it is
# load-bearing: tuspyserver's own `auth=` hook is declared after the chunk-writing
# dependency on PATCH, so an unauthenticated PATCH would stream its body to disk
# before the 401. A router-level dependency runs ahead of a route's own, so it
# covers HEAD/OPTIONS/DELETE too - none of which reach `get_upload_handler`, and
# which would otherwise answer anonymously.
#
# Measured on this branch against a live backend, unauthenticated, with
# `GET /api/workspaces` answering 401 from the same client as a control: OPTIONS,
# HEAD, DELETE and POST all return 401.
#
# Do not remove it on the grounds that `get_upload_handler` already requires a
# session - that only covers POST and PATCH.
#
# One caution for anyone verifying this, learned the hard way: these routes do not
# appear in `fast.routes` by path, only underneath an `original_router`, so
# inspecting the generated router's own dependants shows no identity on
# HEAD/OPTIONS/DELETE and reads as a gap that is not there. Probe a *running*
# backend, and pin which build it is - a probe against a deployment predating this
# comment produced exactly that false conclusion. UPLOAD-03 in the pentest suite
# checks it on every run, and fails against builds released before 2026-08-12.
sample_files_upload_router = APIRouter(dependencies=[Depends(current_active_user)])
sample_files_upload_router.include_router(_tus_upload_router)
