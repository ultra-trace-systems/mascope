import ipaddress

from fastapi import APIRouter, Body, Depends, Path, Request

from mascope_backend.api.lib.rate_limit import client_ip, rate_limit
from mascope_backend.api.new.auth.dependencies import editor_user
from mascope_backend.api.new.auth.mfa.reauth import require_recent_mfa
from mascope_backend.api.new.auth.pairing.schemas import (
    USER_CODE_MAX_LENGTH,
    PairingApproveRequest,
    PairingPendingResponse,
    PairingPollRequest,
    PairingStartRequest,
    normalize_user_code,
)
from mascope_backend.api.new.auth.pairing.service import (
    approve_pairing,
    poll_pairing,
    read_pairing,
    start_pairing,
)


# Agent device-pairing routes, nested under /api/auth (see auth/routes.py).
# `start` and `poll` are unauthenticated by design (the agent has no
# credentials yet) and rate-limited per client IP; the token is only ever
# created in `approve`, which requires an authenticated editor. The read of a
# pending pairing sits behind the same checks as `approve`.
pairing_router = APIRouter(prefix="/pairing")


def _requested_from(request: Request) -> str | None:
    """Client address for the pairing audit log, always an address or None.

    :func:`client_ip` trusts ``X-Real-IP``, which nginx overwrites; where the
    backend is reached without it, a client could put any string there and
    have it recorded as where the pairing was asked for. Anything that does
    not parse as an address falls back to the peer address.

    :param request: Incoming request.
    :return: The client address, or None when neither source is one.
    """
    for candidate in (client_ip(request), request.client and request.client.host):
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            continue
    return None


@pairing_router.post(
    "/start",
    name="auth:pairing.start",
    dependencies=[Depends(rate_limit(times=10, seconds=60, scope="pairing-start"))],
)
async def pairing_start_route(
    request: Request,
    pairing_start_request: PairingStartRequest = Body(...),
):
    """
    Start a pairing: returns a short user code (displayed by the agent)
    and a secret device code (used by the agent to poll).
    """
    return await start_pairing(
        service_name=pairing_start_request.service_name,
        machine_name=pairing_start_request.machine_name,
        instrument=pairing_start_request.instrument,
        agent_version=pairing_start_request.agent_version,
        requested_from=_requested_from(request),
    )


@pairing_router.post(
    "/poll",
    name="auth:pairing.poll",
    dependencies=[Depends(rate_limit(times=30, seconds=60, scope="pairing-poll"))],
)
async def pairing_poll_route(
    pairing_poll_request: PairingPollRequest = Body(...),
):
    """
    Poll a pairing by device code. Returns pending/approved/expired;
    on approval the access token is returned exactly once.
    """
    return await poll_pairing(device_code=pairing_poll_request.device_code)


@pairing_router.post("/approve", name="auth:pairing.approve")
async def pairing_approve_route(
    pairing_approve_request: PairingApproveRequest = Body(...),
    user=Depends(editor_user),
):
    """
    Approve a pairing code: creates a new access token for the approving
    user and the pairing's service, without revoking existing tokens.
    Requires the editor role or higher.

    Like the regenerate route, this mints a 360-day credential, so an account
    with a second factor must have presented a code recently. Approving is the
    one step in pairing that a person performs from a session, which makes it
    the step where that check belongs.
    """
    await require_recent_mfa(user)

    return await approve_pairing(user=user, user_code=pairing_approve_request.user_code)


@pairing_router.get(
    "/{user_code}",
    name="auth:pairing.read",
    response_model=PairingPendingResponse,
    responses={
        401: {"description": "No session."},
        403: {
            "description": "Below the editor role, or a second factor is owed "
            "(detail code `mfa_reauth_required`)."
        },
        404: {"description": "Pairing code not found or expired."},
        409: {"description": "This pairing code has already been approved."},
    },
)
async def pairing_read_route(
    user_code: str = Path(..., max_length=USER_CODE_MAX_LENGTH),
    user=Depends(editor_user),
):
    """
    Read a pending pairing before approving it: the service, what the
    requesting machine reported about itself (machine, instrument, version),
    and what the server recorded on its own (the address the pairing was
    started from and when). Never the device code or a token.

    Behind the same checks as approve, the editor role and a recent second
    factor, and a code answers here exactly as approve answers it. So it adds
    no limiter of its own: it sits in the edge's auth zone beside approve and
    tells an editor nothing approving the code would not.
    """
    await require_recent_mfa(user)

    return await read_pairing(user_code=normalize_user_code(user_code))
