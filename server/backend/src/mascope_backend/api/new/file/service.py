import asyncio
import datetime
import os
import shutil
import tempfile
import zipfile

from sqlalchemy import String, any_, bindparam, select
from sqlalchemy.dialects.postgresql import ARRAY

from mascope_backend import vocabulary
from mascope_backend.api.controllers.sample.files.sample_files_controller import (
    stored_data_file,
)
from mascope_backend.api.lib.api_features import api_controller_background_task
from mascope_backend.api.lib.disk_floor import disk_shortfall
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
    raise_api_warning,
)
from mascope_backend.api.new.temp.storage import user_temp_path
from mascope_backend.db import SampleFile, SampleItem, async_session
from mascope_backend.runtime import runtime
from mascope_thermo.backend import open_backend
from mascope_thermo.mzml import CvParam, InstrumentConfiguration, write_mzml
from mascope_thermo.thermo import NoScansFoundError


#: How many file names a download's notification lists, of the files found and
#: of those missing each; the counts give the rest. A batch of thousands of
#: files would otherwise send every name in the payload and the message.
MAX_LISTED_FILES = 10


def _listed(names: list[str]) -> str:
    """
    Names for a message: the first :data:`MAX_LISTED_FILES`, then how many
    more.

    :param names: The names, in order.
    :return: ``"a, b and 3 more"``.
    """
    listed = ", ".join(names[:MAX_LISTED_FILES])
    if len(names) > MAX_LISTED_FILES:
        listed += f" and {len(names) - MAX_LISTED_FILES} more"
    return listed


def _members_size(members: list[tuple[str, str]]) -> int:
    """
    The bytes a zip of ``members`` may take: their sizes on disk, summed.

    Raw files barely compress, so the sum is the bound. A member that cannot
    be read here counts 0; the zip fails on it all the same.

    :param members: ``(path, name in the zip)`` of each file.
    :return: The sum of their sizes.
    """
    size = 0
    for from_path, _arcname in members:
        try:
            size += os.path.getsize(from_path)
        except OSError:
            continue
    return size


