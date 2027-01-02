"""
What a hand edit keeps of the row it replaces.

Two records, for two readers. :func:`previous_winner` is the displaced winner
in the shape of an alternative: it goes to the head of the row's
``alternatives``, where a person can read it and *Use* it. :func:`row_state`
is the row itself, every column an edit writes, with its alternatives and its
provenance: what an undo puts back (``hand_undo``), so the row is again what
it was and not a fresh assignment of the same formula.

Nothing here reads or writes the database.
"""

from mascope_backend.api.new.peak_assignments import unexplained
from mascope_backend.api.new.peak_assignments.config import MAX_ALTERNATIVES_CEILING
from mascope_backend.api.new.peak_assignments.identification_level import (
    is_stated,
    keep_older_scale_apart,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ACTION_DEMOTE_ISOTOPOLOGUE,
    ROLE_UNASSIGNED,
    SOURCE_MANUAL,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_UNASSIGNED,
    TIERS,
    normalize_tier,
)
from mascope_backend.api.new.peak_assignments.unexplained import (
    CLEARED_BY_HAND,
    UNEXPLAINED,
)
from mascope_backend.db import PeakAssignment


#: The key of a manual block that holds the whole row its edit replaced
#: (:func:`row_state`).
REPLACED = "replaced"

#: The provenance key that records the hand edits undone on a row
#: (``hand_undo``). Beside ``manual`` and never in it: a ``manual`` block says
#: a person's choice holds the row now, and an undone one does not.
UNDONE = "undone"

#: How many edits back one row can be undone in full. Each state holds the
#: manual block of the one before, so the chain grows with every edit of a row,
#: in a JSON column on the highest-volume table. Past the bound an undo reads
#: the displaced winner alone, as it does for an edit made before states were
#: kept.
MAX_UNDO_DEPTH = 8

#: The columns a hand edit writes, but for the two JSON ones.
STATE_COLUMNS = (
    "role",
    "assigned_formula",
    "ion_formula",
    "ionization_mechanism_id",
    "isotope_label",
    "isotope_formula",
    "source",
    "fit_score",
    "mz_error_ppm",
    "abundance_error",
    "tier",
    "engine_tier",
    "engine_level",
    "level",
    "target_compound_id",
    "target_ion_id",
    "owner_peak_assignment_id",
)

#: Provenance keys that describe the engine's arbitration and calibration of
#: the row's *previous* winner. They are archived with that winner and none of
#: them is inherited by the curated row - see the module docstring.
#: ``reference_identities`` is the odd one out and is deliberately archived
#: twice: it names the winner's own formula rather than judging it, so
#: :func:`previous_winner` also repeats it at the top level of the snapshot,
#: where a re-promotion of that winner reads it back.
ENGINE_JUDGEMENT_KEYS = (
    "p_correct",
    "calibrated",
    "calibration",
    "corroboration",
    "confidence",
    "n_candidates",
    "is_tie",
    "evidence",
    "reference_identities",
)


def clean(mapping: dict) -> dict:
    """Drop the keys whose value is None, so archived blobs stay readable."""
    return {key: value for key, value in mapping.items() if value is not None}


def engine_verdict(entry: dict) -> tuple[str | None, str | None]:
    """The producing engine's tier and level an archived winner carries.

    Unrecognised values are dropped, as a tier restore drops them: a snapshot
    is client-shaped data once it has been through an export, and a bad value
    must not reach a column the filters read. An entry with neither, an
    engine's own alternative, gives two Nones.

    :param entry: An alternatives entry, as :func:`previous_winner` wrote it.
    :return: ``(engine_tier, engine_level)``.
    """
    tier = normalize_tier(entry.get("engine_tier"))
    level = entry.get("engine_level")
    return (tier if tier in TIERS else None, level if is_stated(level) else None)


