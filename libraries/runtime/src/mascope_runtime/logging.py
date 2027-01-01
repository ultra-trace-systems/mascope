"""
Runtime logging configuration (Loguru).

Level policy: every record at WARNING or above is exported to error
monitoring when ``MASCOPE_SENTRY_DSN`` is set (see the sink below), so levels
express operator relevance, not verbosity:

- DEBUG/INFO: routine operation - expected data conditions, per-item
  progress, client errors, retries that usually succeed. Anything that fires
  per request, per file, or per loop item belongs here. INFO and above
  reaches the log files.
- WARNING: actionable operator signal, expected to be rare and to group into
  a single monitored issue. A warning that belongs in the log files but not
  in monitoring - a transient outage of a service the code rides out - binds
  ``SENTRY_SKIP``.
- ERROR/CRITICAL: faults. Inside an except block use ``logger.exception`` so
  the traceback travels with the record, and log an incident exactly once -
  the outermost handler owns the record (no log-then-raise).

Grouping: a record without an exception groups by its logging call site, so
text naming a file or batch does not open an issue per entity. The line number
is part of that key, so an upgrade that moves the line opens a new issue for
the same warning, and servers on different releases report it apart. A record
with an exception groups by the exception's type and the first line of its
message, so when that message carries per-entity detail (``OSError`` names
its path) bind ``SENTRY_FINGERPRINT`` too. Bind it as well where an issue per
entity is wanted.
"""

# import type hint w/o circular import error
from __future__ import annotations

import typing


if typing.TYPE_CHECKING:
    import loguru

    from mascope_runtime import Runtime

    from .mode import RuntimeMode

import datetime
import functools
import glob
import inspect
import io
import ipaddress
import json
import logging as std_logging
import os
import re
import shutil
import sys
import tempfile
import zipfile
from types import TracebackType
from typing import Callable, List

from loguru import logger
from rich.console import Console
from rich.traceback import Traceback


def _duckdb():
    """
    Import duckdb on first use.

    Only the log-query commands need it; keeping the import out of module
    scope lets the base install skip the dependency (the `logs` extra
    provides it).
    """
    try:
        import duckdb
    except ImportError as error:
        raise ImportError(
            "Log querying requires duckdb - install mascope_runtime[logs]"
        ) from error
    return duckdb


_INTERVAL_SHORTHAND_UNITS = {
    "s": "seconds",
    "m": "minutes",
    "h": "hours",
    "d": "days",
    "w": "weeks",
}
_INTERVAL_LONG_UNIT = r"(?:second|minute|hour|day|week|month|year)s?"


def _normalize_interval(value: str) -> str | None:
    """
    Normalize a user-supplied time interval into a string DuckDB parses the
    way the user meant it.

    DuckDB's interval cast is lenient with unrecognised text: `'60d'` casts
    to 60 *seconds*, not 60 days, silently collapsing the queried window.
    Only two spellings are accepted - compact shorthand (`60d`, `12h`) and
    spelled-out units (`60 days`, `1 hour 30 minutes`) - and everything else
    is rejected so a typo cannot quietly narrow a query.

    :param value: the raw interval string
    :return: a normalized interval string, or None when unrecognised
    """
    text = value.strip().lower()
    compact = re.fullmatch(r"(\d+)\s*([smhdw])", text)
    if compact:
        return f"{int(compact.group(1))} {_INTERVAL_SHORTHAND_UNITS[compact.group(2)]}"
    if re.fullmatch(
        rf"\d+\s*{_INTERVAL_LONG_UNIT}(?:\s+\d+\s*{_INTERVAL_LONG_UNIT})*", text
    ):
        pairs = re.findall(rf"(\d+)\s*({_INTERVAL_LONG_UNIT})", text)
        return " ".join(f"{int(number)} {unit}" for number, unit in pairs)
    return None


def _extract_log_archives(archives: List[str], dest_dir: str) -> tuple[int, int]:
    """
    Extract rotated log archives into ``dest_dir`` as flat ``*.log`` files.

    Rotated days exist only as zip containers (the file sink's
    ``compression``), and DuckDB reads gzip but not zip members, so querying
    past days means unpacking them first. Truncated and empty archives occur
    in production (rotation under multi-worker contention), so an unreadable
    archive is skipped and counted rather than failing the query.

    Member names are untrusted zip content: extracted files get flat
    sequential names and the member name is never used as a path, so a
    hostile archive cannot escape ``dest_dir``.

    :param archives: paths of ``.log.zip`` files to extract
    :param dest_dir: directory to extract into
    :return: (extracted member files, skipped unreadable archives)
    """
    extracted = 0
    skipped = 0
    for archive_index, archive in enumerate(sorted(archives)):
        try:
            with zipfile.ZipFile(archive) as container:
                for member_index, member in enumerate(container.namelist()):
                    target = os.path.join(
                        dest_dir, f"{archive_index:05d}_{member_index:03d}.log"
                    )
                    with container.open(member) as source, open(target, "wb") as sink:
                        shutil.copyfileobj(source, sink)
                    extracted += 1
        except (zipfile.BadZipFile, OSError):
            skipped += 1
    return extracted, skipped


# --- optional GlitchTip/Sentry error reporting ------------------------------
# Fully gated on MASCOPE_SENTRY_DSN: unset (the default) => no import, no
# sentry_sdk.init, no sink, i.e. zero behavior change. Set it to a GlitchTip
# project DSN to forward WARNING+ log records as events. Needs the optional
# dependency: `pip install mascope_runtime[sentry]` (sentry-sdk 3).
# MASCOPE_SENTRY_TRACES_RATE (0..1) additionally samples requests as spans
# for GlitchTip's per-endpoint performance view; it does nothing without a DSN.
_SENTRY_LEVELS = {"WARNING": "warning", "ERROR": "error", "CRITICAL": "fatal"}
_sentry_ready = False

#: Header, cookie and query-parameter names that carry a client's address or
#: an upstream user: X-Forwarded-For, X-Real-IP, CF-Connecting-IP, Via,
#: Remote-Addr, X-Remote-User and the like. sentry-sdk 3 matches a term
#: anywhere in the lower-cased name. These are the terms its migration guide
#: gives for what ``send_default_pii=False`` withheld in 2.x.
_SENTRY_CLIENT_TERMS = ["forwarded", "-ip", "remote-", "via", "-user"]

