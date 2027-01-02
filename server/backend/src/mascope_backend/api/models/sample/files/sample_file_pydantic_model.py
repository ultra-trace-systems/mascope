import os
from datetime import datetime as dt
from typing import Annotated, Dict, List, Literal, Optional

from fastapi import UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, field_validator, model_validator

from mascope_backend.api.models.base_pydantic_model import (
    CommonValidators,
    QueryParamsModel,
    RequestBodyModel,
)
from mascope_backend.api.models.sample.files.config import ProcessingStatus
from mascope_file.name import resolve_instrument_type, validate_item_filename


# TODO_configuration Default sample file upload params
FILE_UPLOAD_EXTENSIONS = {".h5", ".raw"}
FILE_UPLOAD_SIZE_LIMIT = 2.5 * 1024**3  # 2.5 GB


class SampleFileBase(BaseModel):
    instrument_function_id: str | None = Field(
        None,
        description=(
            "ID of the instrument config used for processing this file. "
            "None values means the sample file is blank "
            "(has no peaks to compute the instrument function from)."
        ),
    )
    filename: str = Field(..., description="Name of the sample file")
    instrument: str = Field(..., description="Instrument associated with the file")
    method_file: str | None = Field(None, description="Instrument config name")
    datetime: dt = Field(
        ..., description="Datetime (local) of creation of the sample file"
    )
    datetime_utc: dt = Field(
        ..., description="Datetime (UTC) of creation of the sample file"
    )
    length: float = Field(..., description="Length of the sample file")
    range: list[float] = Field(..., description="m/z range of the sample file")
    mz_calibration: dict | None = Field(
        None, description="m/z calibration function parameters of the sample file"
    )
    polarity: str = Field(..., description="Polarities present in the sample file")

    @field_validator("polarity")
    @classmethod
    def validate_polarity(cls, v):
        if v not in ["+", "-", "+-", "-+"]:
            raise ValueError("Polarity must be '+', '-', '+-' or '-+'")
        return v


class SampleFileCreate(SampleFileBase):
    acquisition: dict | None = Field(
        None,
        description=(
            "The acquisition record the upload carried: what the program that "
            "ran the acquisition said of it (schema mascope-acquisition/1). "
            "The converter carries it through from the upload."
        ),
    )
    sha256: str | None = Field(
        None,
        pattern=r"^[0-9a-f]{64}$",
        description=(
            "SHA-256 of the uploaded file. The converter passes on what "
            "the upload route verified against the bytes it received; the "
            "value is stored as given."
        ),
    )
    uploaded_by_device_id: int | None = Field(
        None,
        description=(
            "The paired device the upload came from (the converter carries "
            "it through from the upload). None for web and pre-registry "
            "agent uploads. The uploading user is recorded server-side from "
            "the authenticated request, never from the body."
        ),
    )
    acquisition_timezone: str | None = Field(
        None,
        description=(
            "The IANA zone the upload reported, when it was a valid one: "
            "the agent's for the instrument PC, else the browser's for a "
            "web upload"
        ),
    )
    utc_offset_source: str | None = Field(
        None,
        description=(
            "What determined the UTC offset applied to datetime_utc: "
            "'file', 'agent', 'browser' (a web upload's browser, a weaker "
            "hint than the agent's zone) or 'guess'"
        ),
    )
    instrument_type: str | None = Field(
        None,
        description=(
            "The instrument class, 'orbi' or 'tof', decided by the reader that "
            "converted the file. Derived from the instrument name when absent, "
            "for a converter that predates the field."
        ),
    )
    source_filename: str | None = Field(
        None,
        description=(
            "The file's name on the uploading machine, before the server filed "
            "it under the instrument the agent reported"
        ),
    )
    vendor: str | None = Field(
        None,
        max_length=64,
        description=(
            "Who made the instrument, by the file's content. Read from the "
            "file's props when absent, for a converter that predates the "
            "field. Not a column of the file: it fills the instrument's own "
            "row."
        ),
    )
    instrument_model: str | None = Field(
        None,
        max_length=128,
        description=(
            "The instrument model the reader reported, None where the file "
            "names none. Not a column of the file: it fills the instrument's "
            "own row."
        ),
    )

    @model_validator(mode="after")
    def check_filename_names_instrument(self):
        """The name and the instrument are read apart, so they must agree.

        Access checks read ``instrument``; every data path is built from
        ``filename``. A name that is not one segment starting with
        ``<instrument>_`` would file the row under one instrument and point
        its data at another's folder.
        """
        validate_item_filename(self.filename, self.instrument)
        return self

    @model_validator(mode="after")
    def settle_instrument_type(self):
        """The class is recorded by the converter; an older one leaves it to the name."""
        if self.instrument_type is None:
            self.instrument_type = resolve_instrument_type(self.instrument, throw=False)
        if self.instrument_type not in ("orbi", "tof"):
            raise ValueError(
                "instrument_type must be 'orbi' or 'tof'. The converter records "
                "it from the reader; without it the instrument name has to say, "
                f"and '{self.instrument}' does not."
            )
        return self


