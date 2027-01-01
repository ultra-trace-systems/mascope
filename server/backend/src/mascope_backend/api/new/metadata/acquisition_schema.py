"""Request bodies of the acquisition metadata routes (``/api/metadata/acquisition``)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mascope_backend.api.models.base_pydantic_model import QueryParamsModel


#: The most (file, part) pairs one bulk read or write takes.
MAX_BULK_ITEMS = 5000

#: The most fields one write sets or unsets on a row.
MAX_FIELDS_PER_WRITE = 200

_PART_KEY = Field(
    "",
    max_length=128,
    description=(
        "The part of the file: empty for the whole file, the only part there "
        "is until recipes cut a file into time windows."
    ),
)


def _clean_part_key(value: str) -> str:
    if value != value.strip():
        raise ValueError("A part key has no leading or trailing blanks.")
    return value


class AcquisitionMetadataTarget(BaseModel):
    """One file, or one part of a file."""

    model_config = ConfigDict(extra="forbid")

    sample_file_id: str = Field(..., min_length=1, max_length=16)
    part_key: str = _PART_KEY

    _part = field_validator("part_key")(_clean_part_key)


class AcquisitionMetadataChange(BaseModel):
    """What one write does to a row.

    ``values`` sets fields: a value is checked against its registry field's
    type, and null is a value of its own, which clears what a less specific
    source would give the field. ``unset`` removes fields from the row, so
    they inherit again. A row left with no field is deleted.
    """

    model_config = ConfigDict(extra="forbid")

    part_key: str = _PART_KEY
    values: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Registry field key -> value. Null clears an inherited value: a "
            "blank inside a forest campaign has no environment."
        ),
    )
    unset: list[str] = Field(
        default_factory=list,
        description="Field keys to remove from the row, so they inherit again.",
    )

    _part = field_validator("part_key")(_clean_part_key)

    @model_validator(mode="after")
    def _one_change_per_field(self):
        if not self.values and not self.unset:
            raise ValueError("A write sets or unsets at least one field.")
        if len(self.values) + len(self.unset) > MAX_FIELDS_PER_WRITE:
            raise ValueError(
                f"A write changes at most {MAX_FIELDS_PER_WRITE} fields of a row."
            )
        both = sorted(set(self.values) & set(self.unset))
        if both:
            raise ValueError(f"A field is both set and unset: {', '.join(both)}.")
        if len(set(self.unset)) != len(self.unset):
            raise ValueError("A field is unset only once.")
        return self


class AcquisitionMetadataItemChange(AcquisitionMetadataChange):
    """One write of a bulk write: the change, and the file it is made on."""

    sample_file_id: str = Field(..., min_length=1, max_length=16)


class AcquisitionMetadataBulkChange(BaseModel):
    """Several writes, made together or not at all."""

    model_config = ConfigDict(extra="forbid")

    items: list[AcquisitionMetadataItemChange] = Field(
        ..., min_length=1, max_length=MAX_BULK_ITEMS
    )

    @model_validator(mode="after")
    def _each_row_once(self):
        targets = [(item.sample_file_id, item.part_key) for item in self.items]
        if len(set(targets)) != len(targets):
            raise ValueError("A bulk write names each file and part only once.")
        return self


class AcquisitionMetadataQuery(BaseModel):
    """What a bulk read asks for: the files and parts named, or a batch's files."""

    model_config = ConfigDict(extra="forbid")

    items: list[AcquisitionMetadataTarget] | None = Field(
        None, max_length=MAX_BULK_ITEMS
    )
    sample_batch_id: str | None = Field(
        None,
        max_length=16,
        description=(
            "Every file a sample of this batch reads, each as a whole. A "
            "reader of the batch reads them all."
        ),
    )

    @model_validator(mode="after")
    def _one_scope(self):
        if (self.items is None) == (self.sample_batch_id is None):
            raise ValueError("Name either items or a sample_batch_id, not both.")
        return self


class GetAcquisitionMetadataQueryParams(QueryParamsModel):
    part_key: str = _PART_KEY

    _part = field_validator("part_key")(_clean_part_key)
