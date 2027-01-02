"""
Sample batch export service for generating batch scope Excel spreadsheets, csv files, etc.

The spreadsheet carries what it takes to trace it back: the ids of the dataset,
batch and target collections it was built from, the ids of the records behind
every row, the acquisition context of each sample, and the provenance block of
the build that wrote it (``mascope_backend.provenance``). Each sample's
instrument model, ion source, mass analyser, detector and polarity are also
given as PSI-MS terms (``mascope_backend.vocabulary``), so that another tool
can read what a sample was measured on. Additions append - a sheet, a column
or a row - so a reader written against an earlier export keeps finding what
it found there, where it found it.
"""

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import IO, Any

import pandas as pd
from sqlalchemy import select

import mascope_file.io as m_io
import mascope_signal.metadata as m_metadata
from mascope_backend import vocabulary
from mascope_backend.api.controllers.calibration.calibration_controller import (
    is_unfitted_record,
)
from mascope_backend.api.controllers.dataset.dataset_controller import get_dataset
from mascope_backend.api.controllers.match.targets.batch.match_targets_batch_controller import (
    get_batch_data,
)
from mascope_backend.api.controllers.sample.batches.export.util import (
    auto_adjust_column_width,
    type_formulas_as_text,
)
from mascope_backend.api.lib.api_features import api_controller_background_task
from mascope_backend.api.new.instruments.registry import (
    ionized_by_ptr,
    model_in_props,
)
from mascope_backend.api.new.match.records.collection.service import (
    get_match_collection_records,
)
from mascope_backend.api.new.peak_assignments.schemas import ScopeVerificationRecord
from mascope_backend.api.new.peak_assignments.verification import (
    get_scope_verifications,
)
from mascope_backend.api.new.temp.storage import download_name, user_temp_path
from mascope_backend.db import Instrument, IonizationMode, SampleFile, async_session
from mascope_backend.provenance import build_provenance, flatten_provenance
from mascope_backend.runtime import runtime
from mascope_file.name import get_sample_file_type


@dataclass(frozen=True)
class BatchSheets:
    """
    The sheets of a batch's spreadsheet, built and not yet written.

    Built apart from the writing so that a batch's sheets read the same
    wherever they are written: the export writes them to a download, and a
    dataset's deposit package (``mascope_backend.deposit``) into its archive.
    """

    sample_batch_name: str
    batch_info: pd.DataFrame
    samples: pd.DataFrame
    compounds: pd.DataFrame
    ions: pd.DataFrame
    provenance: pd.DataFrame
    verifications: pd.DataFrame


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def sample_batch_export_spreadsheet(
    sample_batch_id: str,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
):
    """
    Export batch data and match information to multi-sheet Excel spreadsheet.

    :param sample_batch_id: ID of the sample batch to export.
    :type sample_batch_id: str
    :param independent_transaction: Flag for independent transaction handling, defaults to False.
    :type independent_transaction: bool, optional
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking this background task, defaults to None.
    :type process_id: str, optional
    :param parent_id: Parent process ID if this is a subtask, defaults to None.
    :type parent_id: str, optional
    :return: Dictionary with success message, filename, and download info.
    :rtype: dict
    """
    sheets = await build_batch_sheets(sample_batch_id)
    sample_batch_name = sheets.sample_batch_name

    # --- Generate Excel file ---
    dt_str = datetime.now().isoformat().replace("-", "").replace(":", "").split(".")[0]
    file = download_name(dt_str, sample_batch_name, extension="xlsx")
    filepath = user_temp_path(user_id, file)

    runtime.logger.info(f"Writing spreadsheet to file {file}")

    # Offload blocking I/O to thread pool
    await asyncio.to_thread(write_batch_workbook, filepath, sheets)

    message = f"Spreadsheet for sample batch '{sample_batch_name}' was exported to file '{file}'."
    runtime.logger.info(message)

    return {
        "message": message,
        "data": {"file": file},
        "_notification_data": {
            "sample_batch_id": sample_batch_id,
            "download": file,
        },
    }