#: What sentry-sdk 3 may collect around an event, in its ``data_collection``
#: option, which replaced 2.x's ``send_default_pii=False``. Its defaults
#: collect more than that did, so every category is set here: no user
#: identity or client IP, no cookies, no HTTP bodies, no database or Redis
#: values, no AI prompts or replies. Request headers, query parameters and
#: stack-frame variables still go out, with the value of any name the SDK
#: deems sensitive (``auth``, ``token``, ``secret``, ``password``, ``key``,
#: ``session``, ``sid``, ``csrf`` and more, matched anywhere in the name)
#: replaced by "[Filtered]", and so for the client-address names above. Cookie
#: and Set-Cookie headers are always filtered. Unscrubbed frame variables are
#: the 3.x default; the denylist restores 2.x's scrubbing, more broadly.
#:
#: The SDK filters a frame variable by its own name only, never by what it
#: holds, so a variable that holds a whole request is filtered by its name
#: too: ``request``, ``scope``, ``conn``, ``websocket``, ``headers``, ``body``.
#: The frames of the libraries a request passes through hold it under names
#: no list keeps up with - FastAPI's ``values``, the resolved arguments of an
#: endpoint, holds its Request and its body model - so their variables are
#: not sent at all, and what Mascope's own frames hold is filtered inside
#: too (``_filter_frame_variables``).
_SENTRY_FRAME_TERMS = [
    # Python spellings of the client-address names, Mascope's own among
    # them (``client_host``, ``real_ip``); ``addr`` covers ``ip_address``,
    # ``remote_addr`` and ``client_addr``.
    "forwarded",
    "real_ip",
    "client_ip",
    "client_host",
    "addr",
    # What holds a request whole, in Mascope's own frames (above).
    "scope",
    "request",
    "conn",
    "websocket",
    "headers",
    "cookie",
    "body",
]

_SENTRY_DATA_COLLECTION = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {
        "request": {"mode": "denylist", "terms": _SENTRY_CLIENT_TERMS},
    },
    "url_query_params": {"mode": "denylist", "terms": _SENTRY_CLIENT_TERMS},
    "http_bodies": [],
    "stack_frame_variables": {"mode": "denylist", "terms": _SENTRY_FRAME_TERMS},
    "database_query_data": False,
    "queues": False,
    "graphql": {"document": False, "variables": False},
    "gen_ai": {"inputs": False, "outputs": False},
    "mcp": {"inputs": False, "outputs": False},
}

#: Loguru ``extra`` key that overrides how monitoring groups a record. The sink
#: groups a message record by its call site, so one warning that names a
#: different file each time stays one issue. A call site that wants an issue
#: per entity on purpose binds its own key instead, e.g.
#: ``logger.bind(sentry_fingerprint=[f"drift:{instrument}"]).warning(...)``.
#: ``["{{ default }}"]`` restores grouping by the formatted text. Honoured for
#: exception records too, which otherwise group by the exception's type and
#: the first line of its message - per entity when that line names one.
#: GlitchTip concatenates the parts with no separator before hashing, so put
#: the separators inside a part rather than relying on the list to keep parts
#: apart.
SENTRY_FINGERPRINT = "sentry_fingerprint"

#: Loguru ``extra`` key that keeps a record out of monitoring when bound true:
#: ``logger.bind(**{SENTRY_SKIP: True}).warning(...)``. The record still
#: reaches the log files and the terminal. For a condition an operator may
#: want to read in the logs but that monitoring should not file, such as a
#: dropped connection to Redis the next call or tick recovers from.
SENTRY_SKIP = "sentry_skip"


#: A Redis key that names a client: the backend's rate limits count per client
#: address (``mascope:ratelimit:<scope>:<address>``). sentry-sdk records every
#: Redis command's key in its breadcrumbs, and filters only the arguments after
#: it, so ``_filter_breadcrumb`` filters the part after the scope.
_CLIENT_REDIS_KEY = re.compile(r"(mascope:ratelimit:[^:'\"\s]+:)[^'\"\s]+")
_CLIENT_REDIS_KEY_FILTERED = r"\1[Filtered]"


def _filter_breadcrumb(crumb: dict, hint: dict) -> dict:
    """
    ``before_breadcrumb``: filter the client part of a rate-limit Redis key.

    :param crumb: The breadcrumb, changed in place.
    :param hint: Unused.
    :return: The breadcrumb.
    """
    if crumb.get("category") == "redis":
        if isinstance(crumb.get("message"), str):
            crumb["message"] = _CLIENT_REDIS_KEY.sub(
                _CLIENT_REDIS_KEY_FILTERED, crumb["message"]
            )
        data = crumb.get("data")
        if isinstance(data, dict):
            for name, value in data.items():
                if isinstance(value, str):
                    data[name] = _CLIENT_REDIS_KEY.sub(
                        _CLIENT_REDIS_KEY_FILTERED, value
                    )
    return crumb


#: Module-name prefix of the frames whose variables an event keeps: Mascope's
#: own packages (``mascope_backend``, ``mascope_runtime``, ...).
_SENTRY_OWN_MODULES: tuple[str, ...] = ("mascope",)

#: Mascope's own packages whose frames are sent without their variables all
#: the same. The sign-in, second factor, token, pairing and Turnstile code:
#: what its frames hold is a credential more often than not, under names no
#: list keeps up with - a TOTP or recovery code as ``code`` or ``codes``, an
#: agent's pairing secret as ``device_code``, the Redis record that carries an
#: issued token as the JSON string ``raw``, Turnstile's siteverify form as
#: ``payload``. And the config loader, which walks the settings as ``key`` and
#: ``value``: on an agent's ``access_token`` the token is the bare string
#: ``value``. A package and the modules under it.
_SENTRY_NO_VARIABLES_MODULES: tuple[str, ...] = (
    "mascope_backend.api.new.auth",
    "mascope_runtime.config",
)

#: The names sentry-sdk 3 deems sensitive by itself, on top of the terms it is
#: given (``_SENSITIVE_DENYLIST`` in ``sentry_sdk.data_collection``, which a
#: runtime test holds this list to). ``_filter_frame_variables`` filters the
#: keys inside a frame's variables by these and ``_SENTRY_FRAME_TERMS``, as
#: the SDK filters the variables' own names.
_SENTRY_SECRET_TERMS = [
    "auth",
    "token",
    "secret",
    "password",
    "passwd",
    "pwd",
    "key",
    "jwt",
    "bearer",
    "sso",
    "saml",
    "csrf",
    "xsrf",
    "credentials",
    "session",
    "sid",
    "identity",
]

_SENTRY_KEY_TERMS = tuple(_SENTRY_SECRET_TERMS + _SENTRY_FRAME_TERMS)

#: How the SDK sends a filtered frame variable: the repr of the placeholder,
#: as it sends every variable's value.
_FILTERED_VARIABLE = repr("[Filtered]")


@functools.lru_cache(maxsize=4096)
def _is_filtered_name(name: str) -> bool:
    """
    Tell whether a key inside a frame variable is named as the SDK filters a
    variable.

    By the same terms, matched anywhere in the lower-cased name, the product's
    own name aside: ``scope`` is there for the ASGI scope, not for the
    ``mascope:`` that starts every Redis key and package name.

    :param name: A key inside a variable, or a variable's name.
    :return: Whether a term matches.
    """
    lowered = name.lower().replace("mascope", "")
    return any(term in lowered for term in _SENTRY_KEY_TERMS)


#: A key and its separator, written as Python, JSON, a URL's query or a
#: header writes one: ``'secret': ``, ``"access_token": ``, ``password=``,
#: ``token=``, ``Authorization: ``. Its quotes may come escaped, as the repr of
#: a string that holds both kinds of quote writes them (``\'secret\': ``), or
#: as JSON inside a JSON string does (``\"secret\": ``). A key starts a word
#: and is at most 64 characters, so a long run of word characters costs a
#: bounded scan.
_TEXT_KEY = re.compile(
    r"""(?<![\w.-])(\\{0,3}['"]?)([A-Za-z_][\w.-]{0,63})\1[ \t]{0,8}[:=][ \t]{0,8}"""
)

