"""
Non-finite floats in payloads sent to the browser.

NaN and +/-Infinity are Python floats but not JSON. A strict encoder
(Starlette's ``JSONResponse`` renders with ``allow_nan=False``) raises on
them, and a lenient one (the stdlib default) writes the bare literals ``NaN``
and ``Infinity``, which ``JSON.parse`` in the browser rejects. Both transports
map them to ``null`` with :func:`non_finite_to_none`: the Socket.IO codec on
every packet, an ``@api_route`` response only when its strict render fails.

A numpy number or boolean other than ``float64`` is not JSON either. The
Socket.IO codec converts it with :func:`numpy_scalars_to_python`; an
``@api_route`` response converts it only when ``jsonable_encoder`` refuses
the body. Both log a WARNING that names the event or the route, since the
emitter should have sent a Python value itself.

Only numbers and booleans are converted, as :func:`is_numpy_json_scalar`
defines them for both. A numpy date, duration, bytes or void value fails as
any other value JSON cannot carry: its ``.item()`` is no answer to send - a
``datetime64[ns]`` gives an integer of nanoseconds - so the emitter has to
choose the format itself.
"""

import math
import re
from collections import Counter
from typing import Any

import numpy as np


# The numpy scalars both transports convert to their Python value: numbers
# and booleans, whose ``.item()`` is the same number or truth value. numpy
# files ``timedelta64`` under ``np.signedinteger``, but it is a duration, and
# its ``.item()`` an integer of nanoseconds or a ``timedelta``: it is not one.
NUMPY_JSON_SCALARS = (np.number, np.bool_)
_NOT_NUMBERS = (np.timedelta64,)

# A dict key that reads as a field name: lower-case snake_case, as the API's
# fields are. Any other key (a formula, an id, a file name, a number) is taken
# for data, which a log line should not carry. Data that happens to be a
# lower-case word cannot be told from a field, and is shown.
_FIELD_NAME = re.compile(r"[a-z_][a-z0-9_]{0,63}")


def is_numpy_json_scalar(value: Any) -> bool:
    """
    Whether ``value`` is a numpy scalar both transports send as its Python value.

    :param value: Any value of a payload
    :type value: Any
    :return: ``True`` for a numpy number or boolean, ``False`` for anything
        else, a numpy date, duration, bytes or void value included
    :rtype: bool
    """
    if isinstance(value, _NOT_NUMBERS):
        return False
    return isinstance(value, NUMPY_JSON_SCALARS)


def non_finite_to_none(value: Any) -> Any:
    """
    Replace every non-finite float in a JSON-shaped payload with ``None``.

    Walks dict values, lists and tuples; a tuple comes back as a list, which
    is what JSON makes of it anyway. Only floats are mapped, numpy's
    ``float64`` included since it subclasses ``float``. Text is left alone,
    so a formula string "NaN" survives, and so are dict keys.

    :param value: A payload of dicts, lists, tuples and scalars
    :type value: Any
    :return: The payload with NaN and +/-Infinity replaced by ``None``
    :rtype: Any
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: non_finite_to_none(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [non_finite_to_none(item) for item in value]
    return value


def non_finite_paths(value: Any) -> Counter[str]:
    """
    Where a JSON-shaped payload holds non-finite floats, and how many.

    Finds the floats :func:`non_finite_to_none` replaces. A path joins dict
    keys with dots and writes every list position as ``[]``, so one column of
    a table is one path: ``data[].height``. A key that is not
    lower-case snake_case, as the API's field names are, is written ``*``,
    which keeps data used as a key, such as a formula or an id, out of the
    log. A payload that is itself a non-finite float has the path
    ``(top level)``.

    A walk of its own, for a caller that already knows the payload holds such
    a float: the Socket.IO codec and the strict render do not pay for it.

    :param value: A payload of dicts, lists, tuples and scalars
    :type value: Any
    :return: The number of non-finite floats at each path
    :rtype: Counter[str]
    """
    counts: Counter[str] = Counter()
    # The steps down to the value being looked at, joined only at a find.
    steps: list[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, float):
            if not math.isfinite(item):
                counts["".join(steps).removeprefix(".") or "(top level)"] += 1
        elif isinstance(item, dict):
            for key, inner in item.items():
                named = isinstance(key, str) and _FIELD_NAME.fullmatch(key)
                steps.append(f".{key}" if named else ".*")
                walk(inner)
                steps.pop()
        elif isinstance(item, (list, tuple)):
            steps.append("[]")
            for inner in item:
                walk(inner)
            steps.pop()

    walk(value)
    return counts


def numpy_scalars_to_python(value: Any) -> tuple[Any, bool]:
    """
    :func:`non_finite_to_none`, with numpy scalars converted on the way.

    A numpy number or boolean that is not a ``float64`` (a ``float32``, an
    ``int64``, a ``bool_``) is not JSON to the stdlib encoder, so one of them
    anywhere in a payload loses the whole message. Each is replaced by its
    Python value (``.item()``) *before* the non-finite check, so a ``float32``
    NaN ends as ``None`` like any other NaN rather than as a bare ``NaN``
    literal, which a ``default=`` hook on ``json.dumps`` would write.

    The ``float`` branch comes first, so a ``float64`` - a ``float`` subclass,
    and the numpy scalar a payload usually carries - costs what it costs in
    :func:`non_finite_to_none` and does not count as converted; so does
    ``str_``, already a ``str``. Only what :func:`is_numpy_json_scalar`
    accepts is converted. A numpy date, duration, bytes or void value is left
    as it is and fails in the encoder as any other value JSON cannot carry:
    ``.item()`` would make a ``datetime64[ns]`` an integer of nanoseconds,
    a wrong value sent with no error. A numpy array is not converted either,
    and neither is a number whose ``.item()`` is numpy again (``longdouble``,
    ``clongdouble``), which has no Python value to send. A numpy dict key is
    converted too, since ``json.dumps`` refuses it just the same; a ``str``
    key, the usual one, is checked first.

    :param value: A payload of dicts, lists, tuples and scalars
    :type value: Any
    :return: The payload with numpy scalars as Python values and NaN and
        +/-Infinity replaced by ``None``, and whether any numpy scalar was
        converted, so the caller can say that one was sent
    :rtype: tuple[Any, bool]
    """
    converted = False

    def walk(item: Any) -> Any:
        nonlocal converted
        if isinstance(item, float):
            return item if math.isfinite(item) else None
        if isinstance(item, dict):
            return {
                key if type(key) is str else walk_key(key): walk(inner)
                for key, inner in item.items()
            }
        if isinstance(item, (list, tuple)):
            return [walk(inner) for inner in item]
        if is_numpy_json_scalar(item):
            python = item.item()
            if isinstance(python, np.generic):
                return item
            converted = True
            return walk(python)
        return item

    def walk_key(key: Any) -> Any:
        nonlocal converted
        if not is_numpy_json_scalar(key):
            return key
        python = key.item()
        if isinstance(python, np.generic):
            return key
        converted = True
        return python

    return walk(value), converted