async def build_batch_sheets(sample_batch_id: str) -> BatchSheets:
    """
    Build the sheets of a batch's spreadsheet.

    Reads through its own sessions, as every controller it calls does, so it
    needs a configured engine and nothing else: no request and no user.

    :param sample_batch_id: ID of the sample batch to export.
    :type sample_batch_id: str
    :return: The sheets, in the order the workbook holds them.
    :rtype: BatchSheets
    """
    # --- Fetch batch data ---
    batch_data_result = await get_batch_data(sample_batch_id)
    data = batch_data_result["data"]
    sample_batch = data["sample_batch"]
    sample_batch_name = sample_batch["sample_batch_name"]

    runtime.logger.info(f"Exporting spreadsheet for batch '{sample_batch_name}'")

    # --- Fetch dataset and target collections ---
    dataset_id = sample_batch.get("dataset_id")
    dataset = (await get_dataset(dataset_id)).get("data") if dataset_id else None

    collections = (
        await get_match_collection_records(sample_batch_id=sample_batch_id)
    ).get("data", [])
    collection_names = [col["target_collection_name"] for col in collections]
    collections_str = ", ".join(collection_names) if collection_names else "none"
    collection_ids = [col["target_collection_id"] for col in collections]

    ionization_modes = await _ionization_mode_names(
        {sample.get("ionization_mode_id") for sample in data["samples"]}
    )
    measured_files = {
        sample["sample_file_id"]: (sample["filename"], sample.get("instrument_type"))
        for sample in data["samples"]
        if sample.get("sample_file_id")
    }
    instrument_models = await instrument_models_of(measured_files)
    ptr_files = await ptr_files_of(measured_files)

    # --- Prepare lookup dictionaries ---
    samples_lookup = {sample["sample_item_id"]: sample for sample in data["samples"]}
    compound_info_lookup = {}
    for compound in data["compounds"]:
        target_id = compound.get("target_compound_id")
        if target_id and target_id not in compound_info_lookup:
            compound_info_lookup[target_id] = {
                "target_compound_name": compound.get("target_compound_name"),
                "target_compound_formula": compound.get("target_compound_formula"),
            }

    # --- Prepare DataFrames for each sheet ---

    # Batch info sheet
    batch_info_data = [
        ["Name", sample_batch_name],
        ["Description", sample_batch["sample_batch_description"]],
        ["Type", sample_batch["sample_batch_type"]],
        ["Polarity", sample_batch["polarity"]],
        ["Dataset", dataset.get("dataset_name") if dataset else None],
        [""],
        ["Target collections", collections_str],
        [""],
        ["Total Samples", batch_data_result["result"]["samples"]],
        ["Total Compounds", batch_data_result["result"]["compounds"]],
        ["Total Ions", batch_data_result["result"]["ions"]],
        ["Total Isotopes", batch_data_result["result"]["isotopes"]],
        [""],
        ["Dataset ID", dataset_id],
        ["Sample batch ID", sample_batch_id],
        ["Target collection IDs", ", ".join(collection_ids) or "none"],
        [""],
        ["Instruments", _distinct(data["samples"], "instrument")],
        ["Method files", _distinct(data["samples"], "method_file")],
        [""],
        *_dataset_metadata_rows(dataset),
    ]
    batch_info_df = pd.DataFrame(batch_info_data)

    # Samples sheet
    samples_data = []
    for sample in data["samples"]:
        match = sample.get("match", {})
        mz_min, mz_max = _mz_range(sample.get("range"))
        calibration, verified, error_ppm = _calibration_summary(
            sample.get("mz_calibration")
        )
        samples_data.append(
            {
                "Sample name": sample.get("sample_item_name"),
                "Filename": sample.get("filename"),
                "Datetime": sample.get("datetime"),
                "Sample type": sample.get("sample_item_type"),
                "TIC": sample.get("tic"),
                "Filter ID": sample.get("filter_id"),
                "Total peak intensity (cps)": (
                    match.get("sample_peak_intensity_sum") if match else None
                ),
                "Match score": match.get("match_score") if match else None,
                "Sample item ID": sample.get("sample_item_id"),
                "Sample file ID": sample.get("sample_file_id"),
                "Datetime UTC": _naive_utc(sample.get("datetime_utc")),
                "Instrument": sample.get("instrument"),
                "Instrument type": sample.get("instrument_type"),
                "Method file": sample.get("method_file"),
                "Polarity": sample.get("polarity"),
                "m/z range min": mz_min,
                "m/z range max": mz_max,
                "Ionization mode": ionization_modes.get(
                    sample.get("ionization_mode_id")
                ),
                "Ionization mode ID": sample.get("ionization_mode_id"),
                "Instrument function ID": sample.get("instrument_function_id"),
                "m/z calibration": calibration,
                "m/z calibration verified": verified,
                "m/z calibration error (ppm)": error_ppm,
                # What the instrument's control program said of the file, by
                # identifier, and the file's hash as it was uploaded. Empty
                # for a file that came with no acquisition record.
                "Acquisition ID": sample.get("acquisition_id"),
                "Step ID": sample.get("step_id"),
                "Sequence run ID": sample.get("sequence_run_id"),
                "Agent ID": sample.get("agent_id"),
                "File SHA-256": sample.get("sha256"),
                # The same acquisition context in PSI-MS terms. Empty where
                # the vocabulary has no term for what is recorded.
                **_vocabulary_columns(
                    instrument_models.get(sample.get("sample_file_id")),
                    sample.get("instrument_type"),
                    sample.get("polarity"),
                    ptr=sample.get("sample_file_id") in ptr_files,
                ),
            }
        )
    samples_df = pd.DataFrame(samples_data)

    # Match compounds sheet
    compounds_data = []
    for compound in data["compounds"]:
        sample_id = compound.get("sample_item_id")
        sample = samples_lookup.get(sample_id, {})
        compounds_data.append(
            {
                "Sample name": sample.get("sample_item_name"),
                "Filename": sample.get("filename"),
                "Sample type": sample.get("sample_item_type"),
                "Compound name": compound.get("target_compound_name"),
                "Compound formula": compound.get("target_compound_formula"),
                "Total peak intensity (cps)": compound.get("sample_peak_intensity_sum"),
                "Match score": compound.get("match_score"),
                "Sample item ID": sample_id,
                "Target compound ID": compound.get("target_compound_id"),
                "CAS number": compound.get("cas_number"),
                "InChIKey": compound.get("inchikey"),
            }
        )
    compounds_df = pd.DataFrame(compounds_data) if compounds_data else pd.DataFrame()

    # Match ions sheet
    ions_data = []
    for ion in data["ions"]:
        sample_id = ion.get("sample_item_id")
        sample = samples_lookup.get(sample_id, {})

        target_compound_id = ion.get("target_compound_id")
        compound_info = compound_info_lookup.get(target_compound_id, {})

        ions_data.append(
            {
                "Sample name": sample.get("sample_item_name"),
                "Filename": sample.get("filename"),
                "Sample type": sample.get("sample_item_type"),
                "Compound name": compound_info.get("target_compound_name"),
                "Compound formula": compound_info.get("target_compound_formula"),
                "Ionization mechanism": ion.get("ionization_mechanism"),
                "Ion formula": ion.get("target_ion_formula"),
                "Total peak intensity (cps)": ion.get("sample_peak_intensity_sum"),
                "Match score": ion.get("match_score"),
                "Sample item ID": sample_id,
                "Target compound ID": target_compound_id,
                "Target ion ID": ion.get("target_ion_id"),
            }
        )
    ions_df = pd.DataFrame(ions_data) if ions_data else pd.DataFrame()

    # Provenance sheet: the block of the build writing this file, flattened
    provenance = build_provenance(
        inputs={
            "dataset_id": dataset_id,
            "sample_batch_id": sample_batch_id,
            "target_collection_ids": collection_ids,
        }
    )
    provenance_df = pd.DataFrame(flatten_provenance(provenance))

    verifications_df = _verifications_sheet(
        await get_scope_verifications(sample_batch_id=sample_batch_id)
    )

    return BatchSheets(
        sample_batch_name=sample_batch_name,
        batch_info=batch_info_df,
        samples=samples_df,
        compounds=compounds_df,
        ions=ions_df,
        provenance=provenance_df,
        verifications=verifications_df,
    )