#: Where a string literal starts: a prefix (``b``, ``r``, ``u``, ``f``, or two
#: of them) and a quote, escaped or not.
_TEXT_STRING_START = re.compile(r"""[bBrRuUfF]{0,2}(\\{0,3})(['"])""")

#: The rest of a string after its unescaped opening quote: up to the quote
#: that closes it, or to the end of the text when none does.
_TEXT_STRING_REST = {
    "'": re.compile(r"[^'\\]*(?:\\.[^'\\]*)*(?:'|\Z)", re.DOTALL),
    '"': re.compile(r'[^"\\]*(?:\\.[^"\\]*)*(?:"|\Z)', re.DOTALL),
}

#: The name of a call, before its parenthesis: ``Credentials(``.
_TEXT_CALL = re.compile(r"\w{1,64}(?=\()")

#: What a walk through a bracketed value stops at: a bracket, or the start of
#: a string to skip.
_TEXT_BRACKET_STOP = re.compile(r"""[\[\]{}()'"\\]""")

#: A value that is a bare word, with the scheme of an Authorization header
#: kept with it.
_TEXT_WORD = re.compile(
    r"""(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?[^\s,;&)\]}'"]+""", re.IGNORECASE
)

#: The password of a URL's user info: ``postgresql://user:password@host``. Up
#: to the last ``@`` before the path: the backend builds its database URL with
#: the password unescaped, so an ``@`` in it is the password's. The scheme
#: starts where no scheme character comes before it, so a long dotted or
#: hyphenated run is tried once, not from each of its dots.
_TEXT_URL_PASSWORD = re.compile(
    r"((?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^:/@\s'\"]*:)[^/\s'\"]+@"
)


@functools.lru_cache(maxsize=8)
def _escaped_quote(token: str) -> re.Pattern:
    """
    The closing quote of a string opened by an escaped one: the same quote,
    escaped as it was, and not escaped once more.

    :param token: The opening quote with its backslashes, such as ``\\'``.
    :return: A pattern that finds the closing one.
    """
    return re.compile(r"(?<!\\)" + re.escape(token))


def _string_end(text: str, position: int) -> tuple[int, str, str] | None:
    """
    Read a string literal that starts at a position.

    A string opened by an escaped quote is closed by the same escaped quote.
    One that is never closed runs to the end of the text.

    :param text: The text.
    :param position: Where the string may start.
    :return: Where it ends, how it opens (prefix and quote) and how it
        closes, or None when no string starts there.
    """
    start = _TEXT_STRING_START.match(text, position)
    if start is None:
        return None
    escape, quote = start.group(1), start.group(2)
    if not escape:
        end = _TEXT_STRING_REST[quote].match(text, start.end()).end()
    else:
        close = _escaped_quote(escape + quote).search(text, start.end())
        end = close.end() if close is not None else len(text)
    return end, start.group(), escape + quote


def _bracket_end(text: str, position: int) -> int:
    """
    Find where a bracketed value ends: a list, a dict, a tuple or a call's
    arguments, however deep they nest.

    Walks to the bracket that closes the one at ``position``, skipping the
    strings inside. One never closed runs to the end of the text.

    :param text: The text.
    :param position: The opening bracket.
    :return: The position after the closing bracket.
    """
    depth = 0
    while (stop := _TEXT_BRACKET_STOP.search(text, position)) is not None:
        char = stop.group()
        if char in "'\"\\":
            string = _string_end(text, stop.start())
            # A backslash before no quote escapes the character after it.
            position = string[0] if string is not None else stop.end() + 1
            continue
        position = stop.end()
        depth += 1 if char in "[{(" else -1
        if depth == 0:
            return position
    return len(text)


def _value_end(text: str, position: int) -> tuple[int, str] | None:
    """
    Read the value that follows a key.

    A string (keeping its prefix and quotes), a bracketed value or a call
    whole, or a bare word.

    :param text: The text.
    :param position: Where the value starts.
    :return: Where it ends and what replaces it, or None when no value
        starts there.
    """
    string = _string_end(text, position)
    if string is not None:
        end, opening, closing = string
        return end, f"{opening}[Filtered]{closing}"
    call = _TEXT_CALL.match(text, position)
    bracket = call.end() if call is not None else position
    if text[bracket : bracket + 1] in ("[", "{", "("):
        return _bracket_end(text, bracket), "[Filtered]"
    word = _TEXT_WORD.match(text, position)
    if word is None:
        return None
    return word.end(), "[Filtered]"


#: What may be an IPv6 address, an IPv4 one written in it among them: hex
#: groups with two colons or more, not inside a longer word, though right
#: after a colon, as in a Redis key. ``ipaddress`` has the last word, so a
#: time or a MAC address stays as it is. The groups are taken possessively:
#: a long run of colons costs a few steps at each one, not a backtrack.
_TEXT_IPV6 = re.compile(
    r"(?:(?<=:)|(?<![\w.:]))(?:[0-9A-Fa-f]{0,4}:){2,7}+"
    r"(?:(?:\d{1,3}\.){3}\d{1,3}|[0-9A-Fa-f]{1,4})?(?!\w)"
)

#: What may be an IPv4 address: four dotted numbers, not inside a longer word
#: or number, so a version stays as it is. A colon may come before it, as in
#: a Redis key or ``host:port``.
_TEXT_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w]|\.\d)")


@functools.lru_cache(maxsize=4096)
def _is_address(text: str) -> bool:
    """
    Tell whether a candidate is an IP address.

    An IPv6 address has ``::`` or six colons at least, which most candidates
    lack (a time, a MAC address, a run of colons in a key), so those are
    turned down before ``ipaddress`` is asked.

    :param text: A candidate.
    :return: Whether it is an IPv4 or IPv6 address.
    """
    if ":" in text and "::" not in text and text.count(":") < 6:
        return False
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _filter_address(match: re.Match) -> str:
    """
    The replacement for a candidate address: filtered if it is one.

    A colon that follows an IPv6 address is taken into the candidate; the
    address is tried without it too.

    :param match: A candidate.
    :return: ``[Filtered]``, or the text as it was.
    """
    candidate = match.group()
    tries = [(candidate, "")]
    if candidate.endswith(":"):
        tries.append((candidate[:-1], ":"))
    for address, rest in tries:
        if _is_address(address):
            return "[Filtered]" + rest
    return candidate


