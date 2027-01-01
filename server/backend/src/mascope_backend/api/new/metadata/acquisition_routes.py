"""
FastAPI routes of acquisition metadata, ``/api/metadata/acquisition``.

Values of registry fields written on a raw file, or on one part of it, and
read through by every sample of the file in every batch
(``docs/dev/sample_filters_and_metadata.md``, section 4.4). Editors of the
file's instrument workspace write (decision 3). A reader of the instrument
workspace, or of a workspace holding a sample of the file, reads; so a batch
editor without the instrument right reads only.
"""

from fastapi import APIRouter, Depends

from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.new.auth.dependencies import current_active_user
from mascope_backend.api.new.metadata.acquisition_schema import (
    AcquisitionMetadataBulkChange,
    AcquisitionMetadataChange,
    AcquisitionMetadataQuery,
    GetAcquisitionMetadataQueryParams,
)
from mascope_backend.api.new.metadata.acquisition_service import (
    get_acquisition_metadata,
    write_acquisition_metadata,
)
from mascope_backend.db import User


acquisition_metadata_router = APIRouter(
    prefix="/api/metadata/acquisition", tags=["metadata"]
)


@acquisition_metadata_router.post("/read")
@api_route()
async def read_acquisition_metadata_route(
    body: AcquisitionMetadataQuery,
    user: User = Depends(current_active_user),
):
    """
    Read the acquisition metadata of several files and parts, or of every
    file a batch's samples read. Each record holds the row's own ``values``,
    the ``effective`` merge a sample of it reads (its part's row over its
    file's, a null clearing what is inherited), who wrote it last and when,
    and whether the caller may write it. 403 if the caller may not read one
    of the files, or the batch.
    """
    targets = (
        None
        if body.items is None
        else [(item.sample_file_id, item.part_key) for item in body.items]
    )
    return await get_acquisition_metadata(
        targets, user, sample_batch_id=body.sample_batch_id
    )


@acquisition_metadata_router.patch("")
@api_route()
async def write_acquisition_metadata_bulk_route(
    body: AcquisitionMetadataBulkChange,
    user: User = Depends(current_active_user),
):
    """
    Set and unset fields on several files and parts, all of them or none.
    403 unless the caller is an editor of every file's instrument workspace;
    422 for a key the registry does not have or a value its field does not
    take.
    """
    return await write_acquisition_metadata(
        [item.model_dump() for item in body.items], user
    )


@acquisition_metadata_router.get("/{sample_file_id}")
@api_route()
async def get_acquisition_metadata_route(
    sample_file_id: str,
    query_params: GetAcquisitionMetadataQueryParams = Depends(),
    user: User = Depends(current_active_user),
):
    """
    Read the acquisition metadata of one file, or of one part of it
    (``part_key``). 403 if the caller may not read the file.
    """
    result = await get_acquisition_metadata(
        [(sample_file_id, query_params.part_key)], user
    )
    return {"message": result["message"], "data": result["data"][0]}


@acquisition_metadata_router.patch("/{sample_file_id}")
@api_route()
async def write_acquisition_metadata_route(
    sample_file_id: str,
    body: AcquisitionMetadataChange,
    user: User = Depends(current_active_user),
):
    """
    Set and unset fields on one file, or on one part of it. A value is
    checked against its registry field's type; null clears an inherited
    value; an unset field inherits again. 403 unless the caller is an editor
    of the file's instrument workspace.
    """
    result = await write_acquisition_metadata(
        [{"sample_file_id": sample_file_id, **body.model_dump()}], user
    )
    return {"message": result["message"], "data": result["data"][0]}
