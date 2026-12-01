"""
Undoing a hand assignment: the row as it was before, and the record of both.

Committing the winner an edit displaced is its undo: *Use* on the first close
alternative of a hand-assigned row, or *Undo* on the card's note. It is a
**restore**, not one more hand assignment. A row the run assigned comes back
as the run left it, its source, tier, level, provenance and alternatives
included, so nothing marks it as assigned by hand. A row that was itself
assigned by hand comes back as that assignment, with its own note, which can
be undone in turn. Nothing is judged again and no isotope peak is claimed.

The row comes from the state its edit kept (``row_archive.row_state``). An
edit made before states were kept has only the displaced winner
(``row_archive.previous_winner``). Where that winner was an engine's main peak,
the undo puts back what its archive holds (:func:`_from_winner`), which is all
but its level and the rest of the run's provenance. Where it was a person's,
or an isotope peak, the archive holds neither that edit's own note nor the
peak's owner, so committing it stays a hand assignment.

**The record** is :data:`row_archive.UNDONE` on the row's provenance: each
hand edit undone, who made it and when, and who undid it and when. A later
hand edit carries it on (:func:`with_history`), and the next run of the
sample rebuilds the row without it, as it does every edit. It also holds the
archive of demoted isotopologues an undo leaves unused, as a row with no
``manual`` block has nowhere else to keep it.
"""

from mascope_backend.api.new.peak_assignments.hand_claims import (
    ENGINE_SOURCES,
    is_claimed_line,
    show_owner,
)
from mascope_backend.api.new.peak_assignments.hand_lines import HAND_ACTIONS
from mascope_backend.api.new.peak_assignments.identification_level import (
    IDENTIFICATION_LEVEL,
)
from mascope_backend.api.new.peak_assignments.row_archive import (
    REPLACED,
    STATE_COLUMNS,
    UNDONE,
    clean,
    previous_winner,
    push_alternative,
    put_back,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_UNASSIGNED,
    SOURCE_MANUAL,
)
from mascope_backend.api.new.peak_assignments.tiers import TIERS
from mascope_backend.db import PeakAssignment


#: How many undone edits a row's record keeps, the newest of them.
MAX_UNDONE = 20


def manual_of(provenance) -> dict:
    """A provenance's manual block, or an empty one. The blob is JSON an
    imported run could have written anything into."""
    manual = provenance.get("manual") if isinstance(provenance, dict) else None
    return manual if isinstance(manual, dict) else {}


def _undone_of(provenance) -> dict:
    undone = provenance.get(UNDONE) if isinstance(provenance, dict) else None
    return undone if isinstance(undone, dict) else {}


def archived_lines(provenance) -> list:
    """The isotopologues a row's edits stripped and have not put back."""
    for record in (manual_of(provenance), _undone_of(provenance)):
        if isinstance(record.get("demoted"), list):
            return record["demoted"]
    return []


def with_history(provenance: dict, before, replaced: dict) -> dict:
    """A hand edit's provenance, with the row it replaced and the edits undone
    on the row before it.

    :param provenance: The provenance the edit writes, with its manual block.
    :param before: The row's provenance before the edit.
    :param replaced: The row's state before the edit.
    """
    edits = _undone_of(before).get("edits")
    return clean(
        {
            **provenance,
            "manual": {**provenance["manual"], REPLACED: replaced},
            UNDONE: {"edits": edits} if edits else None,
        }
    )


def _from_winner(row: PeakAssignment, winner: dict) -> dict:
    """The state an edit that kept none left of an engine's winner.

    Its level is not in the archive, so the row states none. A runner-up the
    edit promoted goes back to the list it was taken from.
    """
    judgement = winner.get("engine_judgement")
    alternatives = list(row.alternatives or [])[1:]
    if manual_of(row.provenance).get("action") == "promote_alternative":
        alternatives = push_alternative(alternatives, previous_winner(row))
    return {
        **{column: winner.get(column) for column in STATE_COLUMNS},
        "level": None,
        "alternatives": alternatives or None,
        "provenance": clean(
            {
                "plausibility": winner.get("plausibility"),
                **(judgement if isinstance(judgement, dict) else {}),
            }
        )
        or None,
    }


