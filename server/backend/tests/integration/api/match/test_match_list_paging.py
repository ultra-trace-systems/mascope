"""
Integration tests: paging the match compound, ion and isotope lists.

Their query models default ``page`` to ``None`` and the routes pass it on, so
a ``limit`` without a ``page`` reached ``page * limit`` as ``None * limit``
and answered 500. They now refuse ``page`` without ``limit`` and the reverse
with a 400, as every other paged list does, and page on both.

Run against the real routes and a real database, because the 500 was the
route's.
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio

from mascope_backend.api.controllers.match.compounds.match_compounds_controller import (
    get_match_compounds,
)
from mascope_backend.api.controllers.match.ions.match_ions_controller import (
    get_match_ions,
)
from mascope_backend.api.controllers.match.isotopes.match_isotopes_controller import (
    get_match_isotopes,
)
from mascope_backend.db import Dataset, SampleBatch, Workspace, WorkspaceMember
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)

PATHS = ["/api/match/compounds", "/api/match/ions", "/api/match/isotopes"]

CONTROLLERS = [get_match_compounds, get_match_ions, get_match_isotopes]

MESSAGE = "Both 'page' and 'limit' must be provided together or both omitted."


@pytest_asyncio.fixture
async def batch_id(async_session_factory, test_users):
    """An empty sample batch the owner can read."""
    workspace, dataset, batch = gen_id(), gen_id(), gen_id()
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=workspace,
                workspace_name=f"Paging WS {workspace}",
                workspace_description="Match list paging test workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        owner = test_users["owner"]
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=workspace,
                user_id=owner.id,
                workspace_role="owner",
                granted_at=_NOW,
                granted_by=owner.id,
            )
        )
        session.add(
            Dataset(
                dataset_id=dataset,
                workspace_id=workspace,
                dataset_name=f"Paging DS {dataset}",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=batch,
                dataset_id=dataset,
                sample_batch_name="Paging Batch",
                sample_batch_utc_created=_NOW,
            )
        )
        await session.commit()
    return batch


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    "paging", [{"limit": 10}, {"page": 0}], ids=["limit-only", "page-only"]
)
async def test_one_of_page_and_limit_is_refused_with_400(
    owner_client, batch_id, path, paging
):
    response = await owner_client.get(
        path, params={"sample_batch_id": batch_id, **paging}
    )
    assert response.status_code == 400, (path, response.status_code, response.text)
    assert MESSAGE in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    "paging", [{}, {"page": 0, "limit": 10}], ids=["neither", "both"]
)
async def test_both_or_neither_is_answered(owner_client, batch_id, path, paging):
    response = await owner_client.get(
        path, params={"sample_batch_id": batch_id, **paging}
    )
    assert response.status_code == 200, (path, response.status_code, response.text)
    assert response.json()["results"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("controller", CONTROLLERS, ids=lambda c: c.__name__)
async def test_a_caller_naming_neither_reads_every_row(batch_id, controller):
    """The batch target view calls the controllers without paging: their
    defaults must not page, or refuse the call."""
    result = await controller(sample_batch_id=batch_id)
    assert result["results"] == 0