def write_batch_workbook(target: str | IO[bytes], sheets: BatchSheets) -> None:
    """
    Write a batch's sheets as an Excel workbook, columns sized to fit.

    A sheet of matches is left out when the batch has none. Blocking; run it
    in a thread.

    Every cell is a value, and a text that begins with ``=`` is stored as
    text (:func:`type_formulas_as_text`), so a spreadsheet program never runs
    a typed name as a formula.

    :param target: The file's path, or a binary stream to write it to.
    :param sheets: The sheets, from :func:`build_batch_sheets`.
    """
    with pd.ExcelWriter(target, engine="openpyxl") as writer:
        sheets.batch_info.to_excel(
            writer, sheet_name="Batch", index=False, header=False
        )
        sheets.samples.to_excel(writer, sheet_name="Samples", index=False)

        if not sheets.compounds.empty:
            sheets.compounds.to_excel(writer, sheet_name="Match compounds", index=False)
        if not sheets.ions.empty:
            sheets.ions.to_excel(writer, sheet_name="Match ions", index=False)
        if not sheets.verifications.empty:
            sheets.verifications.to_excel(
                writer, sheet_name="Verifications", index=False
            )
        sheets.provenance.to_excel(
            writer, sheet_name="Provenance", index=False, header=False
        )

        for worksheet in writer.sheets.values():
            # Every cell is a value: a name that begins with = is text.
            type_formulas_as_text(worksheet)
            auto_adjust_column_width(worksheet)


