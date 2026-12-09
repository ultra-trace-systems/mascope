"""
Target collection pydantic models for API validation and serialization.

Defines data models for target collection related requests and responses
with validation rules and business logic constraints.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mascope_backend.api.models.base_pydantic_model import QueryParamsModel
from mascope_backend.api.models.target.collections.config import (
    target_collection_config,
)
from mascope_backend.api.models.target.compounds.target_compound_pydantic_model import (
    TargetCompoundBase,
)


class TargetCollectionBaseValidator:
    """Base validation logic for target collection shared fields."""

    @field_validator("target_collection_name")
    @classmethod
    def validate_target_collection_name(cls, name: str | None) -> str | None:
        """Validate target collection name is not empty or whitespace."""
        if name is not None and name.strip() == "":
            raise ValueError(
                "Target collection name cannot be empty or contain only whitespace."
            )
        return name

    @field_validator("target_collection_type")
    @classmethod
    def validate_target_collection_type(cls, tc_type: str | None) -> str | None:
        """Validate target collection type."""
        if tc_type and tc_type not in target_collection_config.TARGET_COLLECTION_TYPES:
            allowed_types = ", ".join(target_collection_config.TARGET_COLLECTION_TYPES)
            raise ValueError(
                f"Invalid target collection type. Must be one of: {allowed_types}"
            )
        return tc_type


# The reference pin of a list-backed collection, and what is read from it.
# Only the materialization of a reference source writes the pin: a create or
# update body naming any of them is refused rather than silently dropped, so a
# client that thinks it set them learns it did not.
READ_ONLY_REFERENCE_FIELDS = (
    "reference_source_name",
    "reference_source_version",
    "reference_update_available",
)


class TargetCollectionValidator(TargetCollectionBaseValidator):
    """Validators for all fields."""

    @model_validator(mode="before")
    @classmethod
    def refuse_reference_pin(cls, values):
        """Refuse a body that sets the reference source pin."""
        if isinstance(values, dict):
            sent = [field for field in READ_ONLY_REFERENCE_FIELDS if field in values]
            if sent:
                raise ValueError(
                    f"{', '.join(sent)} cannot be set here: only building a "
                    "collection from a reference list writes the reference "
                    "source it was built from."
                )
        return values

    @model_validator(mode="after")
    def validate_diagnostics_compound_limit(self):
        """Validate compound limits for DIAGNOSTICS collections."""
        if self.target_collection_type == "DIAGNOSTICS":
            # Count total compounds
            compound_ids_count = len(self.target_compound_ids or [])
            compounds_create_count = len(self.target_compounds_create or [])
            total_compounds = compound_ids_count + compounds_create_count

            max_compounds = target_collection_config.DIAGNOSTICS_MAX_COMPOUNDS
            if total_compounds > max_compounds:
                raise ValueError(
                    f"DIAGNOSTICS collections are limited to {max_compounds} compounds. "
                    f"Provided {total_compounds} compounds"
                )

        return self


class TargetCollectionBase(TargetCollectionBaseValidator, BaseModel):
    """Base model with common fields for TargetCollection."""

    target_collection_name: str = Field(
        ..., description="Name of the target collection"
    )
    target_collection_description: str | None = Field(
        "", description="Description of the target collection"
    )
    target_collection_type: str = Field(
        default=target_collection_config.DEFAULT_TARGET_COLLECTION_TYPE,
        description="Type of the target collection",
    )
    workspace_id: str | None = Field(
        None,
        description="ID of the workspace this collection belongs to. Null for global collections.",
    )

    model_config = ConfigDict(from_attributes=True)


class TargetCollectionRead(BaseModel):
    """A target collection as the read routes serve it.

    The collection's columns, its reference pin among them, and
    ``reference_update_available``, which is read from the reference service
    rather than stored. A route may add fields of its own (the detail route's
    compounds and batches); they are kept as they come.
    """

    target_collection_id: str
    target_collection_name: str
    target_collection_description: str | None = None
    target_collection_type: str
    workspace_id: str | None = None
    reference_source_name: str | None = Field(
        None,
        description=(
            "The reference source the collection was built from; null for a "
            "collection someone built. A collection is list-backed when it is "
            "set."
        ),
    )
    reference_source_version: str | None = Field(
        None, description="The version of the source the collection was built from."
    )
    reference_update_available: bool = Field(
        False,
        description=(
            "True when the source's active version is not the one the "
            "collection was built from. False for a collection that is not "
            "list-backed, and for one whose source has no active version."
        ),
    )

    model_config = ConfigDict(from_attributes=True, extra="allow")


class TargetCollectionCreate(TargetCollectionValidator, TargetCollectionBase):
    """Model used for target collection creation requests.

    Empty collections are allowed - compounds can be assigned later via the
    peak-assignment UI or by updating the collection.
    """

    target_compounds_create: list[TargetCompoundBase] | None = Field(
        None, description="Compounds to be created and added to the target collection"
    )
    target_compound_ids: list[str] | None = Field(
        None,
        description=(
            "IDs of existing target compounds to associate with the target "
            "collection. An id no compound has refuses the request (422)."
        ),
    )
    optional_anchor_compound_ids: list[str] | None = Field(
        None,
        description=(
            "Of `target_compound_ids`, the compounds that are anchors a file "
            "need not hold: a calibration's background, which one instrument's "
            "spectra carry and another's do not. A TOF fit's share of the "
            "collection's lines counts their lines only where it kept them. "
            "An id not in `target_compound_ids` refuses the request (422)."
        ),
    )
    sample_batch_ids: list[str] | None = Field(
        None, description="IDs of sample batches where to add the new target collection"
    )

    @model_validator(mode="after")
    def validate_optional_anchors_in_collection(self):
        """Refuse an optional anchor the collection is not given."""
        outside = sorted(
            set(self.optional_anchor_compound_ids or ())
            - set(self.target_compound_ids or ())
        )
        if outside:
            raise ValueError(
                "optional_anchor_compound_ids names compounds that are not in "
                f"target_compound_ids: {', '.join(outside)}"
            )
        return self


class TargetCollectionUpdate(TargetCollectionValidator, TargetCollectionBase):
    """Model used for target collection update requests.

    All basic fields are optional (PATCH semantics): fields not present in the
    request are left unchanged. Overrides the required/defaulted base fields -
    inherited defaults (e.g. type "TARGETS") would otherwise masquerade as
    requested changes on partial updates.
    """

    target_collection_name: str | None = Field(
        None, description="Name of the target collection"
    )
    target_collection_description: str | None = Field(
        None, description="Description of the target collection"
    )
    target_collection_type: str | None = Field(
        None, description="Type of the target collection"
    )

    # The two compound fields replace the collection's list together (the
    # controller removes every compound they do not name), so their
    # descriptions say so instead of the create model's "added".
    target_compound_ids: list[str] | None = Field(
        None,
        description=(
            "The existing compounds the collection is to hold, all of them; "
            "with `target_compounds_create` they replace its list. An id no "
            "compound has refuses the request (422)."
        ),
    )
    target_compounds_create: list[TargetCompoundBase] | None = Field(
        None,
        description=(
            "Compounds to create. With `target_compound_ids` they replace the "
            "collection's compound list: a compound the request does not name "
            "is removed. To add, send the current ids too."
        ),
    )
    optional_anchor_compound_ids: list[str] | None = Field(
        None,
        description=(
            "The collection's compounds that are anchors a file need not "
            "hold, all of them: a calibration's background, which one "
            "instrument's spectra carry and another's do not. A TOF fit's "
            "share of the collection's lines counts their lines only where it "
            "kept them. The list replaces the collection's marks, and an empty "
            "one clears them; left out, the marks stay, and a compound the "
            "request adds is not one. An id the collection does not hold after "
            "the update refuses the request (422). A change flags the batches "
            "calibrated on the collection recalibrate."
        ),
    )
    # Like the compound fields, the batch list is replaced, not added to:
    # the controller detaches every batch it does not name.
    sample_batch_ids: list[str] | None = Field(
        None,
        description=(
            "The batches the collection is to be associated with, all of them; "
            "they replace its batch list. A batch the request does not name is "
            "detached, and an empty list detaches every batch. To add one, send "
            "the current ids too. Batches in workspaces the caller cannot reach "
            "are not part of the list: they stay attached."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def validate_compounds_or_batches(cls, values):
        """Check compounds and batches are not updated in the same request.

        Each field is tested as ``update_target_collection`` reads it: an empty
        ``target_compound_ids`` replaces the compound list with nothing, so it
        is a compound change; an empty ``target_compounds_create`` is a no-op.
        """
        compounds_create = values.get("target_compounds_create")
        compound_ids = values.get("target_compound_ids")
        optional_anchors = values.get("optional_anchor_compound_ids")
        batches = values.get("sample_batch_ids")

        if batches is not None and (
            compounds_create or compound_ids is not None or optional_anchors is not None
        ):
            raise ValueError(
                "Cannot update target compounds and batch associations simultaneously."
            )

        return values


# Columns `sort` accepts (see mascope_backend.api.lib.sorting).
TargetCollectionSortColumn = Literal[
    "target_collection_id",
    "target_collection_name",
    "target_collection_description",
    "target_collection_type",
    "workspace_id",
]


class GetTargetCollectionsQueryParams(QueryParamsModel):
    target_collection_name: str | None = Field(
        None,
        description="The name of the target collection for which you want to fetch the target collections.",
    )
    sample_batch_id: str | None = Field(
        None, description="The ID of the sample batch to filter collections by."
    )
    target_collection_type: list[str] | None = Field(
        default=None,
        description="Filter by target collection types (TARGETS, SCREENING, DIAGNOSTICS, CALIBRANTS). Can specify multiple types.",
    )
    workspace_id: str | None = Field(
        None,
        description="Filter by workspace ID. Null-workspace (global) collections are always included.",
    )
    sort: TargetCollectionSortColumn | None = Field(
        None,
        description="The column name by which you want to sort the results. The column name should be one of the fields of target_collection.",
    )
    order: str | None = Field(
        None,
        description="Can either be asc for ascending order or desc for descending order.",
    )
    page: int | None = Field(
        None,
        description="The page number for pagination, optional. None for no pagination.",
    )
    limit: int | None = Field(
        None,
        description="The number of results per page, optional. None for no pagination.",
    )

    @field_validator("target_collection_type")
    @classmethod
    def validate_target_collection_type_list(
        cls, target_collection_types: list[str] | None
    ) -> list[str] | None:
        """Validate target collection types query parameters."""
        if target_collection_types:
            for target_collection_type in target_collection_types:
                valid_types = target_collection_config.TARGET_COLLECTION_TYPES
                if target_collection_type not in valid_types:
                    raise ValueError(
                        f"Invalid target collection type '{target_collection_type}'. Must be one of: {', '.join(valid_types)}"
                    )
        return target_collection_types


# Columns `sort` accepts (see mascope_backend.api.lib.sorting).
TargetCollectionInSampleBatchSortColumn = Literal[
    "target_collection_id",
    "sample_batch_id",
]


class GetTargetCollectionsInSampleBatchQueryParams(QueryParamsModel):
    sample_batch_id: str | None = Field(
        None,
        description="The sample batch ID filter for which you want to fetch the associated target collections ids.",
    )
    target_collection_id: str | None = Field(
        None,
        description="The target collection ID filter for which you want to fetch the associated sample batches ids.",
    )
    sort: TargetCollectionInSampleBatchSortColumn | None = Field(
        None,
        description="The column name by which you want to sort the results. The column name should be either sample_batch_id or target_collection_id.",
    )
    order: str | None = Field(
        None,
        description="Can either be asc for ascending order or desc for descending order.",
    )
    page: int | None = Field(
        None,
        description="The page number for pagination, optional. None for no pagination.",
    )
    limit: int | None = Field(
        None,
        description="The number of results per page, optional. None for no pagination.",
    )