def undo_state(row: PeakAssignment, index: int) -> dict | None:
    """The state committing an alternative would restore, where it is an undo.

    It is one when the entry is the winner the row's last edit displaced: the
    head of the list, verbatim what the edit's record holds.

    Every value is on its way into a typed column out of a JSON blob, so a
    state that names an unknown role, tier or source, or another formula than
    its winner's, is not used. The caller checks the rest
    (``curation._validated_candidate``).

    :param row: The row as it stands, hand-assigned.
    :param index: The alternative's position in the row's list.
    :return: The state, or None where the commit is a hand assignment.
    """
    manual = manual_of(row.provenance)
    winner = manual.get("previous")
    if (
        index != 0
        or row.source != SOURCE_MANUAL
        or manual.get("action") not in HAND_ACTIONS
        or not isinstance(winner, dict)
        or not row.alternatives
        or row.alternatives[0] != winner
    ):
        return None
    state = manual.get(REPLACED)
    if not isinstance(state, dict):
        # It recorded no owner either, which a line needs.
        if winner.get("role") != ROLE_M0:
            return None
        state = _from_winner(row, winner)
    provenance = state.get("provenance")
    alternatives = state.get("alternatives")
    by_hand = manual_of(provenance).get("action") in HAND_ACTIONS or is_claimed_line(
        provenance
    )
    usable = (
        state.get("assigned_formula") == winner.get("assigned_formula")
        and state.get("role") in (ROLE_M0, ROLE_ISO_CHILD)
        and state.get("tier") in TIERS
        and (
            state.get("source") in (None, *ENGINE_SOURCES)
            or (state.get("source") == SOURCE_MANUAL and by_hand)
        )
        and isinstance(provenance, dict | None)
        and isinstance(alternatives, list | None)
    )
    return state if usable else None


def release_line(line: PeakAssignment, at: str | None) -> bool:
    """Give back a row the undone edit claimed as its M0's isotope peak.

    Only a row that edit claimed, told by the instant both records carry, and
    only one whose claim kept the row it took: an unassigned peak. That is the
    run's, or the old formula's isotope peak the same edit demoted first
    (``hand_claims``, MAS-1366), which the undo then restores from the M0's
    archive as the run's isotope peak it was.

    :param line: A row the M0 owns.
    :param at: The undone edit's instant.
    :return: Whether the row is the run's again.
    """
    manual = manual_of(line.provenance)
    state = manual.get(REPLACED)
    if (
        not is_claimed_line(line.provenance)
        or manual.get("at") != at
        or not isinstance(state, dict)
        or state.get("role") != ROLE_UNASSIGNED
        or state.get("assigned_formula")
    ):
        return False
    put_back(line, state)
    return True


def show_restored_owner(line: PeakAssignment, m0: PeakAssignment) -> None:
    """Give an owned line what it shows of an M0 an undo put back.

    As ``hand_claims.show_owner`` does, and where that M0 states no level, as
    in an imported run, its line states none either.

    :param line: A line the M0 owns.
    :param m0: The M0, put back.
    """
    if IDENTIFICATION_LEVEL in (m0.provenance or {}):
        show_owner(line, m0)
        return
    provenance = dict(line.provenance or {})
    provenance.pop(IDENTIFICATION_LEVEL, None)
    line.provenance, line.level = provenance or None, None


def record_undo(
    row: PeakAssignment,
    before: dict,
    *,
    formula: str | None,
    mechanism_id: str | None,
    demoted: list,
    **outcome,
) -> None:
    """Write the undone edit on the row it was undone on.

    :param row: The row, put back.
    :param before: Its provenance before the undo.
    :param formula: The formula the undone edit gave it, and
    :param mechanism_id: its adduct.
    :param demoted: The archive of demoted isotopologues the undo leaves.
    :param outcome: Who undid the edit and when, and what it did to the
        isotope peaks.
    """
    edit = manual_of(before)
    edits = _undone_of(before).get("edits")
    entry = clean(
        {
            **{key: edit.get(key) for key in ("action", "scored_by", "user_id", "at")},
            "assigned_formula": formula,
            "ionization_mechanism_id": mechanism_id,
            "previous_formula": row.assigned_formula,
            **{key: value or None for key, value in outcome.items()},
        }
    )
    provenance = dict(row.provenance or {})
    undone = {"edits": [*(edits if isinstance(edits, list) else []), entry]}
    undone["edits"] = undone["edits"][-MAX_UNDONE:]
    manual = manual_of(provenance)
    if demoted and manual:
        provenance["manual"] = {**manual, "demoted": demoted}
    elif demoted:
        undone["demoted"] = demoted
    row.provenance = {**provenance, UNDONE: undone}
