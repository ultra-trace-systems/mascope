"""
The isotope peaks a hand M0 claims, and the ones it names and leaves.

A person who assigns a peak as a compound's monoisotopic line (``M0``) is asked
whether the spectrum holds the lines its formula predicts
(``curation._persons_choice``, ``tiering.expected_lines``). That check finds
each line at a peak, and the run's ledger has a row on that peak. Where the
row is **free**, the hand M0 claims it as its own line, written as a run
writes one: an ``iso_child`` owned by the M0, with the line's label, its
isotopologue's formula, the line check's mass and abundance errors, a tier no
higher than the M0's and the M0's level (MAS-1312, option C).

A row is free when nobody has decided it: its role is ``unassigned`` and its
source is not ``manual``. A peak this very edit unassigned is free too: the
old formula's isotope peak, demoted when a person corrects an M0's formula
(``row_archive.demote``, at the edit's own instant), which the new formula's
isotope may sit on (MAS-1366). Any other row is named in the edit's message
and left as it is: another formula's M0 or line, a reagent or artifact row,
and a peak a person, or an earlier override, left unassigned.

A line is claimed only as a run would take it. The line check finds a line
wherever its window holds a peak: the run's match window about the line and
about the line moved by the M0's own mass error, the tallest peak there, at
any height. A run takes the peak nearest the predicted m/z, within the match
window (``line_model.nearest_peaks``), and gives a peak two lines of one ion
want to the more abundant line. It keeps the peak as its ion's line when its
height passes the line model's height test at the run's line-share tolerance
(``engine.line_heights_within``, ``line_model.within_intensity_window``). So a
line is claimed only where the peak the line check read is the one the run's
match takes, and the line check's record names the nearest peak where it is
another one; the claim never moves to that peak. On an
Orbitrap run that test reads a line by its scan presence and holds it to the
fixed window; the claim, which has only the peak list's share, holds every
Orbitrap line to that window, and opens it to the curve's lower end on a TOF
run only. A found line that misses any of these is named, not claimed.

A claimed line is part of the M0's click. When its row stops being that M0
(``hand_lines.stays_m0``), the line is demoted and archived with the rest of its family, unlike an
isotope peak a person assigned on its own peak (``hand_lines``), which is
detached. The two are told apart by the action on the line's manual block:
:data:`ACTION_CLAIM_LINE` here. The undo that commits the compound back
restores the line with ``source: manual`` (:func:`restored_source`). Undoing
the edit that claimed it gives the row back as that edit found it
(``hand_undo.release_line``), from the state its manual block keeps. Kept by a
re-commit of the same M0, or put back by an undo, a claimed line takes
the M0's new tier, fit and evidence (:func:`show_owner`).

A peak the correction took from the old formula keeps its archive entry on
the M0, and the undo that commits the old formula back restores it from there,
as the run's isotope peak it was, through any later edits of that same M0
(:func:`undone_edits`).
"""

import math
from collections.abc import Callable
from typing import NamedTuple

import numpy as np
from sqlalchemy import select

from mascope_backend.api.new.peak_assignments.batch_lines import inherited_reasons
from mascope_backend.api.new.peak_assignments.engine import fit_isotope_formula
from mascope_backend.api.new.peak_assignments.hand_lines import show_owner_level
from mascope_backend.api.new.peak_assignments.row_archive import (
    REPLACED,
    row_state,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    DEMOTE_ACTIONS,
    ENVELOPE_TOLERANCE_KEY,
    ROLE_ARTIFACT,
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_UNASSIGNED,
    SOURCE_DATABASE,
    SOURCE_MANUAL,
    SOURCE_UNTARGETED,
    TIERING_KEY,
)
from mascope_backend.api.new.peak_assignments.tiering import (
    LINE_FOUND,
    PREDICTED_ENVELOPE,
    LineGate,
)
from mascope_backend.db import PeakAssignment, PeakAssignmentRun
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.finder import replace_atom_with_isotope
from mascope_tools.composition.line_model import within_intensity_window


#: The action a claimed line's manual block records: the M0's edit claimed it.
ACTION_CLAIM_LINE = "claim_isotope_peak"

