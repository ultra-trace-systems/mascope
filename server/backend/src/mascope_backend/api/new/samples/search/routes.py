"""
FastAPI routes of the finder: ``POST /api/samples/search`` and
``POST /api/samples/facets``.

Both take a sample filter (``filter_schema``) in the body and answer from the
acquisition record the caller reads, so neither needs an id to check: the
scope is the access check (``service``). Both are reads sent as a POST, for
a filter too rich for a query string, and both answer an API token, so the
SDK finds samples through the same routes (``docs/dev/sample_filters_and_metadata.md``,
section 4.2).
"""

from fastapi import APIRouter, Depends

from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.new.auth.dependencies import guest_user
from mascope_backend.api.new.samples.search.schema import (
    SampleFacetsBody,
    SampleSearchBody,
)
from mascope_backend.api.new.samples.search.service import (
    sample_facets,
    search_samples,
)


sample_search_router = APIRouter(prefix="/api/samples", tags=["Samples Loading"])


@sample_search_router.post("/search")
@api_route(token_access=True)
async def search_samples_route(body: SampleSearchBody, user=Depends(guest_user)):
    """
    Find acquisition samples by a filter: a page of them, and how many there are.

    The samples are the acquisition record of the instruments whose
    workspace the caller is at least a guest of; a global admin or owner
    finds every instrument's. An analysis copy of a sample, and a sample cut
    by hand into a batch, are not in the record and are never found.

    The filter is one JSON object, version 1 (``"v": 1``). Every clause
    given must hold, and a list inside a clause is any-of:

    - ``datetime_utc``: ``{"from": ..., "to": ...}``, the sample's start in
      the half-open range [from, to); either end may be null. A time without
      an offset is read as UTC.
    - ``instrument``: instrument names, compared trimmed and lower case.
    - ``chemistry``: chemistry keys, a mode's ionization mechanism ids
      sorted and joined with commas, as the facets name them. A ``null``
      among them selects the samples with no chemistry.
    - ``polarity``: ``"+"``, ``"-"``, and ``null`` for the samples with none.
    - ``mz_range``, in one of four forms: ``{"covers": [low, high]}`` (the
      sample's m/z range contains it), ``{"overlaps": [low, high]}`` (shares
      an m/z with it), ``{"rounded": [low, high]}`` (its ends, each rounded
      half up to the nearest 10 as the facet rounds them, are low and high;
      both must be multiples of 10) or ``{"none": true}`` (it has no range).
    - ``instrument_type``: ``"orbi"``, ``"tof"``.
    - ``method``: method keys, the method file's name without its directory,
      case folded.
    - ``ms2``: the sample's MS2 groups, those the samples listing counts in
      ``ms2_group_count``, in one of two forms. ``{"has": true}`` (it has at
      least one) or ``{"has": false}`` (it has none); or
      ``{"precursor": {"mz": 137.096, "tolerance": 0.005}}``, it has a group
      whose parent peak m/z is within ``tolerance`` [Th] of ``mz``, the ends
      included. ``tolerance`` is required. ``precursor`` may also name an
      ``activation_kind`` (``"hcd"``) and an ``nce`` range ``[low, high]``,
      which a group with no one NCE never matches. A TOF sample has no
      group.

    A clause this server does not know, another version, or the
    ``metadata`` clause (not available yet) is a 422. ``filter`` in the
    answer is the filter as the server read it, its names folded.

    Each sample carries ``sample_item_count``, as its file does in
    ``GET /api/sample/files``: how many samples of its file, analysis copies
    included, are in workspaces the caller is a member of (a superuser's are
    every workspace's). It is 0 for a global admin who finds the sample
    without being a member of its instrument's workspace.
    """
    return await search_samples(
        user,
        body.filter,
        sort=body.sort,
        order=body.order,
        page=body.page,
        limit=body.limit,
    )


@sample_search_router.post("/facets")
@api_route(token_access=True)
async def sample_facets_route(body: SampleFacetsBody, user=Depends(guest_user)):
    """
    Count the acquisition samples per value of each clause, under a filter.

    One facet per clause: ``datetime_utc`` (per UTC month, ``"YYYY-MM"``),
    ``instrument`` (per instrument key), ``chemistry`` (per chemistry key),
    ``polarity``, ``mz_range`` (per m/z range, each end rounded to the
    nearest 10), ``instrument_type``, ``method`` (per method key) and
    ``ms2`` (``true``, the samples with an MS2 group, and ``false``). A
    clause's facet is counted under the filter's other clauses and not its
    own, so the values a clause could take instead stay in view. Each bucket
    is ``{"value", "count"}``; an instrument's also has a ``label``, the
    spelling most of its samples are recorded under, and a chemistry's the
    names of its ionization modes. A null value counts the samples with
    none. ``total`` is how many samples the whole filter finds.

    Every bucket is selected back by a clause, which finds exactly its
    count under the other clauses: a month by ``datetime_utc``
    ``{"from": <its first day>, "to": <the next month's>}``; an instrument,
    instrument type or method by its value, the method's ``""`` included;
    a ``chemistry`` or ``polarity`` bucket by its value in the list,
    ``null`` included; an ``mz_range`` bucket by ``{"rounded": <its value>}``,
    and its null bucket by ``{"none": true}``; an ``ms2`` bucket by
    ``{"has": <its value>}``. The step of 10 is part of filter version 1.

    The scope and the filter are those of ``POST /api/samples/search``.
    """
    return await sample_facets(user, body.filter)
