"""
Authentication backend configuration for Mascope Server.

This file configures the authentication backends used in the FastAPI Users implementation.
It defines the cookie transport and JWT strategy for mascope web-based interface,
and bearer transport with database access tokens for the mascope_sdk jupyter library authentication.
"""

from fastapi import HTTPException, Request, status
from fastapi_users.authentication import (
    AuthenticationBackend,
)
from rich.pretty import pretty_repr

from mascope_backend.api.new.auth.access_token.service_routes import (
    service_may_call,
)
from mascope_backend.api.new.auth.access_token.util import (
    resolve_token_context,
)
from mascope_backend.api.new.auth.access_token.validation import (
    agent_version_from_header,
    ensure_device_bound,
    ensure_device_token_fresh,
    touch_device_last_seen,
)
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.auth.strategies import (
    get_database_strategy,
    get_jwt_strategy,
)
from mascope_backend.api.new.auth.transports import (
    access_token_transport,
    cookie_transport,
)
from mascope_backend.runtime import runtime


# Cookie-based authentication for the web app
auth_backend_jwt = AuthenticationBackend(
    name="jwt",
    transport=cookie_transport,
    get_strategy=get_jwt_strategy,
)

# Access token-based authentication for Jupyter server/API access
auth_backend_access_token = AuthenticationBackend(
    name="access-token",
    transport=access_token_transport,
    get_strategy=get_database_strategy,
)


async def get_enabled_backends(request: Request) -> list[AuthenticationBackend]:
    """
    Determines the appropriate authentication backend to use based on the request's credentials.

    Authentication options:
    - Cookie-based JWT: Used for the Mascope web application. If the auth cookie
      (`auth_settings.COOKIE_NAME`) is present, this backend is selected.
    - Access token-based authentication: Intended for Jupyter server or external API access. Enabled if an 'Authorization' header with a Bearer token is found, but the auth cookie is absent.

    If neither of these conditions is met:
    - Logs an error and defaults to the cookie-based JWT backend.

    :param request: The incoming HTTP request to inspect for authentication headers or cookies.
    :type request: Request
    :return: A list containing the selected authentication backend.
    :rtype: list[AuthenticationBackend]
    """
    # Debug: Inspecting request details for determining authentication method
    runtime.logger.trace(f"Request scope:\n{pretty_repr(request.scope)}")
    runtime.logger.trace(f"Request headers:\n{pretty_repr(dict(request.headers))}")

    cookie_auth = request.cookies.get(auth_settings.COOKIE_NAME)
    auth_header = request.headers.get("authorization")
    request_service_name = request.headers.get("x-service-name")

    # Access the route function (endpoint handler)
    route_func = request.scope.get("endpoint")

    # Cookie-based JWT for Mascope web app access
    if cookie_auth:
        runtime.logger.debug("Using web application authentication.")
        return [auth_backend_jwt]

    # Access token-based authentication(mascope_sdk Jupyter lib, file_converter service)
    if auth_header and not cookie_auth:
        try:
            token = auth_header.split(" ")[1]
        except IndexError as e:
            # 401-class client condition; the raised HTTPException is logged by
            # the exception pipeline - this line only adds server-side detail.
            runtime.logger.info("Malformed Authorization header. Token missing.")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized: Missing access token",
            ) from e

        # One row read per token per cache window instead of per request. The
        # converter issues several bearer requests per file and one per upload
        # chunk, and this lookup takes no admission-control permit (see
        # mascope_backend.db), so it was unbounded concurrent database work on
        # the hottest path in the system.
        #
        # Caching it defers no revocation: the auth backend selected below
        # still reads the token row and its expiry on every request, so a
        # deleted or expired token is refused now, as before. See
        # access_token.cache.get_auth_context.
        (
            token_service_name,
            token_device_id,
            token_created_at,
        ) = await resolve_token_context(token, auth_settings.access_token)

        if token_service_name != request_service_name:
            runtime.logger.info(
                f"Token service name '{token_service_name}' "
                f"mismatch request service name '{request_service_name}'. "
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=(
                    "Unauthorized. The provided token is not authorized for this service. "
                    "Please try to refresh the token."
                ),
            )

        # The service the token was minted for, which the header has just been
        # checked against: the access log names it, so an agent's requests
        # (ai-agent, the File Agent, ...) are told apart from a notebook's
        # under the same account. Set before the device policy and the route
        # check, so a token either of them refuses is attributed as well. The
        # token row's expiry is checked later, by the access-token strategy,
        # so an expired or revoked token still in the cache is logged under
        # its service too, then refused.
        request.state.token_service_name = token_service_name

        # Device policy for agent tokens: refuse unbound ones when the
        # deployment requires paired devices, refuse a device token past its
        # short lifetime, and record when a bound device was last seen. All
        # no-ops for non-agent services.
        ensure_device_bound(token_service_name, token_device_id)
        ensure_device_token_fresh(token_service_name, token_device_id, token_created_at)
        if token_device_id is not None:
            await touch_device_last_seen(
                token_device_id,
                agent_version=agent_version_from_header(
                    request.headers.get("x-agent-version")
                ),
            )

        # The authenticated device binding, for routes that attribute an action
        # to the machine behind it. Recorded here so they read the value this
        # layer already validated rather than re-parsing the header: only the
        # bearer path sets it, so a cookie-authenticated request carrying a
        # stray Authorization header stays unattributed.
        request.state.token_device_id = token_device_id

        # Check if the endpoint allows for token access, and, where it is
        # narrowed to some services (api_route's token_access=("...",)), for
        # this token's service. A route stamped without the narrowing (the tus
        # upload routes) has no token_services and is not narrowed by it.
        token_services = getattr(route_func, "token_services", None)
        if hasattr(route_func, "token_access") and route_func.token_access:
            if token_services is not None and token_service_name not in token_services:
                runtime.logger.info(
                    f"This endpoint is not configured for {token_service_name} "
                    f"access, only for {', '.join(sorted(token_services))}."
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Access denied. Resource is not available, please contact your administrator.",
                )
            # The same question from the token's side: a service with a list
            # of routes of its own (SERVICE_ROUTES) reaches no other.
            if not service_may_call(
                token_service_name, request.app, request.method, route_func
            ):
                runtime.logger.info(
                    f"This endpoint is not among the routes of {token_service_name}."
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Access denied. Resource is not available, please contact your administrator.",
                )
            runtime.logger.debug(f"Using {token_service_name} authentication protocol.")
            return [auth_backend_access_token]
        else:
            runtime.logger.info(
                f"This endpoint is not configured for {token_service_name} access."
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Access denied. Resource is not available, please contact your administrator.",
            )

    # No valid authentication credentials found - routine for expired sessions
    # and unauthenticated probes; the raised 401 is logged by the pipeline.
    runtime.logger.info("Request did not contain a valid authentication credentials.")
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized. Please log in through Mascope web interface or provide a valid API token.",
    )
