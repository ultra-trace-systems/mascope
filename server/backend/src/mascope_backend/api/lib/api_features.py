import inspect
from collections import deque
from collections.abc import AsyncGenerator, Generator, Iterator
from functools import wraps
from typing import Any, Callable

import numpy as np
from fastapi import params
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from rich.pretty import pretty_repr

from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    ResponseRenderError,
    api_error_body,
    compose_user_message,
    handle_exception,
    process_exception,
)
from mascope_backend.api.lib.utils import beautify_func_name, handle_reloads
from mascope_backend.db.id import gen_id
from mascope_backend.json_safe import (
    NUMPY_JSON_SCALARS,
    is_numpy_json_scalar,
    non_finite_paths,
    non_finite_to_none,
)
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import (
    UserNotification,
    handle_notifications,
)
from mascope_runtime.logging import SENTRY_FINGERPRINT


# The most paths the non-finite WARNING lists; the rest are only counted.
_MAX_NON_FINITE_PATHS = 10


def _describe_non_finite(content: Any) -> str:
    """
    Say where a response body holds non-finite floats, for the log.

    :param content: The JSON-shaped body.
    :type content: Any
    :return: The paths with their counts, the most frequent first, such as
        ``data[].height (3), data[].area (1)``; at most
        ``_MAX_NON_FINITE_PATHS`` of them, then how many were left out.
    :rtype: str
    """
    paths = non_finite_paths(content)
    listed = ", ".join(
        f"{path} ({count})" for path, count in paths.most_common(_MAX_NON_FINITE_PATHS)
    )
    left_out = len(paths) - _MAX_NON_FINITE_PATHS
    return f"{listed} and {left_out} more" if left_out > 0 else listed


class NanSafeJSONResponse(JSONResponse):
    """
    The JSON response of an ``@api_route``: strict, unless a float is not.

    Starlette renders with ``allow_nan=False``, since NaN and +/-Infinity have
    no JSON representation, so one of them anywhere in a payload raises
    ValueError and loses the whole response. The body is rendered strictly
    first. Only when that raises ValueError is it rendered again with every
    non-finite float mapped to ``null`` (``non_finite_to_none``, which leaves
    text such as a formula "NaN" alone), and a WARNING, fingerprinted per
    route, names the route and the fields that held them, with a count for
    each: a route that sends them has left a missing value undecided, and
    should return None for it itself.

    A payload that fails the second render too is broken in some other way -
    a NaN dict key, text that cannot be encoded as UTF-8 - and that error
    propagates.
    """

    def __init__(self, content: Any, *, route: str, **kwargs) -> None:
        # Set before super().__init__, which renders the body.
        self.route = route
        super().__init__(content, **kwargs)

    def render(self, content: Any) -> bytes:
        try:
            return super().render(content)
        except ValueError:
            body = super().render(non_finite_to_none(content))
        runtime.logger.bind(
            **{SENTRY_FINGERPRINT: [f"route-non-finite:{self.route}"]}
        ).warning(
            f"Route {self.route} returned non-finite floats (NaN or Infinity), "
            "which JSON cannot carry; they were sent as null: "
            f"{_describe_non_finite(content)}"
        )
        return body


class ClosingStreamingResponse(StreamingResponse):
    """
    A streamed response that closes the generator it sends from when the
    response ends, however it ends: sent in full, failed, or cut off by a
    client that hangs up.

    Starlette stops asking a body for pieces when its client goes away and
    leaves the generator suspended where it last yielded. Nothing else closes
    it. It is unreachable but sits in a reference cycle, so it is not freed
    with the request, and whatever it holds open inside a ``with`` - a raw
    file's reader, a database session - stays open until the cyclic collector
    next runs. A download of hundreds of megabytes is the request a client is
    likeliest to cancel.

    Closed in a ``finally`` around the whole response rather than in a
    background task, which Starlette skips when the response is cancelled
    from outside. By then no piece is being read: Starlette reads each piece
    of a synchronous generator in a worker thread and waits for it to return
    even when it is cancelled, and a cancelled asynchronous one has stopped
    where it awaited.

    :param content: The body's pieces, as a generator: a synchronous one,
        whose ``close()`` is what this calls, or an asynchronous one, whose
        ``aclose()`` it awaits. Another iterator has neither and would fail
        once the response has gone out.
    """

    def __init__(self, content: Generator | AsyncGenerator, **kwargs) -> None:
        super().__init__(content, **kwargs)
        self._content = content

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            if isinstance(self._content, AsyncGenerator):
                await self._content.aclose()
            else:
                self._content.close()


