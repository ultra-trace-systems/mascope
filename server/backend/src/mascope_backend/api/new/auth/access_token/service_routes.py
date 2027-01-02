"""
The routes each service's tokens may call.

``api_route(token_access=True)`` opens a route to the token of every allowed
service. ``SERVICE_ROUTES`` bounds it from the other side: a service listed
here reaches its own routes and no other token route, whatever its user may
do. A service that is not listed reaches every route that takes its tokens.

The File Agent's token is kept in a settings file on the instrument PC, so it
opens what an upload needs and nothing else.

``unit/api/routes/test_token_access_coverage.py`` holds the table to the app's
routes: an entry that names no route, or one that takes no token, fails there.
"""

from collections.abc import Callable
from functools import lru_cache

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts


#: What the File Agent calls (``agents/file``, and ``mascope_sdk._agents``
#: for the requests it makes through the SDK). Pairing is not here: it takes
#: no token.
_FILE_AGENT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        # Its own token, renewed before it expires
        ("POST", "/api/auth/devices/token"),
        # What the server can do, asked before an upload
        ("GET", "/api/version"),
        # What became of its uploads, and the setup's check of the token
        ("GET", "/api/sample/files"),
        # The resumable upload. Creation answers with and without the slash;
        # OPTIONS is the protocol's own question about what the server takes.
        ("OPTIONS", "/api/sample/files/upload/tus/"),
        ("POST", "/api/sample/files/upload/tus"),
        ("POST", "/api/sample/files/upload/tus/"),
        ("HEAD", "/api/sample/files/upload/tus/{uuid}"),
        ("PATCH", "/api/sample/files/upload/tus/{uuid}"),
        ("DELETE", "/api/sample/files/upload/tus/{uuid}"),
        # The upload in one request, which agents from before the resumable
        # one still send
        ("POST", "/api/sample/files/upload"),
    }
)

#: Service name -> the (method, path) pairs its tokens may call, each path as
#: the app declares it. ``instrument-agent`` is the File Agent inside a program
#: that controls the instrument, and calls what it calls.
SERVICE_ROUTES: dict[str, frozenset[tuple[str, str]]] = {
    "file-agent": _FILE_AGENT_ROUTES,
    "instrument-agent": _FILE_AGENT_ROUTES,
}


@lru_cache(maxsize=1)
def _service_handlers(app: FastAPI) -> dict[str, frozenset[tuple[str, Callable]]]:
    """
    ``SERVICE_ROUTES`` by route handler, for the app that serves them.

    A request names the handler it matched, but not the whole path the handler
    is declared under: on a router included with a prefix, the matched route
    knows only its own part of it. So the table's paths are looked up once in
    the app's routes, and a request is then compared by its handler.

    :param app: The app whose routes the table names.
    :return: Service name -> the (method, handler) pairs its tokens may call.
    """
    handlers = {
        (method, context.path_format): context.endpoint
        for context in iter_route_contexts(app.routes)
        for method in context.methods or ()
    }
    return {
        service: frozenset(
            (method, handlers[method, path])
            for method, path in routes
            if (method, path) in handlers
        )
        for service, routes in SERVICE_ROUTES.items()
    }


def service_may_call(
    service_name: str | None, app: FastAPI, method: str, endpoint: Callable | None
) -> bool:
    """
    Whether a service's tokens may call the route a request matched.

    :param service_name: The service the token was minted for.
    :param app: The app serving the request.
    :param method: The request's method.
    :param endpoint: The handler the request matched.
    :return: True for a service with no list of its own, and for a route on
        the service's list.
    """
    if service_name not in SERVICE_ROUTES:
        return True
    return (method, endpoint) in _service_handlers(app)[service_name]
