"""What mascope_viz raises: failures that say what to do next.

Every failure is a :class:`VizError` whose message says what happened and
what to do about it, and whose :meth:`~VizError.to_dict` gives the same as
plain JSON values, for the CLI and an agent to hand back in place of a stack
trace. The SDK's exceptions are mapped onto these by :func:`sdk_errors`; the
SDK has already retried what was transient.

An ambiguous name is not among them: a scope that names several objects
resolves to their candidates (:attr:`ResolvedScope.candidates
<mascope_viz.data.scope.ResolvedScope.candidates>`), as the AI layer's
``find`` answers with them.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from mascope_sdk.exceptions import (
    AuthenticationError,
    MascopeAPIError,
    MascopeConnectionError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)


#: How many names a message lists before it says how many more there are.
LISTED = 20


def listed(names: Sequence[str]) -> str:
    """*names* for a message: the first :data:`LISTED` of them, quoted."""
    shown = ", ".join(repr(name) for name in names[:LISTED])
    more = len(names) - LISTED
    return shown + (f" and {more} more" if more > 0 else "")


class VizError(Exception):
    """A failure the caller can act on.

    :ivar code: What kind of failure, as ``to_dict()["error"]`` says it.
    :ivar message: What happened and what to do next.
    """

    code = "error"

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)

    def details(self) -> dict[str, Any]:
        """The failure's particulars, as plain JSON values."""
        return {}

    def to_dict(self) -> dict[str, Any]:
        """The failure as plain JSON values: ``error``, ``message`` and its
        particulars."""
        return {"error": self.code, "message": self.message, **self.details()}


class InvalidScope(VizError, ValueError):
    """A scope that cannot mean anything as written: fix its arguments.

    A :class:`ValueError` too, which is what a constructor refusing its
    arguments raises.
    """

    code = "invalid_scope"


class NotFound(VizError):
    """A name or ID that matches nothing the user can see.

    :ivar query: The name or ID asked for.
    :ivar kind: What it was to name: ``dataset``, ``batch``, ...
    :ivar available: The names there are to choose from.
    """

    code = "not_found"

    def __init__(self, query: str, kind: str, available: Sequence[str]):
        self.query = query
        self.kind = kind
        self.available = list(available)
        there = (
            f"The {kind}s there are: {listed(self.available)}."
            if self.available
            else f"This user can see no {kind} at all."
        )
        super().__init__(f"No {kind} matching {query!r}. {there}")

    def details(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "kind": self.kind,
            "n_available": len(self.available),
            "available": self.available[:LISTED],
        }


class InvalidChart(VizError, ValueError):
    """A chart asked for with parameters it cannot draw as given, or over
    a window that holds nothing to draw: the message says which, and what
    to change. A :class:`ValueError` too.

    :ivar parameter: The parameter at fault, by the name the chart takes
        it under, when one is; None for a window with nothing to draw.
    """

    code = "invalid_chart"

    def __init__(self, message: str, *, parameter: str | None = None):
        self.parameter = parameter
        super().__init__(message)

    def details(self) -> dict[str, Any]:
        return {"parameter": self.parameter}


class UnknownSpecies(InvalidChart):
    """A species a chart was asked for that the store holds under no key,
    name or formula.

    :ivar query: The species as given.
    :ivar near: The keys, names and formulas of the store closest to it.
    """

    code = "unknown_species"

    def __init__(self, query: str, near: Sequence[str]):
        self.query = query
        self.near = list(near)
        hint = (
            f" The nearest the store holds: {listed(self.near)}." if self.near else ""
        )
        super().__init__(
            f"The store holds no species {query!r}: give a series key, a "
            "species' name, its neutral or its ion formula as the store "
            "spells them (case counts), or top:N." + hint,
            parameter="species",
        )

    def details(self) -> dict[str, Any]:
        return {
            **super().details(),
            "query": self.query,
            "near": self.near[:LISTED],
        }


class InvalidNormaliser(InvalidChart):
    """A normaliser that names a series it cannot divide by: one that is
    no series key, one the store does not hold, one a sum names twice, or
    a sum whose members are read in more than one polarity.

    :ivar member: The member at fault: the key as given.
    :ivar reason: Which of those: ``not_a_key``, ``not_held``, ``twice``
        or ``polarities``.
    :ivar polarities: For ``polarities``, each member's polarities, in the
        sum's order; empty otherwise.
    """

    code = "invalid_normaliser"

    #: The reasons a normaliser is refused.
    REASONS = ("not_a_key", "not_held", "twice", "polarities")

    def __init__(
        self,
        message: str,
        member: str,
        reason: str,
        polarities: dict[str, list[str]] | None = None,
    ):
        if reason not in self.REASONS:
            raise ValueError(f"reason={reason!r} is none of {', '.join(self.REASONS)}")
        self.member = member
        self.reason = reason
        self.polarities = dict(polarities or {})
        super().__init__(message, parameter="normalise")

    def details(self) -> dict[str, Any]:
        return {
            **super().details(),
            "member": self.member,
            "reason": self.reason,
            "polarities": self.polarities,
        }


class AccessDenied(VizError):
    """A 403: the token's user may not read what the scope names."""

    code = "access_denied"


class NotAuthenticated(VizError):
    """A 401: the token is missing, expired, or for another service name."""

    code = "not_authenticated"


class Unavailable(VizError):
    """The server could not be reached or failed, after the SDK's retries.

    Transient by nature: the same call may succeed later.
    """

    code = "unavailable"


@contextmanager
def sdk_errors(operation: str) -> Iterator[None]:
    """Raise the SDK's exceptions inside as :class:`VizError`.

    :param operation: What the calls inside do, for the message: ``"list
        the batches of dataset 'd1'"``.
    """
    try:
        yield
    except VizError:
        raise
    except PermissionDeniedError as e:
        raise AccessDenied(
            f"Refused to {operation}: this user needs at least guest access "
            "to it. Ask a workspace admin for the role, or scope the digest "
            "to data you can read."
        ) from e
    except AuthenticationError as e:
        raise NotAuthenticated(
            "The server refused the token (HTTP 401): it is missing, has "
            "expired, or was generated for another service than the one the "
            "client names. Generate a new token in Mascope's settings."
        ) from e
    except NotFoundError as e:
        raise Unavailable(
            f"Could not {operation}: the server has no such object (HTTP "
            "404). It may have been deleted since it was listed; resolve "
            "the scope again."
        ) from e
    except ValidationError as e:
        raise InvalidScope(f"The server refused to {operation}: {e.message}") from e
    except (MascopeAPIError, MascopeConnectionError) as e:
        raise Unavailable(
            f"Could not {operation}: {e}. The SDK already retried; try "
            "again later, or ask whoever runs the server."
        ) from e