def _numpy_item(value: Any) -> Any:
    """
    How ``jsonable_encoder``'s second attempt converts a numpy scalar.

    A numpy number or boolean becomes its Python value. A ``timedelta64``,
    which numpy files under ``np.signedinteger``, is refused as the first
    attempt refused it, rather than sent as an integer of nanoseconds.

    :param value: A numpy scalar the encoder met.
    :type value: Any
    :raises ValueError: ``value`` is not a numpy number or boolean.
    :return: Its Python value.
    :rtype: Any
    """
    if not is_numpy_json_scalar(value):
        raise ValueError(f"{type(value).__name__} is not a numpy number or boolean")
    return value.item()


def _numpy_fallback(value: Any) -> Any:
    """
    How a pydantic model's dump converts a numpy scalar on the second attempt.

    pydantic calls it for a value it cannot serialize, and serializes what it
    returns in its place. A numpy number or boolean becomes its Python value.
    Anything else is refused, as the first attempt refused it, and so is a
    number whose ``.item()`` is numpy again (``longdouble``), which pydantic
    would hand back here without end.

    :param value: A value a model held that pydantic cannot serialize.
    :type value: Any
    :raises TypeError: ``value`` is not a numpy number or boolean with a
        Python value.
    :return: Its Python value.
    :rtype: Any
    """
    if is_numpy_json_scalar(value):
        python = value.item()
        if not isinstance(python, np.generic):
            return python
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def _dump_model(model: BaseModel) -> Any:
    """
    Dump a pydantic model to JSON-shaped data with numpy scalars converted.

    ``jsonable_encoder`` dumps a model with ``model_dump(mode="json")`` before
    its ``custom_encoder`` sees anything inside, so pydantic refuses a numpy
    scalar in an ``Any`` field there. This is the same dump, with the
    arguments ``jsonable_encoder`` passes when ``_json_response`` calls it,
    and :func:`_numpy_fallback` for what pydantic cannot serialize. A model
    that holds no numpy scalar comes out as the encoder makes it.

    :param model: A model in a response body.
    :type model: BaseModel
    :return: Its JSON-shaped data.
    :rtype: Any
    """
    return model.model_dump(mode="json", by_alias=True, fallback=_numpy_fallback)


# Any other numpy scalar is left for the encoder to refuse. A model is dumped
# here rather than by the encoder, which would refuse a numpy scalar inside it.
_NUMPY_SCALARS: dict[Any, Callable[[Any], Any]] = {
    **dict.fromkeys(NUMPY_JSON_SCALARS, _numpy_item),
    BaseModel: _dump_model,
}


def _holds_iterator(value: Any) -> bool:
    """
    Whether a response body holds a one-shot iterator, such as a generator.

    ``jsonable_encoder`` consumes one as it encodes it, so after a first pass
    that failed partway, a second pass would encode only what is left and
    answer with rows missing. Walks dict values, lists, tuples, sets and
    deques, the containers the encoder walks itself.

    :param value: The response body, before JSON encoding.
    :type value: Any
    :return: ``True`` if an iterator is anywhere in the body.
    :rtype: bool
    """
    if isinstance(value, Iterator):
        return True
    if isinstance(value, dict):
        return any(_holds_iterator(item) for item in value.values())
    if isinstance(value, (list, tuple, set, frozenset, deque)):
        return any(_holds_iterator(item) for item in value)
    return False


