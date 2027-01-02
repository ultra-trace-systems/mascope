"""
Sign-in and sign-out for the web session.

These replace ``fastapi_users.get_auth_router``, which mints the session in the
same request that checks the password. An account holding a second factor must
not receive a session cookie until that factor is presented, so login here
either completes exactly as the library's does (no second factor) or returns a
pending token and no session at all.

That ordering is what keeps the rest of the application untouched: every
surface that trusts the session cookie - the role dependencies, Socket.IO -
sees a cookie only after both steps passed, so none of them needs a second
factor check of its own.

Logout is the library's implementation, restated here rather than mounted from
a second router so that both halves of the session's lifecycle read together.
It ends the session on the server as well as in the browser
(``SessionJWTStrategy.destroy_token``), so a copy of the cookie stops working.
It also signs out the tab's socket, which login authenticated from the same
``X-SID`` header: clearing the cookie alone left the socket in its rooms, its
session still naming the account. The cookie is the browser's, so the
browser's other tabs are signed out with it, and their sockets go too: every
socket the ending token authenticated (:func:`sign_out_session`).
"""

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from fastapi_users.authentication import Strategy
from fastapi_users.router.common import ErrorCode

from mascope_backend.accounts import ACCOUNT_TYPE_MACHINE
from mascope_backend.api.lib.rate_limit import enforce_login_rate_limit
from mascope_backend.api.new.auth import (
    auth_backend_jwt,
    fastapi_users,
    get_enabled_backends,
)
from mascope_backend.api.new.auth.mfa.cookie import set_pending_cookie
from mascope_backend.api.new.auth.mfa.pending import create_pending_token
from mascope_backend.api.new.auth.turnstile import TOKEN_FIELD, verify_turnstile
from mascope_backend.api.new.users.user_manager.dependencies import get_user_manager
from mascope_backend.api.new.users.user_manager.service import UserManager
from mascope_backend.db import User, release_request_session
from mascope_backend.runtime import runtime
from mascope_backend.socket.eviction import sign_out_session


login_router = APIRouter()

# Sign-in attempts one account may spend in a window, from any number of
# addresses (the per-address limit is the router's, api/new/auth/routes.py).
LOGIN_ACCOUNT_TIMES = 15
LOGIN_ACCOUNT_SECONDS = 300

# Credentials are chosen by get_enabled_backends, as on every other
# authenticated route. Without it fastapi-users tries each backend in turn, so a
# bare API token would authenticate here with no X-Service-Name or token_access
# check; logout is not token_access, so a token is refused with 401 instead.
_current_user_token = fastapi_users.authenticator.current_user_token(
    active=True, verified=False, get_enabled_backends=get_enabled_backends
)


@login_router.post("/login", name="auth:jwt.login")
async def login_route(
    request: Request,
    credentials: OAuth2PasswordRequestForm = Depends(),
    user_manager: UserManager = Depends(get_user_manager),
    strategy: Strategy[User, int] = Depends(auth_backend_jwt.get_strategy),
    turnstile_token: str | None = Form(None, alias=TOKEN_FIELD),
):
    """
    Verify credentials and either open a session or ask for a second factor.

    :param request: The incoming request.
    :param credentials: Submitted username and password.
    :param user_manager: User manager, for authentication and its login hook.
    :param strategy: Session token strategy for the cookie backend.
    :param turnstile_token: The Turnstile widget's token, when the site has
        Turnstile on (see api/new/auth/turnstile.py).
    :raises HTTPException: 400 when the credentials are wrong or the account is
        inactive - the same response the library gives, so a caller cannot tell
        the two apart. 400 or 503 when the site's Turnstile check stops the
        sign-in, which it does before the password is looked at. 429 when
        the account has spent its sign-in attempts.
    :return: The transport's session response, or a 200 marking that a code is
        still owed.
    """
    # Before authenticate(): a sign-in without a solved challenge must not get
    # as far as a password guess.
    await verify_turnstile(request, turnstile_token)

    # After the check: a request it refused must not spend the account's
    # attempts, or a client solving no challenge could lock the account out.
    await enforce_login_rate_limit(
        credentials.username,
        times=LOGIN_ACCOUNT_TIMES,
        seconds=LOGIN_ACCOUNT_SECONDS,
    )

    user = await user_manager.authenticate(credentials)

    # A machine account is refused with the same response as bad credentials: it
    # holds no password anyone knows, so authenticate() already fails, but the
    # explicit check states the rule and keeps it true if that ever changes. A
    # machine account authenticates only through its service bearer token, never
    # an interactive session.
    if user is None or not user.is_active or user.account_type == ACCOUNT_TYPE_MACHINE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ErrorCode.LOGIN_BAD_CREDENTIALS,
        )

    if user.mfa_enabled:
        # No session yet, and no `on_after_login`: the login is not finished, so
        # nothing that hook does (socket authentication, service tokens,
        # clearing the login rate limit) may happen on the strength of a
        # password alone.
        runtime.logger.debug(f"Second factor required for user {user.username}")
        response = JSONResponse(
            status_code=status.HTTP_200_OK, content={"mfa_required": True}
        )
        set_pending_cookie(response, create_pending_token(user.id))
        return response

    response = await auth_backend_jwt.login(strategy, user)
    await user_manager.on_after_login(user, request, response)
    return response


@login_router.post("/logout", name="auth:jwt.logout")
async def logout_route(
    request: Request,
    user_token: tuple[User, str] = Depends(_current_user_token),
    strategy: Strategy[User, int] = Depends(auth_backend_jwt.get_strategy),
):
    """
    End the current session, and the socket sessions it authenticated.

    :param request: The incoming request; its ``X-SID`` names the tab's socket.
    :param user_token: The authenticated user and their session token.
    :param strategy: Session token strategy for the cookie backend.
    :raises SessionCheckUnavailableException: 503 when Redis is out of reach,
        so the session could not be ended. The cookie is kept: clearing it
        would look like a sign-out while a copy of it still worked.
    :return: The transport's logout response, which clears the cookie.
    """
    user, token = user_token
    # Ending the session waits for Redis: not with a database permit.
    await release_request_session(request)
    response = await auth_backend_jwt.logout(strategy, user, token)
    await sign_out_session(
        user.id, strategy.issued_at(token), request.headers.get("x-sid")
    )
    return response