def previous_winner(assignment: PeakAssignment) -> dict | None:
    """Snapshot the row's current winner in the shape of an alternative.

    Returned in the ``alternatives`` shape so the displaced winner can be
    pushed straight back into that list and rendered by the inspector with no
    special case - and promoted back later, which is what makes an override
    undoable without a re-run.

    ``ionization_mechanism_id`` rides along even though the engine's own
    alternatives predate it: without the mechanism a re-promotion would restore
    the formula and lose the adduct. ``reference_identities`` rides along at the
    top level for the same reason and against the same failure: it is also
    inside ``engine_judgement``, but only the top level is where the promotion
    path looks - ``curation._validated_candidate`` carries it from there and
    ``curation._manual_provenance`` writes it back onto the row - so buried it alone
    the undo would restore the formula and lose the known compound's name.

    :param assignment: The row about to be overridden.
    :return: The winner as an alternative entry, or None when the row carried
        no assignment (an `unassigned` placeholder has no winner to displace).
    """
    if not assignment.assigned_formula:
        return None
    provenance = assignment.provenance or {}
    return clean(
        {
            "assigned_formula": assignment.assigned_formula,
            "ion_formula": assignment.ion_formula,
            "ionization_mechanism_id": assignment.ionization_mechanism_id,
            "isotope_label": assignment.isotope_label,
            "isotope_formula": assignment.isotope_formula,
            "fit_score": assignment.fit_score,
            "mz_error_ppm": assignment.mz_error_ppm,
            "abundance_error": assignment.abundance_error,
            "plausibility": provenance.get("plausibility"),
            "reference_identities": provenance.get("reference_identities"),
            "target_compound_id": assignment.target_compound_id,
            "target_ion_id": assignment.target_ion_id,
            "role": assignment.role,
            "tier": assignment.tier,
            # The producing engine's own verdict is archived with the winner it
            # judged, for the same reason the nine `engine_judgement` keys are:
            # it describes the formula being displaced, not the one a person is
            # committing. Left on the curated row it would report an engine
            # disagreeing about a formula that engine never saw - and it would
            # do so on exactly the rows someone looked at hardest.
            "engine_tier": assignment.engine_tier,
            # The engine's level is the same kind of verdict and goes with it.
            "engine_level": assignment.engine_level,
            "source": assignment.source,
            # The engine's own reading of this winner, kept with it rather than
            # on the curated row: it describes an arbitration that is no longer
            # the row's, and stating it beside a human's formula would read as
            # a calibrated probability for a candidate nothing calibrated.
            "engine_judgement": clean(
                {key: provenance.get(key) for key in ENGINE_JUDGEMENT_KEYS}
            )
            or None,
        }
    )


def push_alternative(existing: list | None, entry: dict | None) -> list | None:
    """Put a displaced winner at the head of a row's alternatives.

    Bounded by the same ceiling the run config is bounded by: the list sits in
    a JSON column on the highest-volume table, and repeated curation of one row
    would otherwise grow it without limit.
    """
    alternatives = list(existing or [])
    if entry is not None:
        alternatives.insert(0, entry)
    return alternatives[:MAX_ALTERNATIVES_CEILING] or None