def _verifications_sheet(rows: list[dict]) -> pd.DataFrame:
    """
    The batch's current verdicts, one row per judged peak, for the
    Verifications sheet.

    The rows and columns of ``GET /api/peak-assignments/batch/{id}/verifications``
    and the SDK's ``peak_assignments.verifications_for_batch``, under the API's
    field names, so the sheet and the frame read alike. Excel stores no zone and
    no nested value, so the times are naive UTC and ``context`` is its JSON.

    :param rows: The rows, from ``get_scope_verifications``.
    :return: The sheet; empty when nothing in the batch was judged.
    """
    if not rows:
        return pd.DataFrame()
    columns = list(ScopeVerificationRecord.model_fields)
    return pd.DataFrame(
        [
            {
                column: (
                    json.dumps(row.get(column), sort_keys=True)
                    if column == "context" and row.get(column) is not None
                    else _naive_utc(row.get(column))
                )
                for column in columns
            }
            for row in rows
        ],
        columns=columns,
    )


async def _ionization_mode_names(mode_ids: set[str | None]) -> dict[str, str]:
    """
    The names of the ionization modes the samples were processed with.

    :param mode_ids: Ionization mode ids, None for a sample without one.
    :return: Name by id, for the modes that still exist.
    :rtype: dict[str, str]
    """
    mode_ids = {mode_id for mode_id in mode_ids if mode_id}
    if not mode_ids:
        return {}
    async with async_session() as session:
        rows = await session.execute(
            select(
                IonizationMode.ionization_mode_id, IonizationMode.ionization_mode_name
            ).where(IonizationMode.ionization_mode_id.in_(mode_ids))
        )
        return dict(rows.all())


