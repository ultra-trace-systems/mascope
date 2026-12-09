"""Tests: what holds a secret outside the auth package is named, or kept out of
a repr, so error reports filter it.

An exception reported to the error tracker carries the variables of
Mascope's frames. sentry-sdk filters a variable by its own name, and the
runtime filters what a dict or a repr holds by the keys inside it
(``_filter_frame_variables`` in ``mascope_runtime.logging``). A bare string
or a tuple has no key inside it, so a local that holds one is named as the
filter filters. A dataclass that holds a token leaves it out of its repr,
which a log line or a frame variable would show.
"""

import inspect

import pytest

# Before the user manager's service: that module and the auth package import
# each other, and only the package's side may start the cycle.
import mascope_backend.api.new.auth  # noqa: F401
from mascope_backend.api.lib import rate_limit
from mascope_backend.api.new.users.password.generate import generate_random_password
from mascope_backend.api.new.users.user_manager.service import UserManager
from mascope_backend.file_converter.socket.client import (
    FileConverterSocketClient,
    _FileRejections,
)
from mascope_backend.file_converter.socket.session import FileContext
from mascope_runtime.logging import _is_filtered_name


TOKEN = "-".join(("converter", "access", "token"))


def _code(function):
    """The code of a function, beneath any decorator."""
    return inspect.unwrap(function).__code__


def _inner_code(function, name: str):
    """The code of the function ``name`` defined inside ``function``."""
    (code,) = [
        const
        for const in _code(function).co_consts
        if inspect.iscode(const) and const.co_name == name
    ]
    return code


@pytest.mark.parametrize(
    ("code", "names"),
    [
        pytest.param(
            _code(UserManager.validate_password),
            ("password", "lowered_password"),
            id="validate_password",
        ),
        pytest.param(
            # What was typed as the username is occasionally a password.
            _code(UserManager.on_after_login),
            ("login_identity",),
            id="on_after_login",
        ),
        pytest.param(
            _code(generate_random_password),
            ("password_chars",),
            id="generate_random_password",
        ),
        pytest.param(
            _code(rate_limit._account_digest),
            ("login_identity", "normalized_identity"),
            id="_account_digest",
        ),
        pytest.param(
            _code(rate_limit._account_limit_key),
            ("login_identity",),
            id="_account_limit_key",
        ),
        pytest.param(
            _code(rate_limit.enforce_login_rate_limit),
            ("login_identity",),
            id="enforce_login_rate_limit",
        ),
        pytest.param(
            _code(rate_limit.clear_login_rate_limit),
            ("login_identity",),
            id="clear_login_rate_limit",
        ),
        pytest.param(
            # The converter's (token, code) pair for a rejected event.
            _inner_code(
                FileConverterSocketClient._acknowledgement_handler,
                "on_acknowledgement",
            ),
            ("token_and_code",),
            id="on_acknowledgement",
        ),
    ],
)
def test_a_local_that_holds_a_secret_is_named_to_be_filtered(code, names):
    held = code.co_varnames + code.co_cellvars
    for name in names:
        assert name in held
        assert _is_filtered_name(name)


def test_a_file_context_leaves_its_token_out_of_its_repr():
    """A context is logged, and is a frame variable of most converter work."""
    context = FileContext(
        filename="sample.raw",
        user_id=1,
        username="file-agent",
        role_id=1,
        access_token=TOKEN,
    )

    assert TOKEN not in repr(context)
    assert "sample.raw" in repr(context)


def test_a_files_rejections_leave_the_token_out_of_their_repr():
    """Both fields hold the token: the one held back, and each one logged."""
    rejections = _FileRejections(token=TOKEN, reported={(TOKEN, "a-code")})

    assert TOKEN not in repr(rejections)
