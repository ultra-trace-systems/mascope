"""Whether a species holds an unpaired electron, read off its electron count.

``heuristic_filter.neutral_is_closed_shell`` reads a neutral off its DBE, which
counts a halogen as a hydrogen and knows no metal. An ion asks for more: its
charge, and the atoms its channel brings, the sodium of ``[M+Na]+`` among them.
Its electrons are its atoms' less its charge, and an odd number leaves one
unpaired.
"""

from __future__ import annotations

import re

from IsoSpecPy import PeriodicTbl

from mascope_tools.composition.custom_elements import CUSTOM_ELEMENTS
from mascope_tools.composition.utils import parse_composition


__all__ = ["has_odd_electron"]


#: The charge an ion formula ends in: its signs, one per charge.
_CHARGE = re.compile(r"[+-]+$")


def _atomic_number(symbol: str) -> int:
    """An element's atomic number, a labelled atom's (``^N``) its element's."""
    custom = CUSTOM_ELEMENTS.get(symbol)
    return PeriodicTbl.symbol_to_atomic_number[
        custom.base_element if custom is not None else symbol
    ]


def has_odd_electron(formula: str | None) -> bool | None:
    """Whether a neutral or an ion holds an odd number of electrons.

    A radical makes an ion with an odd electron through most channels, as HO2
    makes ``HBrO2-`` through ``[M+Br]-``. Through a channel that brings an odd
    electron of its own, ``[M+Br2]-`` or ``[M]-.``, its ion is a closed shell,
    which a molecule makes as well, and a molecule's ion is the radical.

    :param formula: A neutral's formula, or an ion's with the signs of its
        charge at its end (``C6H13O6+``, ``C10H22N2O4++``).
    :return: None where the formula, or an element of it, cannot be read.
    """
    text = str(formula or "").strip()
    found = _CHARGE.search(text)
    signs = found.group(0) if found else ""
    try:
        counts = parse_composition(text[: len(text) - len(signs)])
        atoms = {symbol: int(count) for symbol, count in counts.items() if count}
        electrons = sum(_atomic_number(s) * count for s, count in atoms.items())
    except Exception:  # noqa: BLE001 - a formula nothing reads has no count
        return None
    if not atoms:
        return None
    return (electrons - signs.count("+") + signs.count("-")) % 2 == 1
