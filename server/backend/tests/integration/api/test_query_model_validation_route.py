"""A real route's query model validator answers 422 through the app.

``GET /api/roles/owner`` binds ``GetRolesQueryParams`` with ``Depends()``;
its model validator refuses a range whose minimum role outranks its maximum.
That failure used to answer 400 with pydantic's dump of the model's error.
"""

import pytest


pytestmark = pytest.mark.asyncio


async def test_a_refused_role_range_answers_422(owner_client):
    response = await owner_client.get(
        "/api/roles/owner",
        params={"role_name_min": "owner", "role_name_max": "guest"},
    )

    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error.startswith("Validation error on route GET /api/roles/owner. ")
    assert "cannot have a higher access level than role_name_max" in error
    assert "errors.pydantic.dev" not in error
    assert "validation error for" not in error


async def test_an_accepted_role_range_still_answers(owner_client):
    response = await owner_client.get(
        "/api/roles/owner",
        params={"role_name_min": "guest", "role_name_max": "owner"},
    )

    assert response.status_code == 200, response.text