def _zip_files(zipfile_path: str, members: list[tuple[str, str]]) -> None:
    """
    Write files into a new zip, each under the name it is given.

    :param zipfile_path: Path of the zip to write.
    :param members: ``(path, name in the zip)`` of each file.
    """
    with zipfile.ZipFile(zipfile_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for from_path, arcname in members:
            archive.write(from_path, arcname)


async def batch_sample_file_ids(sample_batch_id: str) -> list[str]:
    """
    The sample files behind a batch's samples, each once.

    Samples cut from one file share it, and the file is downloaded once.

    :param sample_batch_id: The batch.
    :return: The ids of the batch's sample files, in id order; empty for a
        batch with no samples, or one that does not exist.
    """
    async with async_session() as session:
        return list(
            (
                await session.execute(
                    select(SampleItem.sample_file_id)
                    .distinct()
                    .where(SampleItem.sample_batch_id == sample_batch_id)
                    .order_by(SampleItem.sample_file_id)
                )
            )
            .scalars()
            .all()
        )


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def download_files(
    sample_file_ids: list[str],
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """
    Downloads sample files by their unique IDs and prepares them for client download.

    Steps:
    1. Fetch all sample files from the database using the provided IDs
    2. For multiple files, write the files found into one zip in the user's
       temp directory, named by ``download`` in the notification, unless it
       would leave less than ``[backend] tus_min_free_disk_gb`` free there:
       then nothing is written, and the task ends in an error
    3. For a single file, check that the filestore keeps it, and name it by
       ``source_download``, its sample file id: the web app fetches it from
       ``GET /api/sample/files/{id}/raw``, and nothing is copied
    4. Return information about found and not found files: at most
       :data:`MAX_LISTED_FILES` names of each, and how many there are

    :param sample_file_ids: List of IDs of the sample files to download
    :type sample_file_ids: list[str]
    :param independent_transaction: Flag to indicate if the operation should be treated as an independent transaction
    :type independent_transaction: bool, optional
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Optional identifier for the processing task
    :type process_id: str | None, optional
    :param parent_id: Optional identifier of the parent task
    :type parent_id: str | None, optional
    :raises ApiException: If no downloadable files are found, or (507) if
        the zip would take the temp store below its free-space floor
    :return: A dictionary with information about found and not found files
    :rtype: dict
    """
    async with async_session() as session:
        # Step 1: Fetch sample file by ID. The ids are bound as one array:
        # IN (...) takes a parameter per id, and the driver refuses a query
        # of more than 32767, which a large batch's files reach.
        sample_files = (
            (
                await session.execute(
                    select(SampleFile).where(
                        SampleFile.sample_file_id
                        == any_(
                            bindparam(
                                "sample_file_ids", sample_file_ids, type_=ARRAY(String)
                            )
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        if not sample_files:
            raise NotFoundException("No sample files found with the provided IDs")
    not_found = []
    found = []
    download = None
    source = None
    if len(sample_files) > 1:
        # The raw files are written straight into the zip, from where they are
        # stored: a folder of copies beside it would take their size twice.
        # Each is looked up as the single file below and
        # GET /api/sample/files/{id}/raw look theirs up, so a name that is not
        # one path segment, or that leads out of the filestore, is not found
        # here either. The member keeps the data file's extension, .raw or .h5.
        members: list[tuple[str, str]] = []
        for sample_file in sample_files:
            from_path = await asyncio.to_thread(stored_data_file, sample_file.filename)
            if from_path is not None:
                extension = os.path.splitext(from_path)[1]
                members.append((from_path, f"{sample_file.filename}{extension}"))
                found.append(sample_file.filename)
            else:
                not_found.append(sample_file.filename)
        if members:
            temp_dir = os.path.dirname(user_temp_path(user_id, "sample_files"))
            # The temp store also holds the uploads in flight, so a zip is
            # held to the floor the uploads keep free (api/lib/disk_floor.py).
            needed = await asyncio.to_thread(_members_size, members)
            shortfall = await asyncio.to_thread(disk_shortfall, temp_dir, needed)
            if shortfall is not None:
                runtime.logger.warning(
                    shortfall.log_line(
                        f"download of {len(members)} raw files", temp_dir
                    )
                )
                raise ApiException(
                    shortfall.message("download"), shortfall.details(), 507
                )
            # The zip's name is made unique, not only stamped: two downloads
            # started within one second would otherwise write into one file.
            datetime_stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
            fd, zipfile_path = tempfile.mkstemp(
                prefix=f"sample_files_{datetime_stamp}_",
                suffix=".zip",
                dir=temp_dir,
            )
            os.close(fd)
            try:
                await asyncio.to_thread(_zip_files, zipfile_path, members)
            except BaseException:
                os.remove(zipfile_path)
                raise
            download = os.path.basename(zipfile_path)
    else:
        # One file is not copied: the web app fetches it from where it is
        # stored, through GET /api/sample/files/{id}/raw, which checks the
        # caller's access again. A copy would take the file's size a second
        # time, and keep the user waiting for it before the download starts.
        sample_file = sample_files[0]
        if await asyncio.to_thread(stored_data_file, sample_file.filename):
            source = sample_file.sample_file_id
            found.append(sample_file.filename)
        else:
            not_found.append(sample_file.filename)

    files_found = (
        f"retrieved {len(found)} file{'s' if len(found) > 1 else ''}" if found else None
    )
    files_not_found = (
        f"skipped {len(not_found)} file{'s' if len(not_found) > 1 else ''} which could not be found: {_listed(not_found)}"
        if not_found
        else None
    )
    message = "File download: " + " and ".join(
        [m for m in [files_found, files_not_found] if m]
    )
    # The names of at most MAX_LISTED_FILES files of each, and the counts:
    # the web app reads only `download` and `source_download`.
    listing = {
        "found": found[:MAX_LISTED_FILES],
        "not_found": not_found[:MAX_LISTED_FILES],
        "found_count": len(found),
        "not_found_count": len(not_found),
    }

    if not_found:
        # raise_api_warning logs the message itself
        raise_api_warning(message, {"data": {"download": download, **listing}})
    else:
        runtime.logger.info(message)
        return {
            "message": message,
            "data": listing,
            "_notification_data": {
                "download": download,
                "source_download": source,
            },
        }


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def export_mzml(
    sample_file_ids: list[str],
    sample_item_ids: list[str],
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """
    Writes sample files, and the time windows of samples, as mzML for download.

    A sample file is written whole, as ``<filename>.mzML``. A sample is its
    file's scans of the sample's polarity between its ``t0`` and ``t1``, the
    scans the sample reads, as ``<filename>.<sample id>.mzML``
    (:func:`mascope_thermo.mzml.write_mzml`). One result is offered as the file
    itself, more than one as a zip. Only a Thermo raw file can be written: a
    TOF file, or a file whose raw data is not in the filestore, is skipped, and
    so is a sample whose window holds no scan. The instrument a file names is
    written in the terms of :mod:`mascope_backend.vocabulary`, the batch
    spreadsheet's, not in the reader's own (:func:`_instrument_configuration`).

    :param sample_file_ids: The sample files to write whole.
    :param sample_item_ids: The samples to write the windows of.
    :param independent_transaction: Flag to indicate if the operation should be treated as an independent transaction
    :param user_id: Current user triggered operation (for user notifications)
    :param process_id: Optional identifier for the processing task
    :param parent_id: Optional identifier of the parent task
    :raises NotFoundException: If none of the ids is found
    :return: A dictionary with the names written and the ones skipped
    :rtype: dict
    """
    async with async_session() as session:
        sample_files = (
            (
                await session.execute(
                    select(SampleFile.filename).where(
                        SampleFile.sample_file_id.in_(sample_file_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
        samples = (
            await session.execute(
                select(
                    SampleItem.sample_item_id,
                    SampleFile.filename,
                    SampleItem.polarity,
                    SampleItem.t0,
                    SampleItem.t1,
                )
                .join(
                    SampleFile, SampleFile.sample_file_id == SampleItem.sample_file_id
                )
                .where(SampleItem.sample_item_id.in_(sample_item_ids))
            )
        ).all()
    if not sample_files and not samples:
        raise NotFoundException("No sample files or samples found with the given IDs")

    # (name of the mzML, sample file, polarity, t0, t1)
    jobs = [
        (f"{filename}.mzML", filename, None, None, None) for filename in sample_files
    ]
    jobs += [
        (
            f"{sample.filename}.{sample.sample_item_id}.mzML",
            sample.filename,
            sample.polarity,
            sample.t0,
            sample.t1,
        )
        for sample in samples
    ]

    # One file is written where it is downloaded from; more are written into
    # a folder of their own, which is zipped and removed. The folder's name is
    # made unique, not only stamped: two exports started within one second
    # run side by side and would otherwise share it, and its zip.
    single = len(jobs) == 1
    out_dir = None
    if not single:
        datetime_stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        out_dir = tempfile.mkdtemp(
            prefix=f"mzml_{datetime_stamp}_",
            dir=os.path.dirname(user_temp_path(user_id, "mzml")),
        )
        dirname = os.path.basename(out_dir)

    found: list[str] = []
    not_found: list[str] = []
    download = None
    try:
        for name, filename, polarity, t0, t1 in jobs:
            # Found as a download finds it: only a Thermo raw file the
            # filestore keeps, under a name that is one path segment.
            datafile_path = await asyncio.to_thread(stored_data_file, filename)
            if datafile_path is None or os.path.splitext(datafile_path)[1] != ".raw":
                not_found.append(name)
                continue
            try:
                instrument = await asyncio.to_thread(
                    _instrument_configuration, datafile_path
                )
                await asyncio.to_thread(
                    write_mzml,
                    datafile_path,
                    user_temp_path(user_id, name)
                    if single
                    else os.path.join(out_dir, name),
                    polarity=polarity,
                    t_min=t0,
                    t_max=t1,
                    instrument=instrument,
                )
            except NoScansFoundError:
                not_found.append(name)
                continue
            found.append(name)

        if found:
            if single:
                download = found[0]
            else:
                download = f"{dirname}.zip"
                await asyncio.to_thread(
                    shutil.make_archive,
                    user_temp_path(user_id, dirname),
                    "zip",
                    out_dir,
                )
    finally:
        if out_dir is not None:
            shutil.rmtree(out_dir, ignore_errors=True)

    files_found = (
        f"wrote {len(found)} file{'s' if len(found) > 1 else ''}" if found else None
    )
    files_not_found = (
        f"skipped {len(not_found)} which could not be written as mzML: {', '.join(not_found)}"
        if not_found
        else None
    )
    message = "mzML export: " + " and ".join(
        [m for m in [files_found, files_not_found] if m]
    )

    if not_found:
        # raise_api_warning logs the message itself
        raise_api_warning(
            message,
            {
                "data": {
                    "download": download,
                    "found": found,
                    "not_found": not_found,
                }
            },
        )
    runtime.logger.info(message)
    return {
        "message": message,
        "data": {"found": found, "not_found": not_found},
        "_notification_data": {"download": download},
    }


def _instrument_configuration(datafile_path: str) -> InstrumentConfiguration:
    """
    The instrument an Orbitrap raw file names, as its mzML writes it.

    The model is the vocabulary's term for the model the raw file names, as
    the batch spreadsheet's is, or the ontology's Thermo parent term for a
    model the vocabulary does not know; source, analyser and detector are the
    vocabulary's terms for an Orbitrap.

    :param datafile_path: The Orbitrap raw file.
    :return: Its instrument configuration.
    :rtype: InstrumentConfiguration
    """
    with open_backend(datafile_path) as backend:
        model = backend.instrument_details().get("Model")
    model_term = (
        vocabulary.instrument_model_term(model) or vocabulary.THERMO_INSTRUMENT_MODEL
    )

    def param(term: vocabulary.CvTerm | None) -> CvParam | None:
        return CvParam(term.accession, term.name) if term else None

    return InstrumentConfiguration(
        model=param(model_term),
        source=param(vocabulary.source_term("orbi")),
        analyser=param(vocabulary.analyser_term("orbi")),
        detector=param(vocabulary.detector_term("orbi")),
    )