class SampleFileUpdate(BaseModel):
    filename: str = Field(..., description="Name of the sample file")
    instrument: str = Field(..., description="Instrument associated with the file")
    method_file: Optional[str] = Field(
        None, description="The instrument config name associated with the file"
    )
    instrument_function_id: Optional[str] = Field(
        None, description="The ID of the instrument function associated with the file"
    )
    datetime: dt = Field(
        ..., description="Datetime (local) of creation of the sample file"
    )
    datetime_utc: dt = Field(
        ..., description="Datetime (UTC) of creation of the sample file"
    )
    length: float = Field(..., description="Length of the sample file")
    range: List[float] = Field(..., description="m/z range of the sample file")
    mz_calibration: Optional[Dict] = Field(
        None, description="m/z calibration function parameters of the sample file"
    )
    polarity: str = Field("", description="Polarities present in the sample file")


class SampleFilesUpload(BaseModel):
    """Model for validating multiple file uploads with size and extension checks."""

    files: list[UploadFile] = Field(..., description="List of files to upload")

    @field_validator("files")
    @classmethod
    def validate_files(cls, files: list[UploadFile]) -> list[UploadFile]:
        """
        Validate all uploading files for extension and size requirements.

        :param files: List of uploaded files to validate
        :type files: list[UploadFile]
        :return: Validated list of files
        :rtype: list[UploadFile]
        :raises RequestValidationError: If any file fails validation
        """
        if not files:
            raise RequestValidationError(
                [
                    {
                        "loc": ("files",),
                        "msg": "At least one file must be provided",
                        "type": "value_error.empty_list",
                    }
                ]
            )

        for i, file in enumerate(files):
            # Validate extension
            file_ext = os.path.splitext(file.filename or "")[1].lower()
            if file_ext not in FILE_UPLOAD_EXTENSIONS:
                raise RequestValidationError(
                    [
                        {
                            "loc": ("files", i),
                            "msg": f"Invalid file extension for {file.filename}. Allowed: {', '.join(FILE_UPLOAD_EXTENSIONS)}",
                            "type": "value_error.file_extension",
                        }
                    ]
                )

            # Validate size
            if (
                hasattr(file, "size")
                and file.size
                and file.size > FILE_UPLOAD_SIZE_LIMIT
            ):
                size_limit_gb = FILE_UPLOAD_SIZE_LIMIT / (1024**3)
                raise RequestValidationError(
                    [
                        {
                            "loc": ("files", i),
                            "msg": f"File {file.filename} exceeds size limit of {size_limit_gb:.1f} GB",
                            "type": "value_error.file_size",
                        }
                    ]
                )

        return files


# Columns `sort` accepts (see mascope_backend.api.lib.sorting).
SampleFileSortColumn = Literal[
    "sample_file_id",
    "instrument_function_id",
    "filename",
    "instrument",
    "method_file",
    "datetime",
    "datetime_utc",
    "length",
    "polarity",
    "uploaded_by_user_id",
    "uploaded_by_device_id",
    "acquisition_timezone",
    "utc_offset_source",
    "instrument_type",
    "source_filename",
    "processing_status",
    "processing_updated_utc",
    "sample_file_utc_created",
]


class GetSampleFilesQueryParams(QueryParamsModel):
    datetime_min: Optional[dt] = Field(
        None,
        description=(
            "Earliest acquisition time to list, inclusive. A time without an "
            "offset is read as UTC."
        ),
    )
    datetime_max: Optional[dt] = Field(
        None,
        description=(
            "Latest acquisition time to list, inclusive. A time without an "
            "offset is read as UTC."
        ),
    )
    instrument: Optional[str] = Field(None, description="Filter by instrument")
    filename: Optional[str] = Field(
        None, description="Filter by filename: only the file of exactly this name."
    )
    filename_contains: Optional[str] = Field(
        None,
        description=(
            "Search filenames: only files whose name contains this text, in "
            "any case. `%` and `_` match themselves."
        ),
    )
    source_filename: Optional[str] = Field(
        None,
        description=(
            "Filter by the name a file had on the machine that uploaded it, "
            "before any prefix the upload added."
        ),
    )
    registered_within: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Only files the server registered in the last this many seconds, "
            "by its own clock."
        ),
    )
    uploaded_by_me: bool = Field(
        False,
        description=(
            "Only files the asker uploaded: through the paired device behind "
            "its token, or by its account when it has none."
        ),
    )
    processing_status: list[ProcessingStatus] | None = Field(
        None,
        description=(
            "Filter by processing status: the stages auto-processing reached. "
            "Repeat the parameter for several."
        ),
    )
    sort: SampleFileSortColumn | None = Field(
        "datetime_utc",
        description="The column name by which you want to sort the results.",
    )
    order: Optional[str] = Field(
        "asc",
        description="Can either be 'asc' for ascending order or 'desc' for descending order.",
    )
    page: int | None = Field(
        None,
        description="The page number for pagination, optional. None for no pagination.",
    )
    limit: int | None = Field(
        None,
        description="The number of results per page, optional. None for no pagination.",
    )