def _json_response(
    content: Any, status_code: int, headers: dict[str, str], route: str
) -> JSONResponse:
    """
    Render a route's response body as JSON.

    ``jsonable_encoder`` refuses a numpy number or boolean that is not a
    ``float64`` (a ``float32``, an ``int64``, a ``bool_``) with a ValueError,
    which would lose the whole answer. Only then is the body encoded once
    more with every numpy number and boolean converted to its Python value,
    and one WARNING names the route, fingerprinted per route; an answer that
    encodes today takes the same single pass it always has. A ``float32`` NaN
    converted that way is a plain float NaN, which ``NanSafeJSONResponse``
    sends as ``null`` with its own warning. A body that holds an iterator,
    such as a generator, is not encoded again: the first pass has consumed
    part of it, and the second would answer with rows missing, so it fails as
    it always has. A numpy date, duration, bytes or void value is not
    converted (:func:`~mascope_backend.json_safe.is_numpy_json_scalar`): the
    second pass refuses it too, and the answer fails as any other value JSON
    cannot carry, with no numpy-scalar WARNING. A pydantic model, which the
    encoder dumps before it looks inside, is dumped on the second pass by
    :func:`_dump_model`, so a numpy number or boolean in one of its fields is
    converted too.

    :param content: The response body, before JSON encoding.
    :type content: Any
    :param status_code: HTTP status of the response.
    :type status_code: int
    :param headers: Extra response headers.
    :type headers: dict[str, str]
    :param route: The route's qualified name, for the log.
    :type route: str
    :raises ResponseRenderError: The body cannot be rendered, whatever the
        encoder raised.
    :return: The rendered response.
    :rtype: JSONResponse
    """
    converted = False
    try:
        try:
            encoded = jsonable_encoder(content)
        except ValueError:
            if _holds_iterator(content):
                raise
            encoded = jsonable_encoder(content, custom_encoder=_NUMPY_SCALARS)
            converted = True
        response = NanSafeJSONResponse(
            content=encoded,
            status_code=status_code,
            headers=headers,
            route=route,
        )
    except Exception as e:
        raise ResponseRenderError(
            f"Response of {route} could not be rendered as JSON: {e}"
        ) from e
    if converted:
        runtime.logger.bind(
            **{SENTRY_FINGERPRINT: [f"route-numpy-scalar:{route}"]}
        ).warning(
            f"Route {route} returned numpy scalars, which JSON cannot carry; "
            "they were sent as Python values. Convert them where the answer "
            "is built"
        )
    return response


def _binds_auth_dependency(param: inspect.Parameter) -> bool:
    """
    Whether a route parameter binds a FastAPI dependency, in either of the
    styles FastAPI accepts: a ``Depends(...)`` default value
    (``user=Depends(guest_user)``) or ``Annotated`` metadata
    (``user: Annotated[User, Depends(guest_user)]``).

    Note: the ``Annotated`` check inspects the evaluated annotation object;
    under ``from __future__ import annotations`` (string annotations) it cannot
    see the metadata and the guard rejects the route. That failure is loud and
    at import time - fail closed, never silently unauthenticated.

    :param param: The ``user`` parameter from the route handler's signature.
    :return: ``True`` if an auth dependency is bound to the parameter.
    """
    if isinstance(param.default, params.Depends):
        return True
    return any(
        isinstance(meta, params.Depends)
        for meta in getattr(param.annotation, "__metadata__", ())
    )


def api_controller():
    """
    A decorator for controller functions to handle exceptions and standardize error responses.

    This decorator wraps a controller function, catches any exceptions thrown during its execution.
    If an ApiException is caught (meaning that some other controller was called and it has already
    raised the processed ApiException), it is re-raised to be handled by FastAPI's exception handlers.
    For non-processed exceptions, an ApiException is raised with a custom or default error
    message, providing additional context about where the error occurred.

    :return: The decorated controller function wrapped in a try-except block for exception handling
    :rtype: Callable
    """

    def decorator(func: Callable):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            try:
                return await func(*args, **kwargs)
            except ApiException as e:
                # Handle already processed exceptions
                if e.status_code == 200:
                    # General warning
                    context_message = (
                        f"Warning during {beautify_func_name(func.__name__)}"
                    )
                elif e.status_code == 207:
                    # Batch multi-status response, partial success
                    context_message = (
                        f"Partially succeeded to {beautify_func_name(func.__name__)}"
                    )
                else:
                    # Error cases
                    context_message = f"Failed to {beautify_func_name(func.__name__)}"

                user_message = compose_user_message(context_message, e.user_message)

                raise ApiException(user_message, e.tech_message, e.status_code) from e
            except Exception as e:
                context_message = f"Failed to {beautify_func_name(func.__name__)}"
                api_exc = process_exception(e, context_message)

                raise api_exc from e

        return wrapper

    return decorator


