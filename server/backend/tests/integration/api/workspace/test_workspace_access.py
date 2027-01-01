from datetime import datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.db import User, Workspace, WorkspaceMember
from mascope_backend.db.id import gen_id


"""
Tests: Workspace-level access control.

Verifies the /api/workspaces endpoints enforce correct Role requirements
and that workspace listing is scoped to user membership.
"""


def _url(workspace_id=None):
    base = "/api/workspaces"
    if workspace_id is not None:
        return f"{base}/{workspace_id}"
    return base


# ============= List workspaces (scoped to membership) =============


@pytest.mark.asyncio
async def test_list_workspaces_only_shows_memberships(
    guest_client,
    ws_alpha,
    ws_beta,
):
    """Users only see workspaces they are members of.

    - guest_client is a member of ws_alpha but NOT ws_beta
    - Both workspaces exist in the DB
    """
    resp = await guest_client.get(_url())
    assert resp.status_code == 200

    ws_ids = {w["workspace_id"] for w in resp.json()["data"]}
    assert ws_alpha["workspace_id"] in ws_ids
    assert ws_beta["workspace_id"] not in ws_ids


@pytest.mark.asyncio
async def test_list_workspaces_outsider_sees_none(outsider_client, ws_alpha, ws_beta):
    """Outsider user (no memberships at all) sees an empty list."""
    resp = await outsider_client.get(_url())
    assert resp.status_code == 200
    # Outsider is not a member of any workspace
    ws_ids = {w["workspace_id"] for w in resp.json()["data"]}
    assert ws_alpha["workspace_id"] not in ws_ids
    assert ws_beta["workspace_id"] not in ws_ids


# ============= Get single workspace =============


@pytest.mark.asyncio
async def test_get_workspace_as_guest(guest_client, ws_alpha):
    """Any workspace member (even guest) can read workspace details."""
    resp = await guest_client.get(_url(ws_alpha["workspace_id"]))
    assert resp.status_code == 200
    assert resp.json()["data"]["workspace_id"] == ws_alpha["workspace_id"]


@pytest.mark.asyncio
async def test_get_workspace_as_outsider(outsider_client, ws_alpha):
    """Non-members cannot read workspace details."""
    resp = await outsider_client.get(_url(ws_alpha["workspace_id"]))
    assert resp.status_code == 403


# ============= Create workspace =============


@pytest.mark.asyncio
async def test_create_workspace_adds_creator_as_owner(editor_client):
    """Creating a workspace auto-adds the creator as workspace owner."""
    resp = await editor_client.post(
        _url(),
        json={
            "workspace_name": "Creator Test Workspace",
            "workspace_description": "Testing auto-owner",
        },
    )
    assert resp.status_code == 201
    ws_data = resp.json()["data"]
    ws_id = ws_data["workspace_id"]

    # Verify the creator is now listed as a member with 'owner' role
    members_resp = await editor_client.get(f"/api/workspaces/{ws_id}/members")
    assert members_resp.status_code == 200
    members = members_resp.json()["data"]
    assert len(members) == 1
    assert members[0]["workspace_role"] == "owner"


@pytest.mark.asyncio
async def test_create_workspace_guest_forbidden(guest_client):
    """Guest global role cannot create workspaces (requires editor+)."""
    resp = await guest_client.post(
        _url(),
        json={"workspace_name": "Should Fail"},
    )
    assert resp.status_code == 403


# ============= Update workspace =============