async def instrument_models_of(
    files: dict[str, tuple[str, str | None]],
) -> dict[str, str | None]:
    """
    The instrument model of each sample file, by sample file id.

    Each file states its own model, taken from the first of these that names
    one:

    1. its props: ``instrument_model``, written at conversion from what the
       reader reported, else the axis fingerprint's
       ``source.instrument_model``;
    2. for an Orbitrap file, its kept raw file's header, which opens in about
       a millisecond;
    3. its ``Instrument`` row, which still has a model when the raw file and
       the props are gone.

    The row comes last because it holds one model per instrument name, the
    one the last registered file reported: an instrument that kept its name
    across a hardware change, or an older file registered after newer ones,
    would give every file of the name the same model. A TOF's raw file is not
    opened: what it says of its model, an IoniTOF file's is in the props, and a
    TofDaq file names none.

    :param files: The sample files, by id: their name and their instrument
        class (``"orbi"`` or ``"tof"``).
    :return: The model by sample file id, None where nothing names one. An
        export is not refused for one file.
    :rtype: dict[str, str | None]
    """
    if not files:
        return {}

    def own_models() -> dict[str, str]:
        found = {}
        for file_id, (filename, instrument_type) in files.items():
            model = model_in_props(_props(filename))
            if not model and instrument_type == "orbi":
                model = _instrument_model(filename)
            if model:
                found[file_id] = model
        return found

    own = await asyncio.to_thread(own_models)
    unnamed = [file_id for file_id in files if file_id not in own]
    recorded = {}
    if unnamed:
        async with async_session() as session:
            rows = await session.execute(
                select(SampleFile.sample_file_id, Instrument.model)
                .join(Instrument, Instrument.instrument_id == SampleFile.instrument_id)
                .where(SampleFile.sample_file_id.in_(unnamed))
            )
            recorded = {file_id: model for file_id, model in rows.all() if model}
    return {file_id: own.get(file_id) or recorded.get(file_id) for file_id in files}


async def ptr_files_of(files: dict[str, tuple[str, str | None]]) -> set[str]:
    """
    The sample files whose ions were made by proton transfer reaction.

    :param files: The sample files, as :func:`instrument_models_of` takes them.
        Only a TOF's props are read: no Orbitrap is a PTR instrument.
    :return: Their ids.
    :rtype: set[str]
    """

    def read() -> set[str]:
        return {
            file_id
            for file_id, (filename, instrument_type) in files.items()
            if instrument_type == "tof" and ionized_by_ptr(_props(filename))
        }

    return await asyncio.to_thread(read)


def _props(filename: str) -> dict | None:
    """
    One sample file's props, or None when there are none to read.

    Blocking; run it in a thread.

    :param filename: The sample file's name.
    :rtype: dict | None
    """
    try:
        return m_io.read_props(filename)
    except Exception:  # noqa: BLE001 - a file without props falls through
        return None


def _instrument_model(filename: str) -> str | None:
    """
    The instrument model one Orbitrap sample file's raw file names.

    Blocking; run it in a thread.

    :param filename: The sample file's name.
    :return: The model, such as "Orbitrap Exploris 120"; None when the raw
        file is not kept or cannot be read.
    :rtype: str | None
    """
    try:
        if get_sample_file_type(filename) != "orbi_raw":
            return None
        details = m_metadata.metadata_factory(filename).instrument_details
    except Exception as error:  # noqa: BLE001 - one unreadable file costs its cell
        runtime.logger.warning(
            f"Could not read the instrument model of '{filename}': {error}"
        )
        return None
    return details.get("Model") or None


def _vocabulary_columns(
    model: str | None,
    instrument_type: str | None,
    polarity: str | None,
    *,
    ptr: bool = False,
) -> dict[str, str | None]:
    """
    A sample's acquisition context as PSI-MS terms, for the Samples sheet.

    Each term is written as its name and its accession, as a ``cvParam``
    carries it: the model too is its PSI-MS name, not the reader's spelling
    of it ("Orbitrap XL" reads "LTQ Orbitrap XL"). A value the vocabulary
    cannot map, such as a family name, leaves both cells empty.

    :param model: The instrument model of the sample's file, as
        ``instrument_models_of`` gives it, None if unknown.
    :param instrument_type: ``"orbi"`` or ``"tof"``.
    :param polarity: The sample's polarity, ``"+"`` or ``"-"``.
    :param ptr: Whether its file is one of :func:`ptr_files_of`.
    :return: The columns, in their order.
    :rtype: dict[str, str | None]
    """
    model_term = vocabulary.instrument_model_term(model)
    source = vocabulary.source_term(instrument_type, ptr=ptr)
    analyser = vocabulary.analyser_term(instrument_type)
    detector = vocabulary.detector_term(instrument_type)
    polarities = vocabulary.polarity_terms(polarity)
    return {
        "Instrument model": model_term.name if model_term else None,
        "Instrument model accession": model_term.accession if model_term else None,
        "Ion source": source.name if source else None,
        "Ion source accession": source.accession if source else None,
        "Mass analyser": analyser.name if analyser else None,
        "Mass analyser accession": analyser.accession if analyser else None,
        "Detector": detector.name if detector else None,
        "Detector accession": detector.accession if detector else None,
        "Scan polarity": "; ".join(term.name for term in polarities) or None,
        "Scan polarity accession": (
            "; ".join(term.accession for term in polarities) or None
        ),
    }