def _token_access_settings(
    route_name: str, token_access: bool | tuple[str, ...]
) -> tuple[bool, frozenset[str] | None]:
    """
    Split ``api_route``'s ``token_access`` into the two endpoint attributes.

    ``token_access`` stays a plain bool, so everything that asks whether a
    route takes a token at all (the OpenAPI document, the coverage tests) keeps
    reading it as before. ``token_services`` is ``None`` for a route open to
    every allowed service's token, or the services it is narrowed to, which
    ``get_enabled_backends`` enforces.

    :param route_name: The handler's name, for the configuration error.
    :param token_access: ``api_route``'s argument.
    :return: ``(token_access, token_services)``.
    :raises ValueError: For an empty or a bare-string service list, or a
        service no token can be minted for, which would leave the route open
        to nobody while reading as open to someone.
    """
    if isinstance(token_access, bool):
        return token_access, None
    if isinstance(token_access, str) or not token_access:
        raise ValueError(
            f"Configuration error in route '{route_name}': token_access takes "
            f"True, False or a non-empty tuple of service names, not {token_access!r}"
        )
    # Imported here: the auth package's __init__ imports routes built with
    # this module, so a module-level import is circular.
    from mascope_backend.api.new.auth.access_token.config import AccessTokenConfig

    services = frozenset(token_access)
    unknown = services - set(AccessTokenConfig().ALLOWED_SERVICES)
    if unknown:
        raise ValueError(
            f"Configuration error in route '{route_name}': token_access names "
            f"services no token is minted for: {sorted(unknown)}"
        )
    return True, services


def api_route(
    status_code: int = 200,
    token_access: bool | tuple[str, ...] = False,
    public: bool = False,
):
    """
    A decorator for FastAPI route handlers that provides:
    1. Authentication enforcement by default (unless marked as public)
    2. Standardized response formatting
    3. Consistent error handling
    4. Optional token-based access for external service/agents/packages

    The handler's result, or the ApiException it raises, is rendered as a
    ``NanSafeJSONResponse``: a non-finite float is sent as ``null`` with a
    WARNING naming the route and the field, and a body that cannot be rendered
    at all is answered 500 and logged at ERROR. A handler that returns a response of
    its own - a file, a stream, a binary table - has rendered it, and that is
    returned as it is.

    By default, all routes require authentication via auth user dependency injection.
    Routes must either:
    - Include auth user dependency (e.g., user=Depends(guest_user))
    - Or be explicitly marked as public with @api_route(public=True)

    Usage:
    Protected route (requires authentication):

        @router.get("/some-protected-path")
        @api_route()
        async def name_of_protected_route(user=Depends(guest_user)):
            ...

    Public route (no authentication):

        @router.get("/some-public-path")
        @api_route(public=True)
        async def name_of_public_route():
            ...

    Custom auth level with specific status code"
        @router.post("/some-admin-path")
        @api_route(status_code=201)
        async def name_of_admin_route(user=Depends(admin_user)):
            ...

    :param status_code: HTTP status code to be used for successful responses, defaults to 200.
    :type status_code: int, optional
    :param token_access: Flag to indicate if the route allows access via an access token (for Jupyter or external access).
                           If set to True, the endpoint is accessible via a Bearer token of any allowed service in addition
                           to standard JWT authentication. A tuple of service names opens it to those services' tokens
                           only, e.g. ``token_access=("file-converter",)``; any other service's token is refused with 401.
                           A service with a route list of its own (``SERVICE_ROUTES`` in
                           ``api/new/auth/access_token/service_routes.py``) also needs the route on that list.
    :type token_access: bool | tuple[str, ...], optional
    :param public: Flag to explicitly mark route as public (no auth)
    :type public: bool, optional
    :return: The wrapped route handler function with standardized response formatting and exception handling.
    :rtype: Callable
    """

    def decorator(func: Callable):
        # --- Configure route access token settings ---
        func.token_access, func.token_services = _token_access_settings(
            func.__name__, token_access
        )

        # --- Verify route security - either must be public or bind an auth
        # dependency to a `user` parameter. Requiring an actual Depends(...)
        # (not merely a parameter literally named `user`) closes the gap where
        # a handler declares `user` without injecting auth and is silently
        # unauthenticated. ---
        if not public:
            signature = inspect.signature(func)
            user_param = signature.parameters.get("user")
            if user_param is None or not _binds_auth_dependency(user_param):
                runtime.logger.error("Please check the route definition")
                error_message = (
                    f"Configuration error in route '{func.__name__}'\n"
                    f"All routes must either:\n"
                    f"1. Bind an auth dependency to a `user` parameter, e.g. "
                    f"user=Depends(guest_user) or "
                    f"user: Annotated[User, Depends(guest_user)]\n"
                    f"2. Be explicitly marked as public with @api_route(public=True)\n"
                    f"A `user` parameter without a bound Depends(...) leaves the "
                    f"route unauthenticated; update the route definition accordingly."
                )
                raise ValueError(error_message)

        route = f"{func.__module__}.{func.__qualname__}"
        context_message = f"Error in {beautify_func_name(func.__name__)}"

        @wraps(func)
        async def wrapper(*args, **kwargs):
            # --- Log authenticated user information if available ---
            user = kwargs.get("user")
            if user:
                runtime.logger.trace(f"User:\n{pretty_repr(user.to_dict())}")

            headers = {}
            try:
                # --- Execute the route handler
                result = await func(*args, **kwargs)

                # --- A file, a streamed or a binary body is a response already ---
                if isinstance(result, Response):
                    return result

                # --- Prepare response headers ---
                if result is not None and "process_id" in result:
                    headers["Process-ID"] = result.pop("process_id")
                content, response_status = result, status_code
            except ApiException as e:
                # --- An error the handler reports with its own status ---
                content, response_status = api_error_body(e), e.status_code
            except Exception as e:
                # --- Handle generic exceptions ---
                return handle_exception(e, context_message)

            # --- Return formatted JSON response ---
            # Rendered outside the handler's try: a body the handler built but
            # that cannot be rendered is a fault in the route, answered 500,
            # never a bad request (see ResponseRenderError).
            try:
                return _json_response(content, response_status, headers, route)
            except ResponseRenderError as e:
                return handle_exception(e, context_message)

        return wrapper

    return decorator