#: The sources a restored isotopologue may claim besides ``manual`` on a line
#: a hand M0 claimed. The archive is JSON an imported run could have written
#: anything into, so anything else comes back sourceless rather than
#: mislabelled.
ENGINE_SOURCES = (SOURCE_DATABASE, SOURCE_UNTARGETED)

#: What a claimed line's provenance copies from its M0's, as a run's line does.
OWNER_KEYS = ("plausibility", "evidence", "score_version")


class LineClaims(NamedTuple):
    """What a hand M0's lines came to.

    ``claimed`` are the rows it took; ``note`` is what the edit's message says
    of them and of the lines it left.
    """

    claimed: tuple[PeakAssignment, ...] = ()
    note: str = ""


def _manual(provenance) -> dict:
    """A row's manual block, or an empty one."""
    manual = provenance.get("manual") if isinstance(provenance, dict) else None
    return manual if isinstance(manual, dict) else {}


def is_claimed_line(provenance) -> bool:
    """Whether a row's provenance records a line a hand M0 claimed."""
    return _manual(provenance).get("action") == ACTION_CLAIM_LINE


def _demoted_at(manual: dict, at) -> bool:
    """Whether a manual block records a demotion at the instant ``at``."""
    return manual.get("action") in DEMOTE_ACTIONS and manual.get("at") == at


def _is_free(row: PeakAssignment, at: str) -> bool:
    """Whether a hand M0's edit, at the instant ``at``, may claim a row: one
    nobody decided, or one this edit demoted from the formula it replaced."""
    if row.role != ROLE_UNASSIGNED:
        return False
    return row.source != SOURCE_MANUAL or _demoted_at(_manual(row.provenance), at)


def undone_edits(
    row: PeakAssignment, entry: dict, owner_id: str, archive: list
) -> frozenset:
    """The instants of this M0's edits an undo to an archive entry takes back
    on its isotope peak; empty where the peak no longer stands as this M0's
    edits left it, so the undo may not put it back.

    The edit demoted the row at the entry's instant, and the new formula it
    committed may have claimed it back at that same instant. A later edit of
    this same M0 may then have demoted the row as that formula's, or demoted
    it and claimed it for the next one. Each such edit left its own entry for
    the row in this M0's archive, holding the row as it stood before, so the
    walk steps back through them to the entry's instant. A row a person or
    another M0 has set since, or one this M0 claimed at an instant its archive
    holds no entry of, has been decided since, and is not restored over.

    :param row: The archived row as it stands.
    :param entry: Its archive entry, whose ``at`` is the demoting edit's.
    :param owner_id: The M0 that holds the archive.
    :param archive: That M0's archive, every entry of it.
    :return: The instants walked, the entry's own included.
    """
    steps = {
        step.get("at"): step
        for step in archive
        if isinstance(step, dict)
        and step.get("peak_assignment_id") == entry.get("peak_assignment_id")
    }
    manual = _manual(row.provenance)
    walked: set = set()
    while manual.get("at") not in walked and (
        manual.get("action") in DEMOTE_ACTIONS
        or (
            manual.get("action") == ACTION_CLAIM_LINE
            and manual.get("claimed_by") == owner_id
        )
    ):
        walked.add(manual.get("at"))
        if manual.get("at") == entry.get("at"):
            return frozenset(walked)
        earlier = steps.get(manual.get("at"))
        if earlier is None:
            break
        manual = _manual(earlier.get("provenance"))
    return frozenset()


def still_archived(archive: list, undone: set) -> list:
    """An archive less the entries an undo took back: each ``(row id, at)`` in
    ``undone`` is a state of a row the undo has put behind it."""
    return [
        entry
        for entry in archive
        if (entry.get("peak_assignment_id"), entry.get("at")) not in undone
    ]


def rows_answered(
    demoted: list[PeakAssignment],
    claimed: tuple[PeakAssignment, ...],
    others: list[PeakAssignment],
) -> tuple[list[PeakAssignment], tuple[float, ...]]:
    """The rows an edit answers with beside its own, each once, and the m/z
    of each isotope peak it demoted and left unassigned.

    A peak the edit demoted and then wrote otherwise, restored by the undo or
    claimed by the new formula, is listed and counted as that, not as demoted.

    :param demoted: The old formula's isotope peaks, as the edit took them.
    :param claimed: The rows the new formula claimed, listed last.
    :param others: The other rows the edit wrote, listed between the two.
    """
    left = [row for row in demoted if row not in claimed and row not in others]
    mzs = tuple(row.sample_peak_mz for row in left)
    return [*left, *others, *claimed], mzs