@pytest.mark.asyncio
async def test_update_workspace_as_admin(admin_client, ws_alpha):
    """Admin can update workspace metadata."""
    resp = await admin_client.patch(
        _url(ws_alpha["workspace_id"]),
        json={"workspace_description": "Updated by admin"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["workspace_description"] == "Updated by admin"


@pytest.mark.asyncio
async def test_update_workspace_as_editor_forbidden(editor_client, ws_alpha):
    """Editor cannot update workspace (requires admin+)."""
    resp = await editor_client.patch(
        _url(ws_alpha["workspace_id"]),
        json={"workspace_description": "Should fail"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_update_workspace_as_guest_forbidden(guest_client, ws_alpha):
    """Guest cannot update workspace."""
    resp = await guest_client.patch(
        _url(ws_alpha["workspace_id"]),
        json={"workspace_description": "Should fail"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_update_workspace_as_outsider_forbidden(outsider_client, ws_alpha):
    """Outsider cannot update workspace."""
    resp = await outsider_client.patch(
        _url(ws_alpha["workspace_id"]),
        json={"workspace_description": "Should fail"},
    )
    assert resp.status_code == 403


# ============= Delete workspace =============


@pytest.mark.asyncio
async def test_delete_workspace_as_admin_forbidden(admin_client, ws_alpha):
    """Admin cannot delete workspace (requires owner)."""
    resp = await admin_client.delete(_url(ws_alpha["workspace_id"]))
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_delete_workspace_as_editor_forbidden(editor_client, ws_alpha):
    """Editor cannot delete workspace."""
    resp = await editor_client.delete(_url(ws_alpha["workspace_id"]))
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_delete_workspace_as_guest_forbidden(guest_client, ws_alpha):
    """Guest cannot delete workspace."""
    resp = await guest_client.delete(_url(ws_alpha["workspace_id"]))
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_delete_workspace_as_outsider_forbidden(outsider_client, ws_alpha):
    """Outsider cannot delete workspace."""
    resp = await outsider_client.delete(_url(ws_alpha["workspace_id"]))
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_delete_workspace_as_owner(owner_client):
    """Owner can delete a workspace.

    Uses a throwaway workspace to avoid destroying shared fixtures.
    """
    # Create a workspace first
    create_resp = await owner_client.post(
        _url(),
        json={"workspace_name": "Workspace To Delete"},
    )
    assert create_resp.status_code == 201
    ws_id = create_resp.json()["data"]["workspace_id"]

    # Owner deletes it
    del_resp = await owner_client.delete(_url(ws_id))
    assert del_resp.status_code == 200

    # Verify it's gone
    get_resp = await owner_client.get(_url(ws_id))
    assert get_resp.status_code == 404


# ============= Delete a system workspace (global owner only) =============


@pytest_asyncio.fixture
async def system_ws(async_session_factory, roles, test_users):
    """A throwaway system workspace with two workspace owners.

    One owner holds the global editor role (the first uploader of an
    instrument), the other is the global admin of ``test_users``. Neither is
    a global owner.
    """
    now = datetime.now(timezone.utc)
    workspace_id = gen_id()
    async with async_session_factory() as session:
        uploader = User(
            email=f"uploader-{workspace_id}@test.com",
            username=f"uploader_{workspace_id}",
            hashed_password="123456",
            is_active=True,
            is_verified=False,
            role_id=roles["editor"].role_id,
        )
        session.add(uploader)
        session.add(
            Workspace(
                workspace_id=workspace_id,
                workspace_name=f"Acquisitions delete-{workspace_id}",
                workspace_status="active",
                is_system=True,
                workspace_utc_created=now,
                workspace_utc_modified=now,
            )
        )
        await session.flush()
        for user_id in (uploader.id, test_users["admin"].id):
            session.add(
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=workspace_id,
                    user_id=user_id,
                    workspace_role="owner",
                    granted_at=now,
                    granted_by=user_id,
                )
            )
        await session.commit()
        await session.refresh(uploader)
    yield {"workspace_id": workspace_id, "uploader": uploader}
    async with async_session_factory() as session:
        workspace = await session.get(Workspace, workspace_id)
        if workspace is not None:
            await session.delete(workspace)
        await session.delete(await session.get(User, uploader.id))
        await session.commit()


def _client_for(user, create_jwt_auth_token) -> AsyncClient:
    from mascope_backend.app.fast import fast

    return AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: create_jwt_auth_token(user)},
    )


@pytest.mark.asyncio
async def test_delete_system_workspace_as_workspace_owner_forbidden(
    system_ws, create_jwt_auth_token, owner_client
):
    """A workspace owner who is not a global owner cannot delete a system one."""
    ws_id = system_ws["workspace_id"]
    async with _client_for(system_ws["uploader"], create_jwt_auth_token) as client:
        resp = await client.delete(_url(ws_id))
    assert resp.status_code == 403

    assert (await owner_client.get(_url(ws_id))).status_code == 200


@pytest.mark.asyncio
async def test_delete_system_workspace_as_global_admin_forbidden(
    system_ws, admin_client, owner_client
):
    """A global admin is refused too, even as the workspace's owner."""
    ws_id = system_ws["workspace_id"]
    resp = await admin_client.delete(_url(ws_id))
    assert resp.status_code == 403

    assert (await owner_client.get(_url(ws_id))).status_code == 200


@pytest.mark.asyncio
async def test_delete_ordinary_workspace_as_workspace_owner(editor_client):
    """The system-workspace guard leaves an ordinary workspace to its owner.

    A global editor creates a workspace, becomes its owner, and deletes it.
    """
    create_resp = await editor_client.post(
        _url(), json={"workspace_name": "Editor Workspace To Delete"}
    )
    assert create_resp.status_code == 201
    ws_id = create_resp.json()["data"]["workspace_id"]

    del_resp = await editor_client.delete(_url(ws_id))
    assert del_resp.status_code == 200


@pytest.mark.asyncio
async def test_delete_system_workspace_as_global_owner(system_ws, owner_client):
    """A global owner can delete a system workspace."""
    ws_id = system_ws["workspace_id"]
    resp = await owner_client.delete(_url(ws_id))
    assert resp.status_code == 200

    assert (await owner_client.get(_url(ws_id))).status_code == 404


# ============= my_role annotation on the listing =============


@pytest.mark.asyncio
async def test_list_workspaces_reports_my_role(guest_client, ws_alpha):
    """Each record carries the caller's own role in that workspace.

    ``ws_alpha`` gives every standard test user a workspace role matching their
    global role name, so the guest client is a workspace guest there.
    """
    resp = await guest_client.get(_url())
    assert resp.status_code == 200

    record = next(
        w for w in resp.json()["data"] if w["workspace_id"] == ws_alpha["workspace_id"]
    )
    assert record["my_role"] == "guest"


@pytest.mark.asyncio
async def test_list_workspaces_my_role_differs_from_global_role(
    acq_admin_client, acquisitions_workspace
):
    """``my_role`` reports the workspace role, not the global one.

    ``acq_admin_user`` is a global *editor* who is an *admin* of the
    Acquisitions workspace. A client gating the calibration controls reads this
    field, so the two must not be conflated.
    """
    resp = await acq_admin_client.get(_url())
    assert resp.status_code == 200

    record = next(
        w for w in resp.json()["data"] if w["workspace_id"] == acquisitions_workspace
    )
    assert record["my_role"] == "admin"


@pytest.mark.asyncio
async def test_list_workspaces_my_role_owner_for_superuser(
    owner_client, ws_beta, acquisitions_workspace
):
    """A superuser reports ``owner`` everywhere, matching what _enforce grants.

    ``acquisitions_workspace`` has no members at all, so it pins the part that
    is not a tautology: the field is the *effective* role, reported without a
    membership row behind it, not a literal read of one.
    """
    resp = await owner_client.get(_url())
    assert resp.status_code == 200

    data = resp.json()["data"]
    for record in data:
        assert record["my_role"] == "owner"

    unmembered = next(w for w in data if w["workspace_id"] == acquisitions_workspace)
    assert unmembered["is_member"] is False
    assert unmembered["my_role"] == "owner"


@pytest.mark.asyncio
async def test_list_workspaces_omits_my_role_for_unjoined_workspace(
    admin_client, ws_alpha, acquisitions_workspace
):
    """A global admin gets no ``my_role`` for a workspace they have not joined.

    ``admin_client`` is a global admin (not a superuser) and a workspace admin
    of Alpha, with no membership of the Acquisitions workspace - which is
    therefore absent from the listing entirely, ``my_role`` and all. This is
    exactly why the client helpers read ``my_role`` *or* the global role for a
    file-level action rather than ``my_role`` alone: the global bypass leaves no
    trace in this field.
    """
    resp = await admin_client.get(_url())
    assert resp.status_code == 200

    by_id = {w["workspace_id"]: w for w in resp.json()["data"]}
    assert by_id[ws_alpha["workspace_id"]]["my_role"] == "admin"
    assert acquisitions_workspace not in by_id


@pytest.mark.asyncio
async def test_list_workspaces_reports_instrument_for_acquisitions(
    owner_client, ws_alpha, acquisitions_workspace
):
    """An acquisition workspace names the instrument whose files it holds.

    The client matches on this instead of rebuilding
    ``ACQUISITION_NAME_PREFIX`` itself. Asserted against a superuser so both
    sides are in one listing: the acquisition workspace names its instrument,
    and a user-created one reports ``None`` so the two cannot be confused.
    """
    resp = await owner_client.get(_url())
    assert resp.status_code == 200

    by_id = {w["workspace_id"]: w for w in resp.json()["data"]}
    assert by_id[acquisitions_workspace]["instrument"] == "test-orbion"
    assert by_id[ws_alpha["workspace_id"]]["instrument"] is None