class GetRecentSampleFilesQueryParams(GetSampleFilesQueryParams):
    days: int = Field(
        1, description="Number of days to look back from current datetime"
    )
    recent_by: Literal["acquisition", "processing"] = Field(
        "acquisition",
        description=(
            "What the look-back applies to: when a file was acquired, or when "
            "its processing status was last recorded."
        ),
    )


class GetSampleFilePeaksQueryParams(QueryParamsModel):
    areas: bool = Field(
        True,
        description="Include peak areas in the response. Represents the integrated area under the curve for each peak, reflecting the total intensity over time.",
    )
    heights: bool = Field(
        True,
        description="Include peak heights in the response. Represents the maximum intensity at the apex of each peak, showing the peak's highest intensity value.",
    )

    @model_validator(mode="after")
    def validate_peak_variables(self):
        if not self.areas and not self.heights:
            raise ValueError(
                "You need to request either peak areas, peak heights, or both. At least one of 'areas' or 'heights' must be set to True. "
            )
        return self


class GetSampleFilePeakTimeseriesBody(BaseModel):
    peak_mz: float
    peak_mz_tolerance_ppm: Optional[float] = 1


class GetSampleFilePeakNoiseBody(CommonValidators, RequestBodyModel):
    """
    Request body for computing peak noise.
    Uses shared polarity and time range validation from CommonValidators.
    """

    mzs: list[float] = Field(
        ..., description="List of peak m/z values to compute noise for"
    )
    t_min: float | None = Field(None, description="Start time (optional)")
    t_max: float | None = Field(None, description="End time (optional)")
    ppm: int | None = Field(1, description="ppm precision for binning, defaults to 1")
    polarity: Literal["+", "-"] | None = Field(
        None, description="Polarity of the scans, '+' or '-', optional"
    )


class GetSpectrumQueryParams(CommonValidators, QueryParamsModel):
    """
    Query parameters for spectrum data with special requirement that both time fields must be provided together.
    Inherits basic time range validation from CommonValidators and adds additional constraint.
    """

    t_min: Annotated[float, Field(ge=0)] | None = Field(
        None, description="Start of the time range"
    )
    t_max: Annotated[float, Field(gt=0)] | None = Field(
        None, description="End of the time range"
    )
    mz_min: Annotated[float, Field(ge=0)] | None = Field(
        None, description="Start of the m/z range"
    )
    mz_max: Annotated[float, Field(gt=0)] | None = Field(
        None, description="End of the m/z range"
    )

    @model_validator(mode="after")
    def validate_time_fields_required_together(self):
        """
        Additional validation: both t_min and t_max must be provided together.
        The basic t_max > t_min validation is inherited from CommonValidators.
        """
        t_min = getattr(self, "t_min", None)
        t_max = getattr(self, "t_max", None)

        # Specific model logic: both must be provided together
        if (t_min is None) != (t_max is None):  # XOR - exactly one is None
            raise ValueError("Both t_min and t_max must be provided together")

        return self

    @model_validator(mode="after")
    def validate_mz_range(self):
        """
        Validates m/z range with same logic as time range.
        """
        mz_min = getattr(self, "mz_min", None)
        mz_max = getattr(self, "mz_max", None)

        if (mz_min is None) != (mz_max is None):
            raise ValueError("Both mz_min and mz_max must be provided together")

        if mz_min is not None and mz_max is not None and mz_max <= mz_min:
            raise ValueError("mz_max must be greater than mz_min")

        return self