def restored_source(source, provenance) -> str | None:
    """The source an isotopologue put back from its owner's archive takes.

    An engine's source, as it was; ``manual`` only on a line a hand M0
    claimed, which was a person's click and stays one; else none. A hand line
    linked under an M0 is detached rather than demoted (``hand_lines``), so it
    never reaches the archive.

    :param source: The source the archive recorded.
    :param provenance: The provenance the archive puts back on the row.
    """
    if source in ENGINE_SOURCES:
        return source
    if source == SOURCE_MANUAL and is_claimed_line(provenance):
        return SOURCE_MANUAL
    return None


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _run_would_take(line: dict, gate: LineGate, tolerance: EnvelopeTolerance) -> str:
    """Why a run's own match would not take a found line; empty where it would.

    :param line: The line check's entry for the line.
    :param gate: The run's line gate, whose match window the line is held to.
    :param tolerance: The run's line-share tolerance.
    """
    error = _number(line.get("mz_error_ppm"))
    if error is None or abs(error) > gate.mz_tolerance_ppm:
        shown = "unknown" if error is None else f"{error:+.1f} ppm"
        return (
            f"its peak is {shown} off the isotope's m/z, outside the run's "
            f"{gate.mz_tolerance_ppm:g} ppm window"
        )
    height = _number(line.get("abundance_error"))
    expected = _number(line.get("expected_snr"))
    if height is None or not bool(
        within_intensity_window(
            np.array([height]),
            np.array([np.nan if expected is None else expected]),
            tolerance,
            # An Orbitrap run reads a line's share by its scan presence, the
            # dilution the curve allows for taken out, and holds it to the
            # fixed window. A peak list's share cannot be read so, so the claim
            # holds it to the fixed window too: no lower than the run would.
            None if gate.tof else np.array([True]),
        )[0]
    ):
        observed = _number(line.get("observed_share"))
        shown = "unknown" if observed is None else f"{observed:.1%}"
        return (
            f"its peak is {shown} of the M0's, against a predicted "
            f"{float(line.get('predicted_share') or 0.0):.1%}, which the run's "
            "match would not take"
        )
    return ""


def _reads(row: PeakAssignment | None) -> str:
    """What a row the claim leaves reads now, for the message."""
    if row is None:
        return "this run has no row on its peak"
    if row.role == ROLE_UNASSIGNED:
        by_hand = ", left so by hand or by an override"
        return f"unassigned{by_hand if row.source == SOURCE_MANUAL else ''}"
    if row.role == ROLE_M0:
        return f"it reads {row.assigned_formula}"
    if row.role == ROLE_ISO_CHILD:
        label = (
            f"the {row.isotope_label} isotope" if row.isotope_label else "an isotope"
        )
        return f"it reads {label} peak of {row.assigned_formula}"
    article = "an" if row.role == ROLE_ARTIFACT else "a"
    return f"it reads {article} {row.role} row"


def _match_of(line: dict, gate: LineGate) -> str | None:
    """The peak a run's match takes for a found line: the nearest one in its
    window, or None where the window holds none. The check reads a line
    through the M0's own mass error too, so its peak can be outside."""
    if line.get("nearest_peak_id"):
        return str(line["nearest_peak_id"])
    error = _number(line.get("mz_error_ppm"))
    if error is None or abs(error) > gate.mz_tolerance_ppm:
        return None
    return str(line["peak_id"])


def _takes(found: list[dict], gate: LineGate) -> dict[str, dict]:
    """The line the run's match gives each peak to: the ion's most abundant of
    those that match it."""
    takes: dict[str, dict] = {}
    for line in sorted(
        found, key=lambda entry: -(_number(entry.get("predicted_share")) or 0.0)
    ):
        match = _match_of(line, gate)
        if match is not None:
            takes.setdefault(match, line)
    return takes