def _dataset_metadata_rows(dataset: dict | None) -> list[list]:
    """
    The dataset's descriptive metadata as Batch sheet rows.

    Every row is written whether or not the dataset has the field, empty when
    it does not, so the sheet's shape does not depend on what a user filled
    in. A list renders its entries joined with ``"; "``, an entry's own parts
    with ``", "`` - so an affiliation or keyword with a comma in it stays
    readable.

    :param dataset: The dataset as ``get_dataset`` reports it, None for a
        batch without one.
    :return: Label/value rows: License, Authors, Keywords, Related
        identifiers, Funding.
    :rtype: list[list]
    """
    dataset = dataset or {}

    def joined(entries: list | None, render) -> str | None:
        return "; ".join(render(entry) for entry in entries) if entries else None

    def author(entry: dict) -> str:
        text = entry["name"]
        if entry.get("orcid"):
            text += f" ({entry['orcid']})"
        if entry.get("affiliation"):
            text += f", {entry['affiliation']}"
        return text

    def related(entry: dict) -> str:
        return f"{entry['relation']}: {entry['identifier']}"

    def funding(entry: dict) -> str:
        if entry.get("award"):
            return f"{entry['funder']}, {entry['award']}"
        return entry["funder"]

    return [
        ["License", dataset.get("license")],
        ["Authors", joined(dataset.get("authors"), author)],
        ["Keywords", joined(dataset.get("keywords"), str)],
        ["Related identifiers", joined(dataset.get("related_identifiers"), related)],
        ["Funding", joined(dataset.get("funding"), funding)],
    ]


def _distinct(samples: list[dict], key: str) -> str:
    """
    Every distinct value of ``key`` across the samples, for the Batch sheet.

    A batch can span instruments and methods, so all of them are named rather
    than one standing for the rest; the Samples sheet says which is whose.

    :param samples: Sample dicts from ``get_batch_data``.
    :param key: The sample field to collect.
    :return: The values, sorted and comma-separated; "none" when no sample
        has one.
    :rtype: str
    """
    values = sorted({str(sample[key]) for sample in samples if sample.get(key)})
    return ", ".join(values) or "none"


def _naive_utc(value: Any) -> Any:
    """
    A timezone-aware datetime as naive UTC, which is all Excel can store.

    The column header names the zone; anything else passes through unchanged.
    """
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _mz_range(value: Any) -> tuple[Any, Any]:
    """
    The low and high end of a sample file's m/z range.

    :param value: ``sample_file.range``, stored as ``[low, high]``.
    :return: ``(low, high)``, or ``(None, None)`` when the file records none.
    """
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return value[0], value[-1]
    return None, None


def _calibration_summary(record: dict | None) -> tuple[str, bool | None, Any]:
    """
    What a sample file's m/z calibration record says about the file.

    The record's own verdict rather than the fit itself: the model and its
    parameters mean nothing outside Mascope, while whether a fit was applied,
    whether it cleared the quality bar, and how far off it left the axis are
    what a reader of the export needs to weigh the numbers.

    :param record: ``sample_file.mz_calibration``.
    :return: The status (``ok`` and ``poor`` were applied, ``failed`` was given
        up on, ``unfitted`` is the acquisition's own axis, ``none`` is no
        record at all), whether it is verified, and the mean post-fit m/z
        error in ppm - None where the record does not say.
    """
    if not record:
        return "none", None, None
    if is_unfitted_record(record):
        return "unfitted", None, None
    quality = record.get("quality") or {}
    return (
        record.get("status") or "unknown",
        record.get("verified"),
        quality.get("post_fit_mz_error_ppm"),
    )
