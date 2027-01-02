"""
Which routes ask for a recent second-factor code, as an exact set.

The step-up is a dependency (``*_user_stepped_up``), so it can be read off the
registered routes. The user-management routers are checked as a closed world: a
route added there either asks or is named here as one that does not.
"""

from fastapi.routing import APIRoute

from mascope_backend.api.new.auth import dependencies as deps
from mascope_backend.app.fast import fast


STEPPED_UP = {
    deps.guest_user_stepped_up,
    deps.editor_user_stepped_up,
    deps.admin_user_stepped_up,
    deps.owner_user_stepped_up,
}

EXPECTED = {
    ("POST", "/access_token/regenerate"),
    ("POST", "/pairing/approve"),
    ("GET", "/pairing/{user_code}"),
    *(
        (method, f"/api/users/{role}{path}")
        for role in ("owner", "admin")
        for method, path in (
            ("POST", "/register"),
            ("PATCH", "/{user_id}"),
            ("POST", "/{user_id}/reset-password"),
            ("POST", "/{user_id}/mfa/reset"),
        )
    ),
}

#: User-management routes that do not ask, because they end access: the check
#: fails closed when Redis is down, and an owner needs these when something is
#: wrong.
EXPECTED_WITHOUT = {
    ("POST", "/api/users/owner/require-password-change"),
    ("POST", "/api/users/owner/{user_id}/sign-out-everywhere"),
    *(
        ("DELETE", f"/api/users/{role}{path}")
        for role in ("owner", "admin")
        for path in ("/{user_id}/access-tokens", "/{user_id}")
    ),
}


def _flatten(routes):
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _flatten(inner.routes)
        elif isinstance(route, APIRoute):
            yield route


def _calls(dependant):
    yield dependant.call
    for sub in dependant.dependencies:
        yield from _calls(sub)


def _routes() -> dict[tuple[str, str], bool]:
    """Every registered route, and whether it asks for a recent code."""
    return {
        (method, route.path): bool(STEPPED_UP & set(_calls(route.dependant)))
        for route in _flatten(fast.routes)
        for method in route.methods
    }


def test_exactly_the_credential_routes_ask_for_a_recent_code():
    assert {route for route, asks in _routes().items() if asks} == EXPECTED


def test_a_user_management_route_asks_or_is_named_as_one_that_does_not():
    without = {
        (method, path)
        for (method, path), asks in _routes().items()
        if path.startswith(("/api/users/owner", "/api/users/admin")) and not asks
    }
    assert without == EXPECTED_WITHOUT