class _Judged(NamedTuple):
    """What a hand M0's found lines are judged by, as its edit found the run.

    ``rows`` are the run's rows by peak, ``free`` the peaks of the free ones,
    ``takes`` the line a run's match gives each peak to, and ``gate`` and
    ``tolerance`` what it holds the line to. ``free`` is read once, before the
    edit claims any row, so no line's answer depends on the record's order.
    """

    rows: dict[str, PeakAssignment]
    free: frozenset[str]
    takes: dict[str, dict]
    gate: LineGate
    tolerance: EnvelopeTolerance


def _why_left(line: dict, judged: _Judged) -> str:
    """Why a found line is not claimed; empty where it is.

    Its answer is settled before any row is claimed, and its words, which say
    what a peak reads, are for after.

    :param line: The line check's entry for the line.
    :param judged: What the lines are judged by.
    """
    peak = str(line["peak_id"])
    match = _match_of(line, judged.gate)
    nearer = ""
    if match is not None and match != peak:
        row = judged.rows.get(match)
        at = "" if row is None else f" at m/z {row.sample_peak_mz:.4f}"
        nearer = f"a run matches the isotope to the nearer peak{at}: {_reads(row)}"
    if peak not in judged.free:
        held = _reads(judged.rows.get(peak))
        return f"{held}, and {nearer}" if nearer else held
    if nearer:
        return nearer
    if match is not None and judged.takes[match] is not line:
        return f"a run matches its peak to the {judged.takes[match]['line']} isotope"
    return _run_would_take(line, judged.gate, judged.tolerance)


def _isotopologue(ion: str | None, label: str) -> str | None:
    """The line's own formula, or None where the label names none."""
    try:
        return (
            fit_isotope_formula(replace_atom_with_isotope(ion, label)) if ion else None
        )
    except ValueError:
        return None


def show_owner(line_row: PeakAssignment, m0: PeakAssignment) -> None:
    """Give an owned line what it shows of its M0.

    Every line takes the M0's level. A line a hand M0 claimed is measured by
    that M0's fit, so it takes the fit, the tier and the evidence too, with
    the reason a run gives an owned line: it follows its M0, and whether a
    rule holds that one down. A run's own line keeps what its run gave it.

    :param line_row: A line the M0 owns.
    :param m0: The M0, with its formula, tier, level and reasons.
    """
    if is_claimed_line(line_row.provenance):
        owner = m0.provenance or {}
        line_row.provenance = {
            **{k: v for k, v in line_row.provenance.items() if k not in OWNER_KEYS},
            **{key: owner[key] for key in OWNER_KEYS if key in owner},
            "tier_reasons": inherited_reasons({"provenance": owner}),
        }
        line_row.fit_score = m0.fit_score
        line_row.tier = m0.tier
    show_owner_level(line_row, m0)


def _claim(
    line_row: PeakAssignment,
    m0: PeakAssignment,
    line: dict,
    *,
    user_id: int | None,
    at: str,
    push_previous: Callable[[PeakAssignment], list | None],
) -> None:
    """Write a free row as the M0's line, as a run writes one."""
    label = str(line["line"])
    isotopologue = _isotopologue(m0.ion_formula, label)
    # Read first: undoing the M0's edit gives the row back as the run left it.
    replaced = row_state(line_row)
    line_row.alternatives = push_previous(line_row)
    line_row.provenance = {
        "manual": {
            "action": ACTION_CLAIM_LINE,
            "claimed_by": m0.peak_assignment_id,
            "user_id": user_id,
            "at": at,
            REPLACED: replaced,
        },
    }
    line_row.role = ROLE_ISO_CHILD
    line_row.owner_peak_assignment_id = m0.peak_assignment_id
    line_row.source = SOURCE_MANUAL
    line_row.assigned_formula = m0.assigned_formula
    # A hand line's shape (MAS-1316): the line's own formula is its ion.
    line_row.ion_formula = isotopologue
    line_row.isotope_formula = isotopologue
    line_row.isotope_label = label
    line_row.ionization_mechanism_id = m0.ionization_mechanism_id
    line_row.target_compound_id = m0.target_compound_id
    line_row.target_ion_id = m0.target_ion_id
    line_row.mz_error_ppm = _number(line.get("mz_error_ppm"))
    line_row.abundance_error = _number(line.get("abundance_error"))
    line_row.engine_tier = None
    line_row.engine_level = None
    show_owner(line_row, m0)


