"""
A batch's recipe as it is stored, and the bodies of the routes that build a
batch from a filter, refresh it and edit its recipe.
"""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mascope_backend.api.new.samples.search.filter_schema import SampleFilter


#: The sample count above which building a batch asks first, when the request
#: names no threshold of its own: the SDK loaders' default (``confirm_above``).
DEFAULT_CONFIRM_ABOVE = 100

#: The most samples a refresh preview lists of each kind; its counts are
#: always whole.
MAX_LISTED = 1000


class BatchRecipe(BaseModel):
    """``sample_batch.source_filter``: what a batch built from a filter keeps.

    ``filter`` carries its own grammar version (``v``). ``excluded`` holds the
    origin keys of copies deleted from the batch, which a refresh does not
    bring back until they are re-included.
    """

    model_config = ConfigDict(extra="ignore")

    filter: SampleFilter
    built_by: int | None = None
    built_utc: datetime | None = None
    edited_by: int | None = None
    edited_utc: datetime | None = None
    refreshed_utc: datetime | None = None
    excluded: list[str] = Field(default_factory=list)

    def stored(self) -> dict:
        """The recipe as the column stores it: JSON, the filter canonical."""
        stored = self.model_dump(mode="json", exclude={"filter"})
        return {"filter": self.filter.canonical(), **stored}


def copied_recipe(stored: dict | None, user_id: int | None) -> dict | None:
    """The recipe a copy of a whole batch is made with.

    The copy holds the original's samples, so it keeps what says which those
    are: the filter, the exclusion list and the last refresh. It is a batch
    *user_id* builds now, and nobody has edited its filter yet. The stored
    recipe is carried as stored, not read through its model, so a recipe no
    longer readable never fails a copy.

    :param stored: The original's ``source_filter``; None for a batch built
        by hand.
    :param user_id: The person copying the batch.
    :return: The copy's ``source_filter``; None for a batch built by hand.
    """
    if stored is None:
        return None
    return {
        **stored,
        "built_by": user_id,
        "built_utc": datetime.now(timezone.utc).isoformat(),
        "edited_by": None,
        "edited_utc": None,
    }


class BatchFromFilterBody(BaseModel):
    """``POST /api/sample/batches/from-filter``."""

    model_config = ConfigDict(extra="forbid")

    filter: SampleFilter = Field(description="The sample filter, version 1.")
    dataset_id: str = Field(description="The analysis dataset the batch is made in.")
    sample_batch_name: str = Field(description="The new batch's name.")
    sample_batch_description: str | None = Field(
        "", description="The new batch's description."
    )
    target_collection_ids: list[str] = Field(
        default_factory=list,
        description="The target collections the batch is matched against.",
    )
    confirm_above: int | None = Field(
        DEFAULT_CONFIRM_ABOVE,
        ge=0,
        description=(
            "Build only when the filter selects at most this many samples; "
            "above it the answer is a 409 with code 'confirmation_required' "
            "and the count, and nothing is made. Null builds whatever the count."
        ),
    )

    @field_validator("sample_batch_name")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError(
                "Sample batch name cannot be empty or contain only whitespace."
            )
        return value


class BatchRefreshBody(BaseModel):
    """``POST /api/sample/batches/{id}/refresh``."""

    model_config = ConfigDict(extra="forbid")

    re_include: list[str] = Field(
        default_factory=list,
        description=(
            "Origin keys of the recipe's exclusion list to take off it, so "
            "this refresh appends their samples again where the recipe "
            "selects them."
        ),
    )


class BatchRecipeBody(BaseModel):
    """``PUT /api/sample/batches/{id}/recipe``."""

    model_config = ConfigDict(extra="forbid")

    filter: SampleFilter = Field(description="The sample filter, version 1.")