def demote(
    child: PeakAssignment,
    user_id: int | None,
    owner_formula: str | None,
    owner_mechanism_id: str | None,
    at: str,
) -> dict:
    """Strip an isotopologue row whose owner is no longer its compound's M0.

    An isotopologue is not an independent finding - it is the same compound seen
    through one heavy atom - so once a person has rejected the M0 it was an
    isotopologue of, there is nothing left for it to claim. It is demoted rather
    than deleted (the ledger holds one row per detected peak, always) and
    rather than left standing (its owner is now another compound, or itself an
    isotopologue, and neither can own it).

    ``source`` stays 'manual': the row's state is a person's doing, and the
    ledger's source filter has to show the whole footprint of an override, not
    only the row that gained a formula. An isotope line a person assigned by
    hand never comes here: it is detached instead (``hand_lines``).

    :param owner_formula: The formula the isotopologue belonged to, and
    :param owner_mechanism_id: the adduct it belonged to under. The two
        together key the archive: the row committed as their M0 again puts it
        back.
    :param at: The instant of the override, shared with the owner's own record
        so a restore can tell an untouched demotion from a later hand edit.
    :return: The archive entry the owner keeps under
        ``provenance.manual.demoted`` - everything needed to put this row back
        as it stood.
    """
    previous = previous_winner(child)
    # Two kinds of state, both needed to restore the row: the typed columns
    # (snapshotted in the alternatives shape `previous_winner` writes, the one
    # shape every archive in this module uses) and the provenance blob, kept
    # verbatim because it holds numbers no column does. They overlap on
    # plausibility and the engine judgement; the blob is the one that goes back
    # on the row.
    entry = clean(
        {
            "peak_assignment_id": child.peak_assignment_id,
            # Named for a reader: within a run the peak id is what identifies a
            # row, and a 32-character key means nothing in an audit view.
            "sample_peak_id": child.sample_peak_id,
            "owner_formula": owner_formula,
            "owner_ionization_mechanism_id": owner_mechanism_id,
            "at": at,
            "previous": previous,
            "provenance": child.provenance,
        }
    )
    child.alternatives = push_alternative(child.alternatives, previous)
    child.provenance = clean(
        {
            "manual": clean(
                {
                    "action": ACTION_DEMOTE_ISOTOPOLOGUE,
                    "reason": "owner_overridden",
                    "user_id": user_id,
                    "at": at,
                    "previous_formula": (previous or {}).get("assigned_formula"),
                    "previous_owner_formula": owner_formula,
                    "previous": previous,
                }
            ),
            # Why the peak has no formula now: a person's edit took its
            # reading away.
            UNEXPLAINED: unexplained.record(CLEARED_BY_HAND),
        }
    )
    child.role = ROLE_UNASSIGNED
    child.tier = TIER_UNASSIGNED
    # Archived with the formula it judged (see `previous_winner`); a verdict
    # about a displaced winner is not a verdict about an unassigned peak.
    child.engine_tier = None
    child.engine_level = None
    # An unassigned peak commits no formula, so it states no level; its old
    # one is in the archived provenance.
    child.level = None
    child.source = SOURCE_MANUAL
    child.assigned_formula = None
    child.ion_formula = None
    child.ionization_mechanism_id = None
    child.isotope_label = None
    child.isotope_formula = None
    child.fit_score = None
    child.mz_error_ppm = None
    child.abundance_error = None
    child.target_compound_id = None
    child.target_ion_id = None
    child.owner_peak_assignment_id = None
    return entry


def _within_depth(manual: dict, depth: int) -> dict:
    """A manual block whose chain of replaced states ends after ``depth``."""
    state = manual.get(REPLACED)
    if not isinstance(state, dict):
        return manual
    if depth <= 0:
        return {key: value for key, value in manual.items() if key != REPLACED}
    provenance = state.get("provenance")
    inner = provenance.get("manual") if isinstance(provenance, dict) else None
    if not isinstance(inner, dict):
        return manual
    provenance = {**provenance, "manual": _within_depth(inner, depth - 1)}
    return {**manual, REPLACED: {**state, "provenance": provenance}}


def row_state(row: PeakAssignment) -> dict:
    """The row as it stands, for an undo to put back.

    Two parts of its provenance stay out, as they belong to the row and not to
    the state, and an undo carries them over (``hand_undo``): the record of
    the edits undone, and the archive of the isotopologues its edits stripped,
    which each edit hands on to the next.

    :param row: The row about to be written.
    :return: Its columns that hold a value, its alternatives and provenance.
    """
    provenance = row.provenance
    if isinstance(provenance, dict):
        provenance = {k: v for k, v in provenance.items() if k != UNDONE}
        manual = provenance.get("manual")
        if isinstance(manual, dict):
            manual = {k: v for k, v in manual.items() if k != "demoted"}
            # This state is one step of the chain itself.
            provenance["manual"] = _within_depth(manual, MAX_UNDO_DEPTH - 1)
    return clean(
        {
            **{column: getattr(row, column) for column in STATE_COLUMNS},
            "alternatives": row.alternatives,
            "provenance": provenance,
        }
    )


def put_back(row: PeakAssignment, state: dict) -> None:
    """Write a state onto its row: every column it names, and null for the rest.
    A level of an older scale than this build's is kept apart
    (``identification_level.keep_older_scale_apart``).

    :param row: The row the state was taken of.
    :param state: A :func:`row_state`, its values checked by the caller.
    """
    for column in (*STATE_COLUMNS, "alternatives", "provenance"):
        setattr(row, column, state.get(column))
    keep_older_scale_apart(row)