def _note(claimed: list[PeakAssignment], left: list[str]) -> str:
    """What the edit's message says of the lines it claimed and left."""
    notes = []
    if claimed:
        lines = ", ".join(
            f"{row.isotope_label} at m/z {row.sample_peak_mz:.4f}" for row in claimed
        )
        plural = "s" if len(claimed) != 1 else ""
        notes.append(f" Claimed {len(claimed)} isotope peak{plural} of it: {lines}.")
    notes.extend(f" {entry}." for entry in left)
    return "".join(notes)


async def claim_found_lines(
    session,
    m0: PeakAssignment,
    run: PeakAssignmentRun,
    *,
    user_id: int | None,
    at: str,
    push_previous: Callable[[PeakAssignment], list | None],
) -> LineClaims:
    """Claim the free rows a hand M0's found lines sit on, and name the rest.

    Called once the M0 holds its formula, tier and level, and its line check's
    record (:data:`tiering.PREDICTED_ENVELOPE`). A row the M0 already owns is
    its line already, and is passed over. The rows are read by run and peak,
    which no edit changes, so the edit's pending changes need no flush.

    :param session: The edit's session; the rows read are locked.
    :param m0: The row being curated.
    :param run: Its run, whose line gate and line-share tolerance a line is
        held to.
    :param user_id: The curating user.
    :param at: The edit's instant, which the M0's own record carries, and
        the rows this edit demoted.
    :param push_previous: How a row's earlier state goes onto its
        alternatives, as an override archives a displaced winner.
    :return: The rows claimed, and the message's note on the lines.
    """
    record = (m0.provenance or {}).get(PREDICTED_ENVELOPE)
    config = run.config if isinstance(run.config, dict) else {}
    gate = LineGate.from_record(config.get(TIERING_KEY))
    # Only a monoisotopic row is asked its lines, so only an M0 has a record.
    if not isinstance(record, dict) or gate is None:
        return LineClaims()
    found = [
        line
        for line in record.get("lines") or []
        if isinstance(line, dict)
        and line.get("state") == LINE_FOUND
        and line.get("peak_id")
        and line.get("line")
    ]
    if not found:
        return LineClaims()
    tolerance = EnvelopeTolerance.from_record(config.get(ENVELOPE_TOLERANCE_KEY))
    takes = _takes(found, gate)
    rows = {
        row.sample_peak_id: row
        for row in (
            await session.execute(
                select(PeakAssignment)
                .where(
                    PeakAssignment.peak_assignment_run_id == m0.peak_assignment_run_id,
                    PeakAssignment.sample_peak_id.in_(
                        {str(line["peak_id"]) for line in found} | takes.keys()
                    ),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    }
    # The peaks the M0 owned before this edit: its own lines already, at the
    # peak the check read or at the one the run took.
    owned = {
        peak
        for peak, row in rows.items()
        if row.owner_peak_assignment_id == m0.peak_assignment_id
    }
    asked = [
        line
        for line in found
        if not owned & {str(line["peak_id"]), _match_of(line, gate)}
    ]
    free = frozenset(peak for peak, row in rows.items() if _is_free(row, at))
    judged = _Judged(rows, free, takes, gate, tolerance)
    taken = [line for line in asked if not _why_left(line, judged)]
    claimed = [rows[str(line["peak_id"])] for line in taken]
    for row, line in zip(claimed, taken, strict=True):
        _claim(row, m0, line, user_id=user_id, at=at, push_previous=push_previous)
    # Said once every claim is made, so it reads what each peak holds now.
    left = []
    for line in asked:
        why = _why_left(line, judged)
        if why:
            row = rows.get(str(line["peak_id"]))
            mz = line["predicted_mz"] if row is None else row.sample_peak_mz
            left.append(
                f"{line['line']} isotope found at m/z {mz:.4f}, not claimed: {why}"
            )
    return LineClaims(claimed=tuple(claimed), note=_note(claimed, left))
