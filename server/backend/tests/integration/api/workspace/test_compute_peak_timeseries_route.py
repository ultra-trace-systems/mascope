"""
Tests: ``POST /api/samples/{id}/peaks/timeseries/compute``, who may call it
and what it takes.

The route computes the time series of many peaks of a sample in one pass
over its file (MAS-1444). What it computes is tested on a real store in
``unit/libraries/signal/test_compute_many_peak_timeseries.py``; here the
controller is replaced, so that the permission check runs on real rows and
the body is validated the way a client's request is.

Fixtures used:
- ``alpha_item`` - a sample in ws_alpha, of which every test user is a member
  (the guest included)
- ``outsider_client`` - a signed-in user who is a member of no workspace
"""

import pytest

from mascope_backend.api.models.samples.sample_pydantic_model import (
    MAX_PEAK_TIMESERIES_COMPUTE,
)
from mascope_backend.api.routes.samples import samples_routes


ROUTE = "/api/samples/{}/peaks/timeseries/compute"


@pytest.fixture
def controller(monkeypatch):
    """The controller, replaced: records what it was asked, answers counts."""
    calls: list[tuple[str, list[str]]] = []

    async def _compute(sample_item_id: str, peak_ids: list[str]) -> dict:
        calls.append((sample_item_id, peak_ids))
        return {
            "message": "computed",
            "results": len(peak_ids),
            "data": {
                "requested": len(peak_ids),
                "computed": len(peak_ids),
                "already_computed": 0,
                "not_found": [],
            },
        }

    monkeypatch.setattr(samples_routes, "compute_sample_peak_timeseries", _compute)
    return calls


@pytest.mark.asyncio
async def test_a_guest_of_the_sample_may_compute(guest_client, alpha_item, controller):
    resp = await guest_client.post(
        ROUTE.format(alpha_item), json={"peak_ids": ["p1", "p2"]}
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["computed"] == 2
    assert controller == [(alpha_item, ["p1", "p2"])]


@pytest.mark.asyncio
async def test_an_account_outside_its_workspace_may_not(
    outsider_client, alpha_item, controller
):
    resp = await outsider_client.post(
        ROUTE.format(alpha_item), json={"peak_ids": ["p1"]}
    )

    assert resp.status_code == 403
    assert controller == []


@pytest.mark.asyncio
async def test_a_list_at_the_bound_is_taken(guest_client, alpha_item, controller):
    ids = [f"p{i}" for i in range(MAX_PEAK_TIMESERIES_COMPUTE)]

    resp = await guest_client.post(ROUTE.format(alpha_item), json={"peak_ids": ids})

    assert resp.status_code == 200, resp.text
    assert controller == [(alpha_item, ids)]


@pytest.mark.asyncio
async def test_a_list_over_the_bound_is_refused_naming_it(
    guest_client, alpha_item, controller
):
    ids = [f"p{i}" for i in range(MAX_PEAK_TIMESERIES_COMPUTE + 1)]

    resp = await guest_client.post(ROUTE.format(alpha_item), json={"peak_ids": ids})

    assert resp.status_code == 422
    assert str(MAX_PEAK_TIMESERIES_COMPUTE) in resp.text
    assert controller == []


@pytest.mark.asyncio
async def test_an_empty_list_is_refused(guest_client, alpha_item, controller):
    resp = await guest_client.post(ROUTE.format(alpha_item), json={"peak_ids": []})

    assert resp.status_code == 422
    assert controller == []


@pytest.mark.asyncio
async def test_a_get_on_the_path_is_not_allowed(guest_client, alpha_item, controller):
    resp = await guest_client.get(ROUTE.format(alpha_item))

    assert resp.status_code == 405
    assert controller == []