# A controller that isolates per-item failures reports the outcome in the
# "status" of the dict it returns rather than by raising - the run did finish,
# and the caller needs the per-item counts either way. The notification
# vocabulary is the narrower one of UserNotification, so those outcomes are
# translated here instead of forwarded: the schema's validator only runs at
# construction, so an outcome assigned straight onto the notification would
# reach the browser as an unknown severity without anything objecting.
# An outcome that is absent stays a success - most controllers report none.
RESULT_STATUS_NOTIFICATION = {
    "success": "success",
    "skipped": "success",  # nothing to do is not a problem
    "partial": "warning",
    "locked": "warning",  # another process holds the item; it was not touched
    "parked": "warning",  # waits for a person to decide; nothing failed
    "failed": "error",
    "error": "error",  # the same outcome under the name the API layer uses
    "cancelled": "warning",  # a person stopped it; what it did stands
}


def notification_status(result: dict | None) -> str:
    """Translate a controller's own outcome into a notification status.

    An outcome this map does not know stays a success, as it did before the
    map existed - but it is logged rather than swallowed, because a word
    nobody translates is how a failed run gets announced green in the first
    place.

    :param result: The controller's return value, if any
    :type result: dict | None
    :return: One of the statuses UserNotification accepts
    :rtype: str
    """
    if not isinstance(result, dict):
        return "success"
    status = result.get("status")
    if status is None:
        return "success"
    if status not in RESULT_STATUS_NOTIFICATION:
        # WARNING: not a data condition but a gap in this map - a controller
        # is reporting an outcome no notification severity stands for, and
        # until it is added here that run is announced as a success.
        runtime.logger.warning(
            f"Controller reported status '{status}', which has no notification "
            "severity; announcing it as a success. Add it to "
            "RESULT_STATUS_NOTIFICATION."
        )
        return "success"
    return RESULT_STATUS_NOTIFICATION[status]


