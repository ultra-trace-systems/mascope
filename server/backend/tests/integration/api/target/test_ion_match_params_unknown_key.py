"""
Integration tests: a match-parameter key the server does not know is refused
through the routes, and the answer names it (#319).

Validation runs before the route touches the database, so no ion needs to
exist: the ID is made up. (A matching route checks the sample's access first,
so it would answer 403 for a made-up sample; the body models themselves are
tested in unit/api/match/test_match_params_unknown_keys.py.)
"""

import pytest


@pytest.mark.asyncio
async def test_saving_an_ion_with_a_misspelt_key_is_refused_and_named(editor_client):
    response = await editor_client.patch(
        "/api/target/ions/no-such-ion",
        json={"match_params": {"instrument-x": {"mz_tolerence": 3}}},
    )

    assert response.status_code == 422, response.text
    assert "'mz_tolerence'" in response.json()["error"]
