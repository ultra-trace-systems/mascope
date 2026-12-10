"""The mark on a close alternative that reads the row's own ion.

Two readings of one ion - ``C10H18O3`` through ``[M+Br]-`` and ``C10H19BrO3``
through ``[M-H]-`` - share their mass and envelope, so neither is the other's
rival: the run's rival set leaves a reading of the winner's own ion out
(``rival_set._rivals``, ``reading.ion == own.ion``), and the run stores such an
entry flagged ``same_ion``. That flag was set against the run's winner. A hand
assignment changes the winner and leaves the flags as they were: after **Use**
on a reading of another ion, the old ion's readings still say *same ion*,
though they are rivals now; after **Use** on a *same ion* entry, the displaced
winner goes back as a plain entry, though it reads the new winner's ion.

So the detail read sets the mark again from the ion the row holds now, as it
does the radical mark (``radical_marks``). The test is the one every pass asks
of two ions (``utils.ion_identity``), the engine's own when it stores the flag.
Only the served record carries the result; nothing stored changes, and the
engine's own readers of the stored flag (the partner gate, the list election,
the judging loop) still read what the run wrote.
"""

from __future__ import annotations

from mascope_tools.composition.utils import ion_identity


#: On a stored or served alternative, what says it reads the row's own ion.
SAME_ION = "same_ion"


def with_same_ion_marked(entries: list | None, ion_formula: str | None) -> list | None:
    """A row's alternatives with ``same_ion`` set from the row's present ion.

    :param entries: The stored entries, each naming its ion under
        ``ion_formula``. One of any other shape (an import's are untyped), or
        one naming no ion, is passed through with whatever flag it carries:
        there is nothing to compare.
    :param ion_formula: The row's ``ion_formula``. A row naming no ion marks
        nothing and passes its entries through as stored.
    :return: The entries in their order. An entry of the row's ion carries
        ``same_ion`` True; one of another ion carries no ``same_ion`` key. The
        changed ones are copied: the list given may be the stored one, which
        is left as it is.
    """
    own = ion_identity(ion_formula)
    if not entries or own is None:
        return entries
    return [_marked(entry, own) for entry in entries]


def _marked(entry, own: tuple[str, str]):
    """One entry, its ``same_ion`` key set against the row's ion."""
    if not isinstance(entry, dict):
        return entry
    ion = ion_identity(entry.get("ion_formula"))
    if ion is None:
        return entry
    if ion == own:
        return entry if entry.get(SAME_ION) is True else {**entry, SAME_ION: True}
    if SAME_ION not in entry:
        return entry
    return {key: value for key, value in entry.items() if key != SAME_ION}
