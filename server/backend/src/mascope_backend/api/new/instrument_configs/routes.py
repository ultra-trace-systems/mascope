from fastapi import APIRouter, BackgroundTasks, Depends

from mascope_backend.api.controllers.sample.lib.sample_file_fetch import (
    fetch_sample_file,
)
from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.new.auth.dependencies import editor_user, guest_user
from mascope_backend.api.new.instrument_configs.schemas import (
    CreateInstrumentConfigBody,
    FitInstrumentConfigBody,
    GetInstrumentConfigsQueryParams,
    LenderQueryParams,
)
from mascope_backend.api.new.instrument_configs.service import (
    create_instrument_config,
    delete_instrument_config,
    fit_instrument_config,
    get_instrument_config,
    get_instrument_configs,
    get_lender,
)
from mascope_backend.api.new.workspaces.dependencies import (
    access_granted,
    accessible_acquisition_instruments,
    check_filename_file_access,
    check_filename_file_instrument_access,
    check_instrument_config_access,
    check_instrument_workspace_access,
)
from mascope_backend.db.id import gen_id
from mascope_file.name import get_instrument_name, validate_instrument_name


instrument_configs_router = APIRouter(
    prefix="/api/instrument_configs", tags=["Instrument Configs"]
)


@instrument_configs_router.get("")
@api_route()
async def get_instrument_configs_route(
    query_params: GetInstrumentConfigsQueryParams = Depends(),
    user=Depends(guest_user),
):
    """
    Retrieve a list of instrument functions.

    An instrument function is fitted on a file, so it is read as the file is:
    asking for an instrument, by its name or by a filename that starts with
    it, takes a guest of its workspace. Asking for none lists those of the
    instruments the caller may read.

    :param query_params: Query parameters for filtering, sorting, and pagination.
    :type query_params: GetInstrumentConfigsQueryParams
    :param user: The current authenticated user (guest or higher).
    :type user: User
    :return: A list of instrument functions and the total count.
    :rtype: dict
    """
    instrument = query_params.instrument or (
        get_instrument_name(query_params.filename) if query_params.filename else None
    )
    if instrument:
        await check_instrument_workspace_access(instrument, user, "guest")
    return await get_instrument_configs(
        **query_params.model_dump(),
        allowed_instruments=await accessible_acquisition_instruments(user),
    )


@instrument_configs_router.get("/by_filename/{filename}")
@api_route(token_access=True)
async def get_instrument_config_by_filename_route(
    filename: str,
    user=Depends(guest_user),
):
    """
    Retrieve details of a specific instrument config by a sample filename.

    The caller must be able to read the file: a guest of its instrument's
    workspace, or of a workspace holding a sample of it. The file converter
    asks while it rebuilds a file's peaks, with the token of whoever caused
    the rebuild, who may reach the file only through a sample.

    A borrowed function's ``borrowed_from`` names another file of the
    instrument, so it is None for a caller who is no guest of its workspace,
    as ``/lender`` refuses them.

    :param filename: The filename for which to retrieve the instrument config.
    :type filename: str
    :return: The requested instrument function's details.
    :rtype: dict
    """
    await check_filename_file_access(filename, user, "guest")
    result = await get_instrument_config(
        filename=filename,
    )
    config = result["data"]
    if config["borrowed_from"] is not None and not await access_granted(
        check_instrument_workspace_access(config["instrument"], user, "guest")
    ):
        config["borrowed_from"] = None
    return result


@instrument_configs_router.get("/lender")
@api_route(token_access=True)
async def get_lender_route(
    query_params: LenderQueryParams = Depends(),
    user=Depends(guest_user),
):
    """
    The file a TOF file may take its peak width and shape from: the nearest
    file of its instrument and polarity, in a mode with calibrants, with an
    instrument function fitted on its own spectrum, within 30 minutes.

    Asked by the file converter before the file has a record, so it takes
    the file's instrument, polarity, start and length.

    The caller must be a guest of the instrument's workspace, since the
    answer names one of its files. The converter asks with the uploader's
    token. An instrument with no workspace yet is let through, as the upload
    routes let it through: its first file is being converted, it has no
    file to lend, and processing that file makes the workspace.

    :param query_params: The file's instrument, polarity, start and length.
    :type query_params: LenderQueryParams
    :return: The lender and its instrument function, or None under ``data``.
    :rtype: dict
    """
    await check_instrument_workspace_access(
        query_params.instrument, user, "guest", allow_new=True
    )
    return await get_lender(query_params)


