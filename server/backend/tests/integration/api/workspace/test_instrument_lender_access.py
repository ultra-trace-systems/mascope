"""
Tests: ``GET /api/instrument_configs/lender`` asks for a role in the instrument.

The answer names one of the instrument's files, its id and its filename, so
the caller must be a guest of the instrument's workspace. An instrument with
no workspace yet is let through (``allow_new``): the converter asks while it
converts such an instrument's first file, which has nothing to lend. Which file lends is the lender's own
tests' (``integration/api/instrument_configs/test_instrument_function_lender.py``).

Fixtures used:
- ``acquisitions_workspace``, the ``test-orbion`` instrument workspace, with
  ``acq_guest_user`` as a guest; the standard test users are not members
"""

from datetime import datetime, timezone

import pytest

from mascope_backend.db.id import gen_id


_LENDER = "/api/instrument_configs/lender"


def _params(instrument: str) -> dict:
    return {
        "instrument": instrument,
        "polarity": "-",
        "datetime_utc": datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat(),
        "length": 120.0,
    }


@pytest.mark.asyncio
async def test_a_guest_of_the_instrument_asks_for_a_lender(
    acq_guest_client, acquisitions_workspace
):
    resp = await acq_guest_client.get(_LENDER, params=_params("test-orbion"))

    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_a_guest_outside_the_instrument_is_refused(
    guest_client, acquisitions_workspace
):
    resp = await guest_client.get(_LENDER, params=_params("test-orbion"))

    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_an_editor_outside_the_instrument_is_refused(
    editor_client, acquisitions_workspace
):
    """A global editor's role is no role in the instrument's workspace."""
    resp = await editor_client.get(_LENDER, params=_params("test-orbion"))

    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_the_workspace_is_found_whatever_the_names_case(
    acq_guest_client, guest_client, acquisitions_workspace
):
    """A file's instrument is recorded in any case; one workspace serves it."""
    params = _params(" Test-Orbion ")

    assert (await acq_guest_client.get(_LENDER, params=params)).status_code == 200
    assert (await guest_client.get(_LENDER, params=params)).status_code == 403


@pytest.mark.asyncio
async def test_a_new_instruments_first_file_finds_no_lender_and_goes_on(
    editor_client, guest_client
):
    """No workspace for the instrument yet: the converter's question is
    answered, with no lender, and the conversion goes on. Asking takes only a
    guest, unlike the upload itself."""
    for client in (editor_client, guest_client):
        resp = await client.get(_LENDER, params=_params(f"new-{gen_id(6)}"))

        assert resp.status_code == 200, resp.text
        assert resp.json()["data"] is None


@pytest.mark.asyncio
async def test_a_global_admin_asks_for_any_instrument(
    admin_client, acquisitions_workspace
):
    resp = await admin_client.get(_LENDER, params=_params("test-orbion"))

    assert resp.status_code == 200, resp.text