def _filter_text(text: str) -> str:
    """
    Filter what a string in a frame's variables holds, keys aside.

    The SDK sends a variable that is not a dict or a list - a string, an
    object, a dict deeper than it walks - as its repr. That text can hold a
    credential written as a key and a value (a dict's or a model's repr, a
    JSON string, a query string), a URL with a password, or a client's
    address anywhere in it. The value of a key named as the SDK filters a
    variable is filtered, so is the password of a URL, and so is every IP
    address: a variable holds the client's under any name, and other
    addresses say little about a Mascope error.

    :param text: The string.
    :return: The string, filtered.
    """
    text = _TEXT_URL_PASSWORD.sub(r"\1[Filtered]@", text)
    kept: list[str] = []
    start = position = 0
    while (key := _TEXT_KEY.search(text, position)) is not None:
        position = key.end()
        if not _is_filtered_name(key.group(2)):
            continue
        value = _value_end(text, position)
        if value is None:
            continue
        kept.append(text[start:position])
        kept.append(value[1])
        start = position = value[0]
    kept.append(text[start:])
    text = _TEXT_IPV6.sub(_filter_address, "".join(kept))
    return _TEXT_IPV4.sub(_filter_address, text)


def _filter_variable(value):
    """
    Filter a frame variable's value as the SDK sent it, at any depth.

    The SDK filters a variable by its own name and sends its value as it is:
    a dict whole, whatever keys it holds, a list whole, and anything else as
    its repr. Here a dict's value goes out ``[Filtered]`` under a key named as
    the SDK filters a variable, and every string is filtered by
    ``_filter_text``, a dict's keys among them.

    :param value: A variable's value, or one inside it.
    :return: The value, filtered.
    """
    if isinstance(value, dict):
        return {
            _filter_text(str(key)): (
                _FILTERED_VARIABLE
                if _is_filtered_name(str(key))
                else _filter_variable(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_filter_variable(item) for item in value]
    if isinstance(value, str):
        return _filter_text(value)
    return value


def _module_in(module: str, packages: tuple[str, ...]) -> bool:
    """
    Tell whether a module is one of the packages or a module under one.

    :param module: A frame's module name.
    :param packages: Package names.
    :return: Whether the module is a package or is inside one.
    """
    return any(
        module == package or module.startswith(f"{package}.") for package in packages
    )


def _filter_frame_variables(event: dict, hint: dict) -> dict:
    """
    ``before_send``: send what Mascope's own frames hold, filtered, and no
    other frame's variables.

    A request passes through uvicorn, Starlette and FastAPI, whose frames hold
    it whole - headers, cookies, query string, the client's address, the body
    - inside variables whose names say nothing of it (``values``,
    ``solved_result``), which the SDK's filter by name cannot reach. Their
    variables are rarely what explains a Mascope error, so they are dropped,
    and so are those of the auth package and the config loader
    (``_SENTRY_NO_VARIABLES_MODULES``).
    Each frame keeps its file, line and source.

    The SDK filters a Mascope frame's variable by its name alone, so a dict
    named ``payload`` that holds a ``secret`` went out whole. What the rest
    hold is filtered by ``_filter_variable``: values under a key named as a
    credential, a client address or a request, a URL's password, and every IP
    address. Should any of this fail, every frame's variables are dropped
    rather than the event sent unchecked.

    :param event: The event, changed in place.
    :param hint: Unused.
    :return: The event.
    """
    # Outside the try: an event this cannot read raises, and the SDK drops it.
    frames = [
        frame
        for part in ("exception", "threads")
        for value in (event.get(part) or {}).get("values") or []
        for frame in (value.get("stacktrace") or {}).get("frames") or []
    ]
    try:
        for frame in frames:
            module = str(frame.get("module") or "")
            if not module.startswith(_SENTRY_OWN_MODULES) or _module_in(
                module, _SENTRY_NO_VARIABLES_MODULES
            ):
                frame.pop("vars", None)
            elif "vars" in frame:
                frame["vars"] = _filter_variable(frame["vars"])
    except Exception:
        for frame in frames:
            if isinstance(frame, dict):
                frame.pop("vars", None)
    return event


def _fingerprint_parts(value) -> list[str]:
    """
    Normalize a bound ``sentry_fingerprint`` to the SDK's list of strings.

    :param value: A list or tuple of parts of any type, or a single value.
    :return: The parts as strings; a single value - a string included -
        becomes a one-part list rather than one part per character.
    """
    if isinstance(value, (list, tuple)):
        return [str(part) for part in value]
    return [str(value)]


def _traces_sample_rate() -> float | None:
    """
    Read ``MASCOPE_SENTRY_TRACES_RATE`` as the span sample rate.

    Unset (the default) or 0 means None: errors only, tracing off. sentry-sdk
    3 counts any rate, 0.0 included, as tracing on and starts a span for
    every request only to drop it; None starts none. A value that is not a
    number in [0, 1] logs a warning and keeps tracing off rather than raising
    - a typo in ``/etc/environment`` must not break the backend at import
    time.
    """
    raw = os.environ.get("MASCOPE_SENTRY_TRACES_RATE")
    if not raw:
        return None
    try:
        rate = float(raw)
    except ValueError:
        rate = None
    if rate is None or not 0.0 <= rate <= 1.0:
        logger.warning(
            f"MASCOPE_SENTRY_TRACES_RATE={raw!r} is not a number in [0, 1]; "
            "performance tracing stays OFF."
        )
        return None
    return rate or None


#: ``sys.argv[0]`` of an interpreter running code that is no Mascope program:
#: ``-`` for a script read from stdin (``python -``, as a prod job or an
#: operator's ``docker exec -i ... python - < script.py`` runs one), ``""``
#: for an interactive prompt, a script redirected without ``-``
#: (``python < script.py``) and an embedded interpreter, which Python 3.8+
#: starts with ``sys.argv == [""]``. ``-c`` is left out on purpose:
#: multiprocessing starts its spawn and forkserver children with it.
_AD_HOC_ARGV0 = frozenset({"-", ""})


def _is_ad_hoc_script() -> bool:
    """
    Tell whether this process runs code read from stdin or typed at a prompt.

    Such code is an operator's, not the product's: its typos and its own
    exceptions are terminal output, and reporting them would file them as
    production errors of the server it ran on. Python never starts with an
    empty ``sys.argv``; the ``bool`` check only guards against code that sets
    ``sys.argv = []`` itself, which then counts as a program.
    """
    return bool(sys.argv) and sys.argv[0] in _AD_HOC_ARGV0


def _init_sentry(environment: str, release: str | None) -> bool:
    """
    Initialize the Sentry SDK once, iff ``MASCOPE_SENTRY_DSN`` is set.

    Returns True when error reporting is active (DSN set and ``sentry-sdk``
    importable), so the caller appends the loguru sink handler. Idempotent: a
    second call after a successful init returns True without re-initializing.
    """
    global _sentry_ready
    if _sentry_ready:
        return True
    dsn = os.environ.get("MASCOPE_SENTRY_DSN")
    if not dsn:
        return False
    try:
        import sentry_sdk

        options = _sentry_options(environment, release)
    except ImportError:
        logger.warning(
            "MASCOPE_SENTRY_DSN is set but sentry-sdk is not installed; error "
            "reporting is OFF. Install mascope_runtime[sentry]."
        )
        return False

    sentry_sdk.init(dsn=dsn, **options)
    _sentry_ready = True
    return True


def _sentry_options(environment: str, release: str | None) -> dict:
    """
    The keyword arguments ``_init_sentry`` passes ``sentry_sdk.init``, DSN aside.

    Apart so a test can start a client on exactly these options with a
    transport that records what it would send. Written for sentry-sdk 3,
    which refuses an option it does not know, so a 2.x option left here
    fails the backend at start rather than going unnoticed.

    :raises ImportError: when sentry-sdk is not installed.
    """
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration
    from sentry_sdk.integrations.unraisablehook import UnraisablehookIntegration

    return {
        "environment": environment,
        # Friendly per-server identity in events/alerts: the runtime env name
        # (e.g. "site1"). Without this the SDK falls back to the container
        # hostname, which under Docker is an opaque container id.
        "server_name": os.environ.get("MASCOPE_ENV") or None,
        "release": release,
        # None unless MASCOPE_SENTRY_TRACES_RATE opts this server into
        # performance tracing (per-endpoint latency in GlitchTip). sentry-sdk 3
        # streams spans, which GlitchTip stores from 7.0 and drops before.
        "traces_sample_rate": _traces_sample_rate(),
        # Profiling stays off: sentry-sdk 3 profiles only when
        # profile_session_sample_rate is set, and GlitchTip drops profiles.
        "auto_session_tracking": False,  # GlitchTip drops sessions
        "data_collection": _SENTRY_DATA_COLLECTION,
        "max_request_body_size": "never",
        # sentry-sdk 3 attaches the capturing thread's stack to every message
        # event by default. A WARNING filed by the sink would carry the
        # sink's own frames and their variables, and an engineio line its
        # logging frames, which say nothing about the warning.
        "attach_stacktrace": False,
        "before_send": _filter_frame_variables,
        "before_breadcrumb": _filter_breadcrumb,
        "integrations": [
            StarletteIntegration(),
            FastApiIntegration(),
            # sentry-sdk 3 no longer turns the stdlib logging integration on
            # by itself, and files no event from it by default. Mascope's own
            # records reach monitoring through _sentry_sink; this files the
            # ERROR+ records of libraries that write to stdlib logging and not
            # through loguru - python-socketio's and python-engineio's - as
            # 2.x did. level=None sends no Sentry logs: they would be every
            # stdlib INFO record, which GlitchTip 6 would store as logs.
            LoggingIntegration(
                level=None,
                event_level=std_logging.ERROR,
                breadcrumb_level=std_logging.INFO,
            ),
            # Loguru's integration is no longer on by default either, and is
            # left off: _sentry_sink is how loguru records reach monitoring.
        ],
        # New in sentry-sdk 3's defaults: an exception Python could not raise
        # (one in a __del__ or a finalizer) filed as an error. It is printed
        # to stderr, as before; filing it is a change of its own.
        "disabled_integrations": [UnraisablehookIntegration],
    }


def _sentry_sink(message) -> None:
    """
    Loguru sink: forward a WARNING+ record to GlitchTip as a Sentry event.

    Installed as an extra loguru handler only when ``_init_sentry`` succeeded.
    Must never raise (a sink cannot) and must never call ``logger.*`` (recurses).
    """
    import sentry_sdk

    record = message.record
    # Loop guard: never re-report the SDK's own transport/worker errors. Matters
    # if stdlib logging is ever routed into loguru - a failed send logged on
    # "sentry_sdk.errors" would otherwise recurse back through this sink.
    name = str(record["name"])
    if name.startswith("sentry_sdk") or name.startswith("urllib3"):
        return
    if record["extra"].get(SENTRY_SKIP):
        return

    level_name = record["level"].name
    sentry_level = _SENTRY_LEVELS.get(level_name, level_name.lower())
    exc = record["exception"]  # loguru (type, value, traceback) tuple, or None
    message = record["message"]
    bound_fingerprint = record["extra"].get(SENTRY_FINGERPRINT)
    try:
        with sentry_sdk.new_scope() as scope:
            scope.set_level(sentry_level)
            scope.set_tag("log_level", level_name)
            scope.set_tag("logger", name)
            if bound_fingerprint is not None:
                scope.fingerprint = _fingerprint_parts(bound_fingerprint)
            if exc is not None:
                # The event is the exception; the line logged with it is where
                # the call site names what it was doing - which file, which
                # batch - and the exception alone rarely says. It goes in as
                # the event's log entry, shown beside the exception: monitoring
                # titles and groups an exception event by the exception's type
                # and message, so the entry changes neither. A scope processor
                # rather than a hand-built event keeps capture_exception doing
                # the building.
                def _add_log_entry(event, hint):
                    event["logentry"] = {"formatted": message}
                    return event

                scope.add_event_processor(_add_log_entry)
                sentry_sdk.capture_exception((exc.type, exc.value, exc.traceback))
            else:
                # Monitoring groups a message event by its text, and most
                # warnings embed the file, batch or id they are about, which
                # opened an issue per entity. Group by the call site instead.
                # One part, not three: GlitchTip concatenates the parts with
                # no separator before hashing. The line makes the key
                # release-sensitive - an edit above the call regroups it, and a
                # muted issue stops covering it - but once the f-string is
                # formatted there is no stabler key to group by.
                if bound_fingerprint is None:
                    scope.fingerprint = [
                        f"{name}:{record['function']}:{record['line']}"
                    ]
                sentry_sdk.capture_message(message)
    except Exception:
        # A sink must never raise, and must not logger.* here (loop guard).
        pass


class InterceptHandler(std_logging.Handler):
    """
    Route stdlib ``logging`` records into loguru.

    Installed on the stdlib root logger by ``RuntimeLogging.configure`` so
    records from libraries that use ``logging.getLogger`` (zarr, thermo
    reader, ...) reach the loguru handlers - the log files, the terminal,
    and (for WARNING+) the error-monitoring sink. Based on the recipe from
    the loguru documentation.
    """

    def emit(self, record: std_logging.LogRecord) -> None:
        # Get corresponding loguru level if it exists.
        level: str | int
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        # Find caller from where originated the logged message.
        frame, depth = inspect.currentframe(), 0
        while frame and (
            depth == 0 or frame.f_code.co_filename == std_logging.__file__
        ):
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(
            level, record.getMessage()
        )


highlight = re.compile("SUCCESS|WARNING|ERROR|CRITICAL")

palette = {
    "magenta": "#d8137f",
    "red": "#d65407",
    "orange": "#dc8a0e",
    "green": "#17ad98",
    "blue": "#149bda",
    "purple": "#796af5",
    "pink": "#c720ca",
    "white": "white",
}


class Stacktrace:
    """
    Dummy class for printing pretty stacktraces
    """

    pass


class RuntimeLogging:
    """
    Helper class to configure the runtime logger of a
    module.

    Since loguru configuration persists across modules,
    once we execute the `configure` method, we can just
    import `logger` from Loguru and the settings will
    persist. This is what the Runtime class does when
    exposing `runtime.logger`.

    Helper methods are here are mostly for formatting
    the CLI logs nicely.

    To be used with the `configure_logger` helper
    below.
    """

    _runtime: Runtime

    def __init__(self, runtime: Runtime) -> None:
        """
        Configures the runtime logger, saving the
        result to self._logger.

        :param runtime: The parent runtime context
        :type runtime: Runtime
        """
        self._runtime = runtime

    @property
    def runtime(self):
        """
        The parent runtime context.
        """
        return self._runtime

    @property
    def logger(self):
        """
        Get the configured logger.

        :return: the logger of the runtime module
        :rtype: loguru.Logger
        """
        return logger

    @property
    def dir(self):
        """
        Resolves the logging directory
        """
        return self.runtime.module.config.log_path

    def path(self, *args: list[str]):
        """
        Resolves the path relative to the logging directory

        :param *args: A list of path segments
        :type arg: list[str], optional
        :return: Resolved path
        :rtype: str
        """
        return os.path.join(self.dir, self.runtime.mode, *args)

    # module is not typed to prevent circular import
    def configure(self) -> None:
        """
        Configure the loguru logger, setting file and terminal logging
        handlers, log level formatting and other settings. Clears all
        previous configuration.

        :param module: the runtime module to configure the logging for
        :return: the loguru logger
        """
        # setup log path
        os.makedirs(self.path(), exist_ok=True)
        # define logging handlers
        file_handler = dict(
            sink=self.path(f"{{time:YYYY-MM-DD}}.{self.runtime.module.name}.log"),
            format=self.formatter(),
            level="INFO",  # avoid large file size
            enqueue=True,  # multiprocess safe
            serialize=True,  # output as JSON
            rotation=datetime.time(
                0, 0, 0, tzinfo=datetime.timezone.utc
            ),  # rotate daily at midnight UTC
            retention=datetime.timedelta(days=14),  # retain two weeks of files
            compression="zip",  # compress rotated files (~10x smaller on disk)
        )
        # stderr, so a command's stdout holds only its output: a redirected
        # `--dry-run` plan or a piped report carries no log line. The
        # containers, systemd units and the File Agent's console show both.
        terminal_handler = dict(
            sink=sys.stderr,
            format=self.formatter(),
            colorize=True,
            level=self.runtime.module.config.log_level.upper(),
            enqueue=True,  # multiprocess safe
            catch=True,
        )
        # Optional GlitchTip/Sentry error reporting, OFF unless MASCOPE_SENTRY_DSN
        # is set. Init here (once) so the SDK is live before the backend builds
        # FastAPI() - fast.py imports this Runtime first. Must run BEFORE
        # logger.remove(): its "SDK missing" warning needs a live handler.
        # The CLI never reports: its WARNING+ records are user-facing terminal
        # output (bad arguments, status notices), not operator signal, and a
        # DSN exported in the shell env would otherwise turn every CLI warning
        # into a GlitchTip event. Nor does a script read from stdin or a
        # prompt (``_is_ad_hoc_script``): importing a module there configures
        # this logging with the server's DSN, and the SDK's excepthook would
        # then report the script's own errors.
        is_cli = self.runtime.module.name == "cli"
        sentry_on = (
            not is_cli
            and not _is_ad_hoc_script()
            and _init_sentry(
                environment=str(self.runtime.mode), release=self.runtime.version
            )
        )

        # create fresh config
        logger.remove()  # remove old settings

        handlers = [terminal_handler] if is_cli else [file_handler, terminal_handler]
        if sentry_on:
            # The callable sink reads the record directly, so it ignores the
            # text `format` used above.
            handlers.append(
                dict(sink=_sentry_sink, level="WARNING", enqueue=False, catch=True)
            )

        # Bridge stdlib logging into loguru: without this, records emitted via
        # logging.getLogger reach neither the log files nor the monitoring
        # sink. force=True replaces handlers from any earlier configure().
        # The sink's loop guard already skips sentry_sdk/urllib3 records.
        std_logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)

        logger.configure(  # apply new settings
            handlers=handlers,
            levels=[
                dict(name="TRACE", color="<magenta>"),
                dict(name="DEBUG", color="<magenta>"),
                dict(name="INFO", color="<blue>"),
                dict(name="SUCCESS", color="<green>"),
                dict(name="WARNING", color="<yellow>"),
                dict(name="ERROR", color="<red><bold>"),
                dict(name="CRITICAL", color="<RED><bold>"),
            ],
            extra=dict(mod=self.runtime.module.name, key="", status_code="", method=""),
        )
        return logger

    def formatter(self) -> Callable[[loguru.Record], str]:
        """
        Factory that produces a format function used in
        the loguru logger.

        :return: the record formatting function
        """

        def format_record(record: loguru.Record):
            # STATUS

            # code
            raw_status_code = record["extra"]["status_code"]
            if isinstance(raw_status_code, str):
                if len(raw_status_code):
                    status_code = int(raw_status_code)
                else:
                    status_code = 0
            elif isinstance(raw_status_code, int):
                status_code = raw_status_code
            else:
                status_code = 0

            status_style = self.status_style(status_code)

            # FIELDS

            # overrides
            #  see the `query` method below
            override = record["extra"].get("override")
            if override:
                timestamp = override["time"]
                record["name"] = override["name"]
                record["function"] = override["function"]
                record["line"] = override["line"]
                record["extra"] = override["extra"]
                rich_exception = override["extra"].get("rich_exception")
            else:
                timestamp = "{time:HH:mm:ss.SSS!UTC}"
                rich_exception = None

            # head
            level = self.style("{level: >8}", "lvl")
            status = "{extra[status_code]: >3}"
            method = "{extra[method]: <7}"
            head = f"{timestamp} {level} " + status_style(f"{status} {method}")
            head_text = f"{record['level']} {record['extra']['status_code']} {record['extra']['method']}"

            # message
            record["extra"]["parsed_message"] = (
                record["message"]
                .replace(self.runtime.env.path(), "$env")
                .replace(self.runtime.path(), "$mascope")
            )
            message = "{extra[parsed_message]: <60}"
            message_text = f"{record['message']}"

            # tail
            module = record["extra"]["mod"]
            module_styled = self.style(
                module, f"fg {palette[self.runtime.config.color]}"
            )
            path = record["name"]
            func = record["function"]
            func_or_module = "[module]" if func == "<module>" else func
            line = record["line"]
            key = record["extra"]["key"]
            key_span = f"❯ {key}" if key and len(key) > 0 else ""
            tail = f"{module_styled} ❯ {path} ❯ {func_or_module}:{line} {key_span}"
            tail_text = f"{module} ❯ {path} ❯ {func}:{line} {key_span}"

            # highlight grep
            full_text = f"{head_text} {message_text} {tail_text}"
            grep = os.environ.get("MASCOPE_LOGGREP", None)
            match = grep in full_text if grep else highlight.match(full_text)
            tags = ["dim"] if not match else []

            # FORMAT
            # the newline after the styled part, so the line's reset code
            # ends it rather than starting the next line on the stream
            fmt = self.style(f" {head} {message} {tail}", *tags) + "\n"

            # TRACEBACKS
            output = io.StringIO()
            console = Console(file=output)
            trace_opt = record["extra"].get("trace", False)
            is_exception = record["exception"] is not None
            trace = None
            if is_exception:
                # pretty print exception traceback
                trace = Traceback.from_exception(*record["exception"])
            elif trace_opt:
                # construct stacktrace without exception
                trace = self.stacktrace(skip_frames=5)  # *
                # * we skip five frames in order to get directly to the
                # logger callsite, i.e. we avoid printing stack frames
                # from this module or loguru.
            if trace:
                # if trace exists, we add it to the message
                console.print("")
                console.print(trace)
                record["extra"]["rich_exception"] = output.getvalue()
                fmt += "{extra[rich_exception]}\n"
            elif rich_exception:
                record["extra"]["rich_exception"] = rich_exception
                fmt += "{extra[rich_exception]}\n"

            # format string
            return fmt

        # return the format function
        return format_record

    def style(self, msg: str, *tags: List[str]) -> str:
        """
        Helper for styling log messages

        :param msg: the message to style
        :param tags: list of tags to apply to the message
        :return: styled message string
        """
        # wrap style tags around msg
        start = ""
        for tag in tags:
            start += f"<{tag}>"
        end = ""
        for tag in reversed(tags):
            end += f"</{tag}>"
        return f"{start}{msg}{end}"

    def status_style(self, status_code: int) -> Callable:
        """
        Construct a status styling function from a status code.

        :param status_code: the status code
        :return: a styling function
        """

        # response
        def response(start):
            return start <= status_code and status_code < start + 100

        # color

        if response(100):
            # informational response
            def status_style(msg):
                return self.style(msg, "blue")
        elif response(200):
            # successful response
            def status_style(msg):
                return self.style(msg, "green")
        elif response(300):
            # redirection response
            def status_style(msg):
                return self.style(msg, "cyan")
        elif response(400):
            # client error response
            def status_style(msg):
                return self.style(msg, "bold", "yellow")
        elif response(500):
            # server error response
            def status_style(msg):
                return self.style(msg, "bold", "red")
        else:
            # other
            def status_style(msg):
                return self.style(msg, "magenta")

        return status_style

    def stacktrace(self, show_locals: bool = False, skip_frames: int = 0) -> Traceback:
        """
        Constructs a pretty stacktrace for situations where
        there is no exception.

        :param show_locals: whether to show local variables in the frame
        :param skip_frames: how many frames to skip in the begining
        :return traceback: a rich Traceback object
        """
        trace = None
        depth = 1
        while True:
            try:
                frame = sys._getframe(depth)
                depth += 1
            except Exception:
                break
            if depth > skip_frames:
                trace = TracebackType(trace, frame, frame.f_lasti, frame.f_lineno)
        exception = Exception("trace for debugging purposes (not a real exception)")
        stack = Traceback.extract(Stacktrace, exception, trace, show_locals=show_locals)
        return Traceback(stack, show_locals=show_locals)

    def query(
        self,
        level: str | None = "info",
        limit: int | None = None,
        grep: str | None = None,
        grep_context=25,
        from_datetime: str = None,
        to_datetime: str | None = None,
        interval: str | None = None,
        mode: RuntimeMode | None = None,
        service: str | None = None,
        json_output: bool = False,
    ):
        """
        Executes a query against dev or prod log files in the active runtime
        env.

        duckdb is used in-memory to injest all log files and filter the
        relevant fields and values.

        :param level: the log level above which to print
        :param limit: print only the `limit` most recent matching lines
        :param grep: a search pattern to filter log messages against
        :param grep_context: the number of rows before and after a `grep` match to include
        :param from_datetime: the start of the time range
        :param to_datetime: end of the time range
        :param interval: the width of the time range, e.g. '60d' or '60 days'
        :param mode: the runtime mode (dev or prod)
        :param service: only logs of one service/module (e.g. "backend")
        :param json_output: print raw NDJSON records instead of pretty lines
        """
        if from_datetime and to_datetime and interval:
            self.runtime.logger.error(
                "runtime.logging.query: cannot use 'from_datetime', 'to_datetime' and 'interval' together"
            )
            return
        if service and not re.fullmatch(r"[A-Za-z0-9_-]+", service):
            self.runtime.logger.error(
                f"runtime.logging.query: invalid service name {service!r}"
            )
            return
        if interval:
            normalized_interval = _normalize_interval(interval)
            if normalized_interval is None:
                self.runtime.logger.error(
                    f"runtime.logging.query: invalid interval {interval!r} - "
                    "give a number with a unit, e.g. '60d', '12h' or '60 days'"
                )
                return
            interval = normalized_interval

        # PREPARE - collect key variables and clauses. User-provided values go
        # through `params` (prepared-statement placeholders), never into the
        # SQL text: a quote in --grep or --from must not break (or inject
        # into) the query.
        pattern = f"*.{service}.log" if service else "*.log"
        log_dir = os.path.join(self.dir, mode or self.runtime.mode)
        log_path = os.path.join(log_dir, pattern)
        level_no = {
            "trace": 5,
            "debug": 10,
            "info": 20,
            "success": 25,
            "warning": 30,
            "error": 40,
            "critical": 50,
        }[level]
        limit_clause = f"LIMIT {int(limit)}" if limit else ""
        params: list = []
        from_clause = to_clause = ""
        if from_datetime:
            from_clause = "AND timestamp >= CAST(? AS TIMESTAMP)"
            params.append(from_datetime)
        if to_datetime:
            to_clause = "AND timestamp <= CAST(? AS TIMESTAMP)"
            params.append(to_datetime)
        if interval:
            if from_clause:
                to_clause = (
                    "AND timestamp <= CAST(? AS TIMESTAMP) + CAST(? AS INTERVAL)"
                )
                params.append(from_datetime)
                params.append(interval)
            elif to_clause:
                # the from-bound params must precede the to-bound one above
                from_clause = (
                    "AND timestamp >= CAST(? AS TIMESTAMP) - CAST(? AS INTERVAL)"
                )
                params = [to_datetime, interval] + params
            else:
                from_clause = (
                    "AND timestamp >= CAST(? AS TIMESTAMP) - CAST(? AS INTERVAL)"
                )
                params = [datetime.datetime.now().isoformat(), interval]

        # COLLECT - resolve the files to read. Rotated days exist only as
        # `.log.zip` archives, invisible to a `*.log` glob - without them a
        # query covers only the days not yet compressed, however wide the
        # requested time range. Rotation may also timestamp-suffix the stem,
        # so both archive shapes are matched.
        if service:
            archive_patterns = [f"*.{service}.log.zip", f"*.{service}.*.log.zip"]
        else:
            archive_patterns = ["*.log.zip"]
        archives = sorted(
            {
                path
                for archive_pattern in archive_patterns
                for path in glob.glob(os.path.join(log_dir, archive_pattern))
            }
        )
        sources = sorted(glob.glob(log_path))
        temp_dir = None
        if archives:
            temp_dir = tempfile.mkdtemp(prefix="mascope-log-query-")
            extracted, skipped = _extract_log_archives(archives, temp_dir)
            if skipped:
                self.runtime.logger.warning(
                    f"runtime.logging.query: skipped {skipped} unreadable log archive(s)"
                )
            if extracted:
                sources += sorted(glob.glob(os.path.join(temp_dir, "*.log")))

        try:
            # BUILD - construct the queries. The source paths come from the
            # runtime's own log dir and the temp dir above (never from user
            # input; the service name is validated), quoted for the SQL
            # literal all the same. ignore_errors skips malformed lines -
            # half-written records and truncated archive members occur in
            # production and must not fail the whole query.
            files_sql = ", ".join(
                "'" + source.replace("'", "''") + "'" for source in sources
            )
            base_query = f"""
                SELECT
                    json_extract(json, '$.record.time.repr')::TIMESTAMPTZ as timestamp,
                    json.record.level.name as level,
                    json.record.level.no as level_no,
                    json.record.extra.status_code as status,
                    json.record.extra.method as method,
                    json.record.message as message,
                    json.record.extra.mod as module,
                    json.record.name as path,
                    json.record.function as func,
                    json.record.line as line,
                    json.record.extra.key as key,
                    json
                FROM read_ndjson_objects([{files_sql}], ignore_errors=true)
                WHERE
                    level_no >= {level_no}
                    {from_clause}
                    {to_clause}
            """
            if not grep:
                # DESC + LIMIT selects the *most recent* N rows; the fetched
                # rows are reversed below so the printout still reads
                # oldest-first.
                query = f"""
                    WITH log AS (
                        {base_query}
                    )
                    SELECT
                      timestamp,
                      level,
                      message,
                      json
                    FROM log
                    ORDER BY log.timestamp DESC
                    {limit_clause}
                """
            elif grep:
                query = f"""
                    WITH log AS (
                        {base_query}
                    ),
                    context AS (
                        SELECT
                            log.*,
                            STRING_AGG(
                                CONCAT_WS(' ',
                                    log.level,
                                    log.status,
                                    log.method,
                                    log.message,
                                    CONCAT_WS(
                                        ' ❯ ',
                                        log.module,
                                        log.path,
                                        CONCAT(log.func, ':', log.line),
                                        log.key
                                    )
                                ),
                                ' '
                            )
                            OVER (
                                ORDER BY log.timestamp ROWS
                                BETWEEN {grep_context} PRECEDING
                                AND {grep_context} FOLLOWING
                            ) as context,
                        FROM log
                        ORDER BY log.timestamp
                    )
                    SELECT
                      timestamp,
                      level,
                      message,
                      json
                    FROM context ctx
                    WHERE ctx.context LIKE '%' || ? || '%'
                    ORDER BY ctx.timestamp DESC
                    {limit_clause}
                """
                params.append(grep)

            # EXECUTE - run the query and print the logs
            if not sources:
                # no log files to read (e.g. a --service that never logged):
                # an empty result, not a crash
                records = []
            else:
                duckdb = _duckdb()
                try:
                    with duckdb.connect() as conn:
                        records = conn.execute(query, params).fetchall()
                except duckdb.IOException:
                    # a file vanishing between the glob and the read (e.g.
                    # rotation mid-query) is an empty result, not a crash
                    records = []
        finally:
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
        # undo the DESC ordering used for LIMIT: print oldest-first
        records.reverse()
        for (
            timestamp,
            level,
            message,
            raw,
        ) in records:
            if json_output:
                # raw NDJSON pass-through for machine consumers: no loguru
                # re-emission, so no ANSI colors and no re-formatting
                print(raw)
                continue
            override = json.loads(raw)["record"]
            override["time"] = timestamp.isoformat().replace("T", " ")
            # Spoof the logger to pretend to log the original record rather
            # than from here. Level and message come from the decoded record,
            # not the raw JSON string slices, so escape sequences render.
            logger.bind(override=override).log(
                override["level"]["name"], override["message"]
            )
        if not json_output:
            print(
                f"\n\n  Printed {len(records)} lines of logs from {log_path.split('*')[0]}"
            )

    def gc(
        self,
        mode: RuntimeMode,
        before: str | None,
        retain: str | None,
        dryrun: bool = False,
    ) -> None:
        """
        Garbage collect stale or empty log files, either 'before' a specified date
        or excluding a time interval (in days, weeks or months) to 'retain'.

        Rotated `.log.zip` archives are collected alongside live `.log` files:
        they are dated the same way and hold most of what a log dir keeps, so
        sweeping only the live files would leave the retention this command
        reports unenforced.

        :param mode: the runtime mode (dev or prod)
        :param before: the maximum date before which to delete log files
        :param retain: a time interval for which to keep log files
        :param dryrun: don't actually delete anything, just print a preview
        """

        if not mode:
            self.runtime.logger.error(
                "runtime.logging.gc: mode must be specified (dev or prod)"
            )
            return
        if (before and retain) or not (before or retain):
            self.runtime.logger.error(
                "runtime.logging.gc: must specify either before or retain argument (not both)"
            )
            return

        if retain:
            normalized_retain = _normalize_interval(retain)
            if normalized_retain is None:
                self.runtime.logger.error(
                    f"runtime.logging.gc: invalid retain interval {retain!r} - "
                    "give a number with a unit, e.g. '14d' or '2 weeks'"
                )
                return
            with _duckdb().connect() as conn:
                max_date = conn.execute(
                    "SELECT current_date - CAST(? AS INTERVAL)", [normalized_retain]
                ).fetchall()[0][0]
        elif before:
            max_date = datetime.datetime.strptime(before, "%Y-%m-%d")

        total_count = 0
        empty_count = 0
        stale_count = 0
        skip_count = 0

        prefix = "[DRY RUN] " if dryrun else ""

        # Rotated days survive only as `.log.zip` containers, and they are the
        # bulk of what a log dir holds - collecting `*.log` alone leaves a
        # retention window the command reports as enforced but is not. Both
        # shapes carry the same `<YYYY-MM-DD>.` prefix, so the date below reads
        # off either. A zero-byte `.zip` is a rotation that died mid-write and
        # is swept as empty, exactly like a zero-byte `.log`.
        log_dir = os.path.join(self.dir, mode)
        targets = sorted(
            glob.glob(os.path.join(log_dir, "*.log"))
            + glob.glob(os.path.join(log_dir, "*.log.zip"))
        )
        for f in targets:
            raw_date = os.path.split(f)[-1].split(".")[0]
            parsed_date = datetime.datetime.strptime(raw_date, "%Y-%m-%d")
            stale = parsed_date < max_date
            empty = os.stat(f).st_size == 0
            descs = []
            descs.append("stale" if stale else "fresh")
            descs.append("empty" if empty else "non-empty")
            if stale or empty:
                self.runtime.logger.info(f"{prefix} deleting {' & '.join(descs)}: {f}")
                if not dryrun:
                    os.remove(f)
                total_count += 1
                if stale:
                    stale_count += 1
                if empty:
                    empty_count += 1
            else:
                self.runtime.logger.info(f"{prefix} skipping {' & '.join(descs)}: {f}")
                skip_count += 1
        empty_text = "as well as empty files" if empty_count > 0 else ""
        self.runtime.logger.info(
            f"{prefix} garbage collected log files older than {max_date}{empty_text}"
        )
        self.runtime.logger.info(
            f"{prefix} deleted a total of {total_count} files: {stale_count} stale & {empty_count} empty. Skipped {skip_count} files."
        )
