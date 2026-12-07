"""
Whether this backend's shared names carry its runtime env, and the env's token.

Dev instances share one hostname and one Redis. The session cookie's name
(``_resolve_cookie_name`` in ``api/new/auth/config.py``) and the Redis scope
(``mascope_backend.redis_scope``) both carry the env in dev, decided here, so
the two never disagree about whether an instance is scoped. A leaf module: the
socket storage imports it, and the auth config imports the socket modules.
"""

import hashlib
import os
import re

from mascope_runtime import RuntimeMode, is_valid_env_name


#: Token for a runtime whose env name is missing entirely. Anything is better
#: than falling back to the bare name here: that is the prod name, and it is
#: precisely the shared one every other unscoped stack - including a local demo
#: stack, which runs in prod mode - already answers to.
UNKNOWN_ENV_TOKEN = "unknown"


def env_scoped(mode: RuntimeMode) -> bool:
    """
    Whether cookie names and Redis names carry the runtime env.

    Defaults to ``True`` in dev and ``False`` in prod. Override with the
    ``MASCOPE_COOKIE_SCOPED`` env var, which exists because ``mode`` is a
    weaker signal than it looks: it is read from the shared
    ``.runtime/state.json``, with no env var of its own, and every
    ``mascope prod ...`` invocation writes ``mode.override`` there and never
    clears it. A dev backend that starts after one of those reads "prod",
    silently drops back to the shared names, and the sessions start
    clobbering each other again with nothing in the log to say why. The
    override is the way out, and mirrors ``MASCOPE_COOKIE_SECURE`` in the auth
    config.

    :param mode: The runtime mode ("dev" or "prod").
    :return: ``True`` to put the env into the names.
    """
    override = os.environ.get("MASCOPE_COOKIE_SCOPED")
    if override is not None:
        return override.strip().lower() in ("1", "true", "yes", "on")
    return mode != "prod"


def env_token(env: str | None) -> str:
    """
    A cookie-safe token that is unique to ``env``.

    A cookie name is an RFC 6265 token, which excludes separators such as "/"
    and " ". Envs created through the CLI already match
    ``mascope_runtime.ENV_NAME_PATTERN`` and are used verbatim, which is what
    keeps the common name readable (``mascope_auth_wt-my-feature``). The token
    holds no ``:`` either, so a Redis key it is put into cannot read as
    another env's.

    ``MASCOPE_ENV`` is taken as given, though, so anything else has to be
    encoded. Folding the offending characters onto "_" is not enough on its
    own: it is not injective, so "wt a" and "wt_a" would land on one name and
    re-create exactly the collision this scoping exists to remove - silently,
    since nothing downstream can tell two envs apart once their names match.
    The folded form is therefore disambiguated with a digest of the raw env.
    ``blake2b`` rather than ``hash()``: this has to agree across processes and
    restarts, and ``hash()`` is salted per process.

    :param env: The active runtime env, e.g. "default" or "wt-my-feature".
    :return: A non-empty RFC 6265 token unique to ``env``.
    """
    if is_valid_env_name(env):
        return env
    if not env:
        return UNKNOWN_ENV_TOKEN
    folded = re.sub(r"[^A-Za-z0-9_-]+", "_", env)
    digest = hashlib.blake2b(env.encode("utf-8"), digest_size=4).hexdigest()
    return f"{folded}-{digest}"