def api_controller_background_task(
    success_notification_rooms: list[str] | None = None,
    success_reload: list[tuple[str, str]] | None = None,
    error_notification_rooms: list[str] | None = None,
    error_reload: list[tuple[str, str]] | None = None,
) -> Callable:
    """
    Decorator for background task controllers that standardizes response and error handling, Socket.IO events.

    Transaction behavior:
    The decorator uses 'independent_transaction' controller's flag to manage Socket.IO communications:
    - When True: Emits notifications and reloads directly from this function
    - When False: Suppresses notifications/reloads and re-raises exceptions for parent handler
    - Special case: 'rematch_batch' function always emits reloads when parent_id exists
        TODO_notifications refactor this, looks like a hack

    The decorator supports two types of Socket.IO communications: (controlled by independent_transaction):
    1. Notifications: User-facing messages about task progress/status
       - Success: Always sent. A controller that reports its own outcome in the
         returned "status" is announced with that outcome, not as a success -
         see RESULT_STATUS_NOTIFICATION. A non-success outcome from a
         dependent task is flagged `silent` on the same terms as a re-raised
         warning below: whoever owns the process reports for it
       - Warnings: Reported unless the warning is re-raised to a parent
         handler (ApiException with status_code 200/207), which reports it
         instead; the re-raised case still emits the packet flagged `silent`,
         which only ends the task's progress bar in the frontend
       - Errors: Raised errors are only sent for independent transactions;
         an error a controller returns rather than raises follows the
         `silent` rule above
    2. Reloads: Data refresh signals for UI components
       - Success: Sent for independent transactions or rematch_batch
       - Warnings: Same as success
       - Errors: Only sent for independent transactions

    Usage:
        @api_controller_background_task(
            success_reload=[("match", "affected_sample_batch_ids")],
        )
        async def import_sample_items(
            sample_batch_id: str,
            **kwargs
            independent_transaction: bool = False,  # Controls notification behavior
        ) -> Dict[str, Any]:
            return {
                "_notification_data": {
                    "affected_sample_batch_ids": ["sample_batch_id1", ...]  # Will trigger reloads if independent
                }
            }

    :param success_notification_rooms: List of room keys for success user notifications, defaults to []
    :type success_notification_rooms: list[str], optional
    :param success_reload: list of tuples (event_name, room_key) for success UI reload notifications, defaults to []
    :type success_reload: list[tuple[str, str]], optional
    :param error_notification_rooms: list of room keys for error user notifications, defaults to []
    :type error_notification_rooms: list[str], optional
    :param error_reload: list of tuples (event_name, room_key) for error reloads, defaults to []
    :type error_reload: list[tuple[str, str]], optional
    :return: The decorated async function that add to async controller the notification
            and error handling logic
    :rtype: Callable
    """
    # Convert None to empty lists
    success_notification_rooms = (
        success_notification_rooms if success_notification_rooms is not None else []
    )
    success_reload = success_reload if success_reload is not None else []
    error_notification_rooms = (
        error_notification_rooms if error_notification_rooms is not None else []
    )
    error_reload = error_reload if error_reload is not None else []

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            independent_transaction = kwargs.get("independent_transaction", False)
            process_id = kwargs.get("process_id", gen_id(8))  # Generate if not provided
            parent_id = kwargs.get("parent_id", None)

            notification = UserNotification(
                process_id=process_id,
                parent_id=parent_id,
                progress=100,
                type=func.__name__,
                status="pending",
                message=f"{func.__name__.replace('_', ' ').title()} is processing.",
            )
            try:
                result = await func(*args, **kwargs)
                # Update notification on return. The controller ran to
                # completion, which is not the same as having succeeded: one
                # that isolates per-item failures says so in its own status.
                notification.status = notification_status(result)
                notification.message = result.get("message") if result else None
                notification.data = (
                    result.get("_notification_data", None) if result else None
                )
                if notification.status != "success":
                    # Give the notification drawer the per-item counts behind
                    # the message, as the ApiException branch below does.
                    notification.error = {"detail": result.get("data")}
                    if not independent_transaction and parent_id:
                        # Same rule, and the same reason, as the re-raised
                        # warning below: a dependent task's outcome is
                        # reported by whoever owns the process, so a second
                        # copy of it here only counts the same failure again
                        # on the notification badge and files a second row in
                        # the drawer. The packet is flagged rather than
                        # dropped so it still ends the child's progress bar.
                        notification.silent = True

                # Handle success user notifications
                await handle_notifications(
                    success_notification_rooms, notification, kwargs, result
                )
                # Handle success reload notifications
                # Emit reload events for remat_batch even if called as a part of remath_batches
                if independent_transaction or (
                    func.__name__ == "rematch_batch" and parent_id
                ):
                    await handle_reloads(
                        f"Success reload {func.__name__}",
                        success_reload,
                        kwargs,
                        result,
                    )

                return result
            except ApiException as e:
                if e.status_code in [200, 207]:
                    # Handle warning notifications - both general warnings (200) and multi-status (207)
                    notification.status = "warning"
                    notification.message = e.user_message
                    notification.error = {"detail": e.tech_message}

                    # A nested, dependent task's warning is re-raised below
                    # and reported again by whoever owns the process, so
                    # reporting it here as well filed one notification per
                    # nesting level per retry - fourteen for a single sample
                    # that would not calibrate (7 attempts x
                    # calibration_mz_fit + calibration_mz_calibrate_sample).
                    # The copy is suppressed under the same condition as the
                    # re-raise below, so no warning is both silenced here and
                    # never reported.
                    # The frontend never displayed these - it shows only
                    # parent-less notifications (stores/ui/notification.js) -
                    # but they did more than fill the log and the badge: on
                    # this path it is the only non-pending packet the child's
                    # process id sends, and that is what ends its progress bar.
                    # So the packet is flagged rather than dropped: a `silent`
                    # one still ends the progress, and the store keeps it out
                    # of the log, off the badge and away from the toast.
                    if not independent_transaction and parent_id:
                        notification.silent = True
                    await handle_notifications(
                        error_notification_rooms, notification, kwargs, None
                    )
                    if independent_transaction or (
                        func.__name__ == "rematch_batch" and parent_id
                    ):
                        await handle_reloads(
                            f"ApiException reload (status {e.status_code}) {func.__name__}",
                            error_reload,
                            kwargs,
                            e.tech_message,
                        )

                    if not independent_transaction and parent_id:
                        # Re-raise warning exceptions to be caught in parent handler
                        raise ApiException(
                            e.user_message, e.tech_message, e.status_code
                        )
                else:
                    # Update the payload with ApiException error details
                    notification.status = "error"
                    notification.message = compose_user_message(
                        f"Failed to {beautify_func_name(func.__name__)}",
                        e.user_message,
                    )
                    notification.error = {"detail": e.tech_message}
                    #  Emit error user notifications only if this is an independent transaction
                    if independent_transaction:
                        # NOTE: for the error_notification_rooms the user_id should be provided
                        # in the controller kwargs, since the result is not available
                        await handle_notifications(
                            error_notification_rooms, notification, kwargs, None
                        )
                        await handle_reloads(
                            context=f"ApiException reload (status {e.status_code}) {func.__name__}",
                            reload_events=error_reload,
                            kwargs=kwargs,
                            result=e.tech_message,
                        )
                    # If not an independent transaction, re-raise the ApiException
                    else:
                        # Handle already processed exceptions
                        context_message = (
                            f"Failed to {beautify_func_name(func.__name__)}"
                        )
                        user_message = compose_user_message(
                            context_message, e.user_message
                        )
                        raise ApiException(
                            user_message, e.tech_message, e.status_code
                        ) from e

            except Exception as e:
                context_message = f"Failed to {beautify_func_name(func.__name__)}"
                api_exc = process_exception(e, context_message)

                #  Emit error user notifications only if this is an independent transaction
                if independent_transaction:
                    # Update the payload with error details
                    notification.status = "error"
                    notification.message = api_exc.user_message
                    notification.error = {"detail": api_exc.tech_message}
                    # NOTE: for the error_notification_rooms the user_id should be provided
                    # in the controller kwargs, since the result is not available
                    await handle_notifications(
                        error_notification_rooms, notification, kwargs, None
                    )
                    await handle_reloads(
                        f"Unhandled Exception reload {func.__name__}",
                        error_reload,
                        kwargs,
                        None,
                    )
                # If not an independent transaction, re-raise the ApiException
                else:
                    raise api_exc from e

        return wrapper

    return decorator
