"""
Non-finite floats in payloads sent to the browser.

NaN and +/-Infinity are Python floats but not JSON. A strict encoder
(Starlette's ``JSONResponse`` renders with ``allow_nan=False``) raises on
them, and a lenient one (the stdlib default) writes the bare literals ``NaN``
and ``Infinity``, which ``JSON.parse`` in the browser rejects. Both transports
map them to ``null`` with :func:`non_finite_to_none`: the Socket.IO codec on
every packet, an ``@api_route`` response only when its strict render fails.

A numpy scalar other than ``float64`` is not JSON either. The Socket.IO codec
converts it with :func:`numpy_scalars_to_python`; an ``@api_route`` response
converts it only when ``jsonable_encoder`` refuses the body. Both log a
WARNING that names the event or the route, since the emitter should have
sent a Python value itself.
"""

import math
from typing import Any

import numpy as np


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


def numpy_scalars_to_python(value: Any) -> tuple[Any, bool]:
    """
    :func:`non_finite_to_none`, with numpy scalars converted on the way.

    A numpy scalar that is not a ``float64`` (a ``float32``, an ``int64``, a
    ``bool_``) is not JSON to the stdlib encoder, so one of them anywhere in
    a payload loses the whole message. Each is replaced by its Python value
    (``.item()``) *before* the non-finite check, so a ``float32`` NaN ends as
    ``None`` like any other NaN rather than as a bare ``NaN`` literal, which
    a ``default=`` hook on ``json.dumps`` would write.

    The ``float`` branch comes first, so a ``float64`` - a ``float`` subclass,
    and the numpy scalar a payload usually carries - costs what it costs in
    :func:`non_finite_to_none` and does not count as converted; so does
    ``str_``, already a ``str``. A numpy array is not converted: it fails in
    the encoder as it always has, and so does a scalar whose ``.item()`` is
    numpy again (``longdouble``, ``clongdouble``), which has no Python value
    to send. A numpy dict key is converted too, since ``json.dumps`` refuses
    it just the same; a ``str`` key, the usual one, is checked first.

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
        if isinstance(item, np.generic) and not isinstance(item, str):
            python = item.item()
            if isinstance(python, np.generic):
                return item
            converted = True
            return walk(python)
        return item

    def walk_key(key: Any) -> Any:
        nonlocal converted
        if isinstance(key, str) or not isinstance(key, np.generic):
            return key
        python = key.item()
        if isinstance(python, np.generic):
            return key
        converted = True
        return python

    return walk(value), converted
