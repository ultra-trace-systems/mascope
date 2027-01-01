"""Integration tests: a paged list refuses a page or a limit out of range.

The lists took any integer as ``page`` and ``limit`` and sent them on as
``OFFSET`` and ``LIMIT``. Postgres refuses a negative one, so the caller got a
500. The bounds sit on the query models, so these tests go through the routes:
the controllers, which ``test_list_paging.py`` calls, never see the value.
"""

import pytest

from mascope_backend.app.fast import fast


pytestmark = pytest.mark.asyncio

#: Every list a caller pages with ``page`` and ``limit``, with the parameters
#: its route requires. No row has to exist: the request is refused before one
#: is read.
PAGED_LISTS = {
    "/api/attribute_templates": {},
    "/api/datasets/tombstones": {},
    "/api/instrument_configs": {},
    "/api/ionization_mechanisms": {},
    "/api/match/collections": {},
    "/api/match/compounds": {},
    "/api/match/ions": {},
    "/api/match/isotopes": {},
    "/api/match/samples": {},
    "/api/match_ratings": {},
    "/api/reference/sources/{name}/compounds": {},
    "/api/sample/batches": {"dataset_id": "none"},
    "/api/sample/files": {},
    "/api/sample/files/recent": {},
    "/api/sample/items": {},
    "/api/target/associations/target_collections_in_sample_batch": {},
    "/api/target/associations/target_compound_in_target_collections": {},
    "/api/target/collections": {},
    "/api/target/compounds": {},
    "/api/target/compounds/structures": {"formula": "C6H6"},
    "/api/target/ions": {},
    "/api/target/isotopes": {},
    "/api/users": {},
    "/api/workspaces/{workspace_id}/datasets": {},
}


async def test_every_paged_list_is_checked_here():
    """A new paged list has to join ``PAGED_LISTS``."""
    paged = {
        path
        for path, operations in fast.openapi()["paths"].items()
        if any(
            parameter["name"] == "page"
            for parameter in operations.get("get", {}).get("parameters", [])
        )
    }

    assert paged == set(PAGED_LISTS)


@pytest.mark.parametrize(
    ("least", "paging"),
    [
        (0, {"page": -1, "limit": 10}),
        (1, {"page": 0, "limit": -1}),
        (1, {"page": 0, "limit": 0}),
    ],
    ids=["page=-1", "limit=-1", "limit=0"],
)
@pytest.mark.parametrize("path", PAGED_LISTS)
async def test_a_page_or_limit_out_of_range_answers_422(
    owner_client, path, least, paging
):
    response = await owner_client.get(path, params={**PAGED_LISTS[path], **paging})

    assert response.status_code == 422, response.text
    # The bound itself: a missing required parameter answers 422 as well.
    error = response.json()["error"]
    assert f"Input should be greater than or equal to {least}" in error, error


async def test_the_first_page_and_a_limit_of_one_are_accepted(owner_client):
    response = await owner_client.get("/api/users", params={"page": 0, "limit": 1})

    assert response.status_code == 200, response.text
    assert len(response.json()["data"]) == 1
