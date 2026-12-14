from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from mascope_backend.api.models.base_pydantic_model import QueryParamsModel


# Columns `sort` accepts (see mascope_backend.api.lib.sorting).
InstrumentConfigSortColumn = Literal[
    "instrument_function_id",
    "instrument",
    "method_file",
    "datetime_utc",
]


class GetInstrumentConfigsQueryParams(QueryParamsModel):
    filename: str | None = Field(None, description="Filter by filename")
    instrument: str | None = Field(None, description="Filter by instrument name.")
    method_file: str | None = Field(None, description="Filter by method file name.")
    sort: InstrumentConfigSortColumn | None = Field(
        None, description="Field to sort by."
    )
    order: str | None = Field(
        None, description="Order of sorting, can be either 'asc' or 'desc'."
    )
    page: int | None = Field(None, description="Page number for pagination.")
    limit: int | None = Field(None, description="Number of items per page.")


class LenderQueryParams(QueryParamsModel):
    instrument: str = Field(..., description="The instrument's name")
    polarity: Literal["+", "-"] = Field(..., description="The file's polarity")
    datetime_utc: datetime = Field(..., description="The file's start, UTC")
    length: float | None = Field(None, description="The file's length [s]")


class PeakShape(BaseModel):
    x: list[float] = Field(
        ...,
        description="X-axis values representing the mass-to-charge ratio (m/z) for the peak shape.",
    )
    y: list[float] = Field(
        ...,
        description="Y-axis values representing intensity for each corresponding m/z value in the peak shape.",
    )


class InstrumentFunctionData(BaseModel):
    instrument: str = Field(..., description="Instrument name")
    datetime_utc: datetime = Field(
        ...,
        description="UTC timestamp of the sample file used to fit the instrument functions.",
    )
    peakshape: PeakShape = Field(..., description="Peak shape data")
    resolution_function: list[float] = Field(
        ...,
        description="Parameters defining the resolution function, which is used to scale the width of peaks accurately during peak fitting.",
    )


class InstrumentConfigFitParams(BaseModel):
    threshold: float = Field(
        default=0.95,
        description="R-squared threshold filtering non-(skewed) Gaussian peaks from instrument function evaluation",
    )

    @field_validator("threshold")
    @classmethod
    def validate_threshold(cls, v):
        if not 0 <= v < 1:
            raise ValueError(
                "R-squared threshold must be between 0 and 1, inclusive of 0."
            )
        return v


class BorrowedFrom(BaseModel):
    """Where a file's borrowed instrument function came from
    (``mascope_backend.api.new.instrument_configs.borrow``)."""

    sample_file_id: str = Field(..., description="The lender's sample file id")
    filename: str = Field(..., description="The lender's file name")
    instrument_function_id: str = Field(
        ..., description="The lender's instrument function id"
    )
    gap_s: float = Field(
        ...,
        description="The lender's centre in time less the file's [s]; negative "
        "for an earlier lender",
    )
    reason: Literal["own_fit_failed", "width_differs"] = Field(
        ...,
        description="Why the file's own fit was not used: it failed, or its "
        "width differed from the lender's by more than 1.3 times",
    )
    width_ratio: float | None = Field(
        None,
        description="How many times the file's own width differed from the "
        "lender's where they differ most; None where its own fit failed",
    )


class CreateInstrumentConfigBody(BaseModel):
    instrument: str | None = Field(None, description="Instrument name")
    datetime_utc: datetime | None = Field(
        None,
        description="UTC timestamp of the sample file used to fit the instrument functions.",
    )
    peakshape: PeakShape | None = Field(None, description="Peak shape data")
    resolution_function: list[float] = Field(
        None,
        description="Parameters defining the resolution function, which is used to scale the width of peaks accurately during peak fitting.",
    )
    method_file: str = Field(
        ...,
        description="Name of the instrument config. Must be unique for each instrument.",
    )
    borrowed_from: BorrowedFrom | None = Field(
        None,
        description="The file the peak shape and resolution function were "
        "taken from, when they were not fitted on this file's own spectrum",
    )


class SetInstrumentConfigBody(BaseModel):
    new_record: CreateInstrumentConfigBody | None = Field(
        None, description="A new instrument config to create"
    )
    instrument_function_id: str | None = Field(
        None, description="An existing instrument config id to use"
    )

    @model_validator(mode="after")
    def either_new_or_existing(self):
        expected_either = "Instrument config: expecting either an instrument_function_id argument or a new_record"
        both = self.instrument_function_id and self.new_record
        if both:
            raise ValueError(f"{expected_either} but both were provided.")
        neither = (not self.instrument_function_id) and (not self.new_record)
        if neither:
            raise ValueError(f"{expected_either} but neither was provided.")

        return self


class FitInstrumentConfigBody(BaseModel):
    filename: str = Field(..., description="The filename of the file used for the fit")
    instrument_config_params: InstrumentConfigFitParams = Field(
        InstrumentConfigFitParams(),
        description="The instrument function fitting parameters",
    )