class GetSampleFileScansQueryParams(CommonValidators, QueryParamsModel):
    """
    Query parameters for a sample file's scan table: which scans to describe,
    and which entries of each. Polarity validation is inherited from
    CommonValidators. The ranges are validated here: both of their ends are
    included, so one that starts and ends on the same value is a range.
    """

    fields: list[str] | None = Field(
        None,
        description=(
            "Keep only these entries of every scan: statistics fields "
            "('ScanType') and trailer labels ('FT Resolution:'), spelled as "
            "the scans spell them. 'ScanNumber' is always kept. Repeat the "
            "parameter for several; every entry is returned when it is left out."
        ),
    )
    first_scan: Annotated[int, Field(ge=1)] | None = Field(
        None, description="Only the scans from this scan number on"
    )
    last_scan: Annotated[int, Field(ge=1)] | None = Field(
        None, description="Only the scans up to this scan number"
    )
    t_min: Annotated[float, Field(ge=0)] | None = Field(
        None, description="Only the scans starting at this time [s] or later"
    )
    # From 0, where a spectrum's range starts above it: a scan can be
    # recorded with a start time of 0, and t_max=0 is how those are found.
    t_max: Annotated[float, Field(ge=0)] | None = Field(
        None, description="Only the scans starting at this time [s] or earlier"
    )
    polarity: str | None = Field(
        None, description="Only the scans of this polarity, '+' or '-'"
    )

    @model_validator(mode="after")
    def validate_scan_range(self):
        """A scan range may hold one scan, but not end before it starts."""
        if (
            self.first_scan is not None
            and self.last_scan is not None
            and self.last_scan < self.first_scan
        ):
            raise ValueError("last_scan must not be less than first_scan")
        return self

    @model_validator(mode="after")
    def validate_time_range(self):
        """A time range may be one instant, but not end before it starts.

        Replaces the rule of the same name in CommonValidators, which refuses
        equal bounds. Here ``t_min=0&t_max=0`` asks for the scans recorded at
        0 s, and the reader answers it.
        """
        if (
            self.t_min is not None
            and self.t_max is not None
            and self.t_max < self.t_min
        ):
            raise ValueError("t_max must not be less than t_min")
        return self


class DeleteSampleFilesBody(RequestBodyModel):
    sample_file_ids: list[str] | None = Field(
        None, description="List of sample file IDs to delete", min_length=1
    )
    filenames: list[str] | None = Field(
        None, description="List of filenames to delete", min_length=1
    )

    @field_validator("sample_file_ids")
    @classmethod
    def validate_unique_ids(cls, v: list[str] | None) -> list[str] | None:
        """Validate that sample file IDs are unique."""
        if v is not None and len(set(v)) != len(v):
            raise ValueError("Sample file IDs must be unique")
        return v

    @field_validator("filenames")
    @classmethod
    def validate_unique_filenames(cls, v: list[str] | None) -> list[str] | None:
        """Validate that filenames are unique."""
        if v is not None and len(set(v)) != len(v):
            raise ValueError("Filenames must be unique")
        return v

    @field_validator("filenames")
    @classmethod
    def validate_stored_names(cls, v: list[str] | None) -> list[str] | None:
        """Each name is a stored name: one segment starting with an instrument.

        The route authorises on the instrument a name starts with and deletes
        that very name, so a name carrying a path could be authorised as one
        file and delete another.
        """
        for filename in v or []:
            validate_item_filename(filename)
        return v

    @model_validator(mode="after")
    def validate_exactly_one_field(self):
        """Validate that exactly one of sample_file_ids or filenames is provided."""
        has_ids = self.sample_file_ids is not None
        has_filenames = self.filenames is not None

        if not (has_ids or has_filenames):
            raise ValueError("Either sample_file_ids or filenames must be provided")
        if has_ids and has_filenames:
            raise ValueError("Cannot provide both sample_file_ids and filenames")

        return self


class BindSampleFilesBody(RequestBodyModel):
    sample_file_ids: list[str] = Field(
        ...,
        description="The files to bind, ones without samples",
        min_length=1,
        max_length=1000,
    )
    ionization_mode_ids: list[str] = Field(
        ...,
        description=(
            "The ionization modes chosen for them, at most one per polarity. "
            "Each file is bound to the one of each polarity it holds."
        ),
        min_length=1,
        max_length=2,
    )

    @field_validator("sample_file_ids", "ionization_mode_ids")
    @classmethod
    def validate_unique_ids(cls, v: list[str]) -> list[str]:
        """Validate that the IDs are unique."""
        if len(set(v)) != len(v):
            raise ValueError("IDs must be unique")
        return v


class ReprocessSampleFilesBody(RequestBodyModel):
    sample_file_ids: list[str] = Field(
        ..., description="List of sample file IDs to re-process", min_length=1
    )

    @field_validator("sample_file_ids")
    @classmethod
    def validate_unique_ids(cls, v: list[str]) -> list[str]:
        """Validate that sample file IDs are unique."""
        if len(set(v)) != len(v):
            raise ValueError("Sample file IDs must be unique")
        return v
