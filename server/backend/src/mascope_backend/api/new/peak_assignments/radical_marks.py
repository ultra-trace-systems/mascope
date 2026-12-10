"""The mark on a close alternative that is a radical beside a molecule.

A radical is no rival to a molecule: the run's rival set leaves one out of a
closed-shell winner's rivals (``rival_set._rivals``, decision MAS-979). A row's
``alternatives`` list what else was read on the peak, radicals included, so
what serves them says which ones the rule leaves out. The mark is made when the
row is read and stored on none, so it reads the winner the row holds now, on
runs of any build.
"""

from __future__ import annotations

from mascope_tools.composition.heuristic_filter import neutral_is_closed_shell


#: On a served alternative, what says it is a radical beside a closed-shell
#: winner, and so no rival of it. Absent on every other entry.
RADICAL_BESIDE_MOLECULE = "radical_beside_molecule"


def with_radicals_marked(entries: list | None, winner: str | None) -> list | None:
    """A row's alternatives, or their scores, with the radicals its
    closed-shell winner leaves out marked.

    :param entries: The entries, each naming its neutral under
        ``assigned_formula``; one of any other shape (an import's are
        untyped) is passed through.
    :param winner: The row's ``assigned_formula``. A radical one, and a row
        that commits none, mark nothing.
    :return: The entries in their order, the marked ones copied: the list
        given may be the stored one, which is left as it is.
    """
    if not entries or not winner or not neutral_is_closed_shell(winner):
        return entries
    return [
        {**entry, RADICAL_BESIDE_MOLECULE: True} if _is_radical(entry) else entry
        for entry in entries
    ]


def _is_radical(entry) -> bool:
    """Whether an entry names an odd-electron neutral."""
    return isinstance(entry, dict) and not neutral_is_closed_shell(
        str(entry.get("assigned_formula") or "")
    )
