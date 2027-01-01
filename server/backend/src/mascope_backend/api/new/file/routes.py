from fastapi import APIRouter, BackgroundTasks, Depends

from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.lib.rate_limit import enforce_user_rate_limit
from mascope_backend.api.new.auth.dependencies import current_active_user
from mascope_backend.api.new.file.schema import (
    BatchFileDownloadBody,
    FileDownloadBody,
    MzMLExportBody,
)
from mascope_backend.api.new.file.service import (
    batch_sample_file_ids,
    download_files,
    export_mzml,
)
from mascope_backend.api.new.workspaces.dependencies import (
    check_batch_or_file_instrument_access,
    check_sample_access_bulk,
    check_sample_file_instrument_or_item_access_bulk,
)
from mascope_backend.api.routes.sample.files.sample_files_routes import (
    RAW_DOWNLOAD_WINDOW_SECONDS,
)
from mascope_backend.db import User
from mascope_backend.db.id import gen_id
from mascope_backend.runtime import runtime


file_router = APIRouter(prefix="/api/file", tags=["Parameters"])

#: The count `POST /api/file/download`, `POST /api/file/download/batch` and
#: `POST /api/file/mzml` share. Each request counts once, one file or many: a
#: request of many files writes them into one zip in the caller's temp store,
#: kept for a day, and an export writes its mzML there, so how often an
#: account may ask is what bounds the space it can take. The budget
#: is the source data file route's, `[backend] raw_download_limit` per
#: `RAW_DOWNLOAD_WINDOW_SECONDS`, counted apart from that route's own.
RAW_BUNDLE_SCOPE = "sample-file-download"


async def _count_download_request(user: User) -> None:
    """
    Count one request on the download routes against the account's budget.

    Called before the access checks, as the source data file route calls its
    own, so a request refused for access counts too, and nothing is looked up
    for a request over the budget. At a limit of 0 nothing is counted.

    :param user: The authenticated user.
    :raises HTTPException: 429 with ``Retry-After`` when the account is over
        its budget.
    """
    limit = runtime.config.raw_download_limit
    if limit:
        await enforce_user_rate_limit(
            user.id,
            times=limit,
            seconds=RAW_DOWNLOAD_WINDOW_SECONDS,
            scope=RAW_BUNDLE_SCOPE,
        )


@file_router.post("/download")
@api_route(status_code=202)
async def download_file_route(
    body: FileDownloadBody,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_active_user),
):
    """Download one or more sample files if available.

    Checks that the user has guest-level access to each requested file,
    through its instrument workspace or a sample of it, for the whole list in
    one go: one foreign id refuses the request. One file is named by its id for the web app to
    fetch from ``GET /api/sample/files/{id}/raw``; more are written into one
    zip in the user's temp store, which is refused when it would leave less
    than ``[backend] tus_min_free_disk_gb`` free there.

    Each account may make at most ``[backend] raw_download_limit`` requests
    in ten minutes (60 by default; 0 sets no limit) on this route,
    ``POST /api/file/download/batch`` and ``POST /api/file/mzml`` together,
    one file or many each; past that it answers 429 with ``Retry-After``. The count is apart from the
    source data file route's.

    :param body: The request body containing sample file IDs to download.
    :type body: FileDownloadBody
    :param user: The authenticated user.
    :raises HTTPException: 429 when the account is over its budget.
    :return: Dictionary containing a message and the process ID.
    """
    await _count_download_request(user)
    await check_sample_file_instrument_or_item_access_bulk(
        body.sample_file_ids, user, "guest"
    )

    process_id = gen_id(8)

    background_tasks.add_task(
        download_files,
        sample_file_ids=body.sample_file_ids,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )
    return {
        "message": "Downloading sample files, please wait.",
        "process_id": process_id,
    }


@file_router.post("/download/batch")
@api_route(status_code=202)
async def download_batch_files_route(
    body: BatchFileDownloadBody,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_active_user),
):
    """Download the raw files of every sample in a batch.

    The batch's sample files are resolved here, each once, and downloaded as
    ``POST /api/file/download`` downloads them: one file as it is, more as
    one zip.

    The access is that route's for each file, taken for the whole batch:
    guest in the batch's workspace, whose samples reference every file, or
    guest in the instrument workspace of each of the batch's files.

    The request counts towards the same budget as that route's, in the count
    the download routes and ``POST /api/file/mzml`` share: at most ``[backend] raw_download_limit`` requests per
    account in ten minutes (0 sets no limit), past which it answers 429 with
    ``Retry-After``. The zip is refused, as that route's, when it would leave
    less than ``[backend] tus_min_free_disk_gb`` free in the temp store.

    :param body: The request body naming the batch.
    :type body: BatchFileDownloadBody
    :param user: The authenticated user.
    :raises HTTPException: 429 when the account is over its budget.
    :raises ForbiddenAccessException: If neither path grants access, or the
        batch does not exist.
    :raises NotFoundException: If the batch has no samples.
    :return: Dictionary containing a message and the process ID.
    """
    await _count_download_request(user)
    await check_batch_or_file_instrument_access(body.sample_batch_id, user, "guest")

    sample_file_ids = await batch_sample_file_ids(body.sample_batch_id)
    if not sample_file_ids:
        raise NotFoundException("The batch has no samples")

    process_id = gen_id(8)

    background_tasks.add_task(
        download_files,
        sample_file_ids=sample_file_ids,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )
    return {
        "message": "Downloading the batch's sample files, please wait.",
        "process_id": process_id,
    }


@file_router.post("/mzml")
@api_route(status_code=202)
async def export_mzml_route(
    body: MzMLExportBody,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_active_user),
):
    """Write sample files, or the time windows of samples, as mzML.

    A sample file is written whole; a sample is its file's scans of its
    polarity between its ``t0`` and ``t1``. Each spectrum holds the scan's
    centroids. Only Thermo raw files can be written.

    A sample file needs the same access as downloading it, a sample guest
    access to its workspace; each list is checked whole, and one id refused
    refuses the request. The files are written in the background, and the
    notification that says they are done names the download.

    The request counts towards the download routes' budget, in the count they
    share: at most ``[backend] raw_download_limit`` requests per account in
    ten minutes (0 sets no limit), past which it answers 429 with
    ``Retry-After``. It is counted before the access checks. The export
    keeps ``[backend] tus_min_free_disk_gb`` free in the temp store as it
    writes: below that it stops, removes what it wrote and ends in a 507
    error notification.

    :param body: The sample files and samples to write.
    :type body: MzMLExportBody
    :param user: The authenticated user.
    :raises HTTPException: 429 when the account is over its budget.
    :return: Dictionary containing a message and the process ID.
    """
    await _count_download_request(user)
    if body.sample_file_ids:
        await check_sample_file_instrument_or_item_access_bulk(
            body.sample_file_ids, user, "guest"
        )
    if body.sample_item_ids:
        await check_sample_access_bulk(body.sample_item_ids, user, "guest")

    process_id = gen_id(8)

    background_tasks.add_task(
        export_mzml,
        sample_file_ids=body.sample_file_ids,
        sample_item_ids=body.sample_item_ids,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )
    return {
        "message": "Writing mzML, please wait.",
        "process_id": process_id,
    }