@instrument_configs_router.get("/by_id/{instrument_function_id}")
@api_route()
async def get_instrument_config_by_id_route(
    instrument_function_id: str,
    user=Depends(guest_user),
):
    """
    Retrieve details of a specific instrument config by its instrument function id.

    For a guest of the instrument's workspace.

    :param instrument_function_id: The unique identifier of the instrument config to retrieve.
    :type instrument_function_id: str
    :return: The requested instrument function's details.
    :rtype: dict
    """
    await check_instrument_config_access(instrument_function_id, user, "guest")
    return await get_instrument_config(
        instrument_function_id=instrument_function_id,
    )


@instrument_configs_router.post("")
@api_route(status_code=201, token_access=True)
async def create_instrument_config_route(
    body: CreateInstrumentConfigBody,
    user=Depends(editor_user),
):
    """Create a new instrument function.

    Takes what uploading the file takes: editor in the instrument's
    workspace, beside the global role. The converter asks with the uploader's
    token, before the file has a record, so an instrument with no workspace
    yet is let through as its upload is.

    :param body: The data required to create a new instrument function.
    :type body: InstrumentConfigCreateBody
    :param user: The current authenticated user, defaults to Depends(editor_user).
    :type user: User, optional
    :return: A dictionary containing the details of the created instrument function.
    :rtype: dict
    """
    await check_instrument_workspace_access(
        body.instrument, user, "editor", allow_new=True
    )
    validate_instrument_name(body.instrument)
    return await create_instrument_config(instrument_config=body)


@instrument_configs_router.delete("/{instrument_function_id}")
@api_route()
async def delete_instrument_config_route(
    instrument_function_id: str,
    user=Depends(editor_user),
):
    """Delete a specific instrument function by ID.

    Takes admin in the instrument's workspace, as deleting a file does.

    :param instrument_function_id: The unique identifier of the instrument function to delete.
    :type instrument_function_id: str
    :param user: The current authenticated user, defaults to Depends(editor_user).
    :type user: User, optional
    """
    await check_instrument_config_access(instrument_function_id, user, "admin")
    return await delete_instrument_config(instrument_function_id)


@instrument_configs_router.post("/fit")
@api_route(status_code=202)
async def fit_instrument_config_route(
    body: FitInstrumentConfigBody,
    background_tasks: BackgroundTasks,
    user=Depends(editor_user),
):
    """Fit instrument functions for a specific sample file.

    Reads the file's spectrum, so it takes what reprocessing the file takes:
    admin in the workspace of the file's instrument. A file that does not
    exist is refused as one of another instrument is.

    :param body: The details required for fitting instrument functions.
    :type body: FitInstrumentConfigBody
    :param background_tasks: Background tasks for asynchronous processing.
    :type background_tasks: BackgroundTasks
    :param user: The current authenticated user, defaults to Depends(editor_user).
    :type user: User, optional
    :return: A dictionary indicating the fitting process has started.
    :rtype: dict
    """
    await check_filename_file_instrument_access(body.filename, user, "admin")
    process_id = gen_id(8)
    sample_file = await fetch_sample_file(filename=body.filename)
    background_tasks.add_task(
        fit_instrument_config,
        sample_file=sample_file,
        fit_params=body.instrument_config_params,
        independent_transaction=True,
        user_id=user.id,
        process_id=process_id,
    )
    return {
        "message": f"Fitting instrument config for {body.filename}, this can take a moment.",
        "process_id": process_id,
    }
