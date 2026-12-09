"""
Request bodies of ``POST /api/samples/search`` and ``POST /api/samples/facets``.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from mascope_backend.api.new.samples.search.filter_schema import SampleFilter


#: What a page of found samples can be ordered by. Every order ends on the
#: sample's id, so pages of samples that share a value neither repeat nor
#: skip one.
SampleSearchSortColumn = Literal[
    "datetime_utc",
    "instrument",
    "sample_item_name",
    "filename",
    "polarity",
    "mz_min",
    "mz_max",
]

#: The most samples one page holds.
MAX_PAGE_SIZE = 1000

#: The last page that can be asked for, counted from 0. Far past any
#: deployment's record, and it keeps ``page * limit``, the query's
#: ``OFFSET``, well inside the 64-bit integer Postgres reads it as: a page
#: past that would otherwise fail in the database rather than be refused.
MAX_PAGE = 1_000_000_000


class SampleSearchBody(BaseModel):
    """A filter, an order and a page."""

    model_config = ConfigDict(extra="forbid")

    filter: SampleFilter = Field(description="The sample filter, version 1.")
    sort: SampleSearchSortColumn = Field(
        "datetime_utc", description="The column the page is ordered by."
    )
    order: Literal["asc", "desc"] = Field("asc", description="The direction.")
    page: int = Field(0, ge=0, le=MAX_PAGE, description="The page, counted from 0.")
    limit: int = Field(
        100, ge=1, le=MAX_PAGE_SIZE, description="Samples per page, at most 1000."
    )


class SampleFacetsBody(BaseModel):
    """A filter to count the facets under."""

    model_config = ConfigDict(extra="forbid")

    filter: SampleFilter = Field(description="The sample filter, version 1.")
