"""
An isotope peak assigned by hand, and the run's M0 it folds under.

A person who assigns a peak as one of a compound's isotope lines (``M+1``,
``M+4``) names a formula and an adduct, and the run may already hold that
compound's monoisotopic row. When it holds exactly one, the line is linked to
it: it gets that row as its owner, folds under it like a run's own line, and
shows its level (``identification_level.inherited_level``). Its tier stays
the one the hand path gave it. When the run holds none, or more than one, the
line names no owner and stands as a row of its own (MAS-1316), and the edit's
message says which case it was.

The link runs both ways. An edit that commits an M0 (a hand M0, or the undo
that promotes a winner back) takes the run's ownerless hand lines of its
compound, by the same one-M0 rule. And an edit after which the row is no longer
that M0 **detaches** a hand line rather than demoting it: the line keeps the
formula the person gave it and loses its owner. A person's choice is never
undone as a side effect, the rule the undo already follows for a row curated
by hand after a demotion (``curation._restore_demoted``).

A row keeps its family, and gets an archived one back, only where it is
committed as the M0 of the family's compound (:func:`stays_m0`,
:func:`is_m0_of`). An M0's peak assigned as one of its own isotope peaks is
an M0 no more, so it releases its family as a replaced compound does.

A hand line is told by the action on its own row's manual block
(:data:`HAND_ACTIONS`), not by its ``source``: the lines a hand M0 claims
(``hand_claims``) are ``manual`` too, and they belong to the M0's click, so
they are demoted with it.

For the batch passes, the same action tells a person's decision on a peak
(:func:`decides_own_peak`): a peak a person set, or one a person's edit
demoted, holds its batch peak, and an isotope peak a hand M0 claimed does not,
since nobody chose a formula on that peak (MAS-1390). It still moves only with
its M0: no pass rewrites it apart from the M0 that claimed it.

A batch claim on the M0's peak (a library ion, a water-ladder rung) is such
an override too: it rewrites the M0 and its run's lines as the source ion's,
and detaches a hand line rather than rewriting it (MAS-1335,
``batch_known_species.claim_lines``). A withdrawal of the claim puts the M0
back, and the hand line is linked under it again (:func:`link_put_back`).
"""

from typing import NamedTuple

from sqlalchemy import and_, select

from mascope_backend.api.new.peak_assignments.identification_level import (
    IDENTIFICATION_LEVEL,
    hand_level,
    inherited_level,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    SOURCE_MANUAL,
)
from mascope_backend.db import BatchPeak, BatchPeakOccurrence, PeakAssignment


#: The actions a person takes on a row itself. A line whose own manual block
#: records one of them is that person's choice.
HAND_ACTIONS = frozenset({"set_assignment", "promote_alternative"})

#: The action a claimed line's manual block records: the M0's edit claimed it.
ACTION_CLAIM_LINE = "claim_isotope_peak"


class HandLink(NamedTuple):
    """What linking an edited row came to.

    ``owner`` is the M0 an isotope line was linked under; ``found`` how many
    M0 rows of its compound the run holds (None for a row that is not a
    line); ``linked`` the hand lines an M0 took; ``unnamed`` whether the row is
    a line that stores no ion; ``note`` what the edit's message says of it.
    """

    owner: PeakAssignment | None = None
    found: int | None = None
    linked: tuple[PeakAssignment, ...] = ()
    unnamed: bool = False
    note: str = ""


def is_hand_line(row: PeakAssignment) -> bool:
    """Whether a row is an isotope line a person assigned by hand."""
    manual = (row.provenance or {}).get("manual")
    return (
        row.role == ROLE_ISO_CHILD
        and isinstance(manual, dict)
        and manual.get("action") in HAND_ACTIONS
    )


def is_claimed_line(provenance) -> bool:
    """Whether a row's provenance records a line a hand M0 claimed."""
    manual = provenance.get("manual") if isinstance(provenance, dict) else None
    return isinstance(manual, dict) and manual.get("action") == ACTION_CLAIM_LINE


def decides_own_peak(source, provenance) -> bool:
    """Whether a row is a person's decision on its own peak, as the batch
    passes read one: a ``manual`` row but for an isotope peak a hand M0
    claimed. A peak a person set and one a person's edit demoted are
    decisions; so is a ``manual`` row with no manual block, which an import
    may have written.

    :param source: The row's ``source``.
    :param provenance: Its provenance.
    """
    return source == SOURCE_MANUAL and not is_claimed_line(provenance)


def decides_own_peak_clause():
    """:func:`decides_own_peak` as a condition on ``peak_assignment``."""
    action = PeakAssignment.provenance[("manual", "action")].as_string()
    return and_(
        PeakAssignment.source == SOURCE_MANUAL,
        action.is_distinct_from(ACTION_CLAIM_LINE),
    )


def archived_under(entry: dict) -> tuple[str | None, str | None]:
    """The compound an archived isotope peak was demoted under."""
    return entry.get("owner_formula"), entry.get("owner_ionization_mechanism_id")


def is_m0_of(
    compound: tuple[str | None, str | None],
    formula: str | None,
    mechanism_id: str | None,
    role: str,
) -> bool:
    """Whether an edit commits its row as a compound's M0.

    :param compound: The compound: a formula and the mechanism it is under,
        since a formula's isotope peaks under another adduct are other peaks.
    :param formula: The formula being committed,
    :param mechanism_id: the mechanism and
    :param role: the role it is committed in.
    """
    return role == ROLE_M0 and compound == (formula, mechanism_id)


def stays_m0(
    row: PeakAssignment,
    family: list[PeakAssignment],
    formula: str | None,
    mechanism_id: str | None,
    role: str,
) -> bool:
    """Whether an edit leaves its row the M0 it was, so that its family and
    the engine's verdict on it stand.

    A row that owns a family was its M0 whatever its role says: before
    MAS-1393 an M0 assigned as its own isotope peak kept its family and the
    verdict, and assigning it as the M0 again must not strip them.

    :param row: The row as it stands before the edit.
    :param family: The rows it owns.
    :param formula: The formula being committed,
    :param mechanism_id: the mechanism and
    :param role: the role it is committed in.
    """
    was_m0 = row.role != ROLE_ISO_CHILD or bool(family)
    compound = (row.assigned_formula, row.ionization_mechanism_id)
    return was_m0 and is_m0_of(compound, formula, mechanism_id, role)


async def _run_m0_rows(session, row: PeakAssignment) -> list[PeakAssignment]:
    """The run's M0 rows of a row's formula and adduct, the row itself
    included when it is one."""
    return list(
        (
            await session.execute(
                select(PeakAssignment).where(
                    PeakAssignment.peak_assignment_run_id == row.peak_assignment_run_id,
                    PeakAssignment.role == ROLE_M0,
                    PeakAssignment.assigned_formula == row.assigned_formula,
                    PeakAssignment.ionization_mechanism_id.is_not_distinct_from(
                        row.ionization_mechanism_id
                    ),
                )
            )
        )
        .scalars()
        .all()
    )


def show_owner_level(line: PeakAssignment, owner: PeakAssignment) -> None:
    """Give a linked line its owner's level, as a run's line shows it."""
    record = inherited_level(
        (owner.provenance or {}).get(IDENTIFICATION_LEVEL), owner.peak_assignment_id
    )
    line.provenance = {**(line.provenance or {}), IDENTIFICATION_LEVEL: record}
    line.level = record["level"]


async def link_hand_lines(
    session, row: PeakAssignment, archived_ion: str | None = None
) -> HandLink:
    """Set an edited row's owner, and an edited M0's hand lines.

    Called once the row holds its new formula, role and level. A line takes
    the run's one M0 of its compound as owner; an M0 that is its compound's
    only one takes the run's ownerless hand lines of it. Any other row stands
    for its formula on its own: the run arbitrated a family for the
    composition it replaced, not for this one.

    :param session: The edit's session; the rows read are locked.
    :param row: The row being curated.
    :param archived_ion: The ion the row had as the winner this edit puts back,
        None for any other candidate. A line linked again keeps it: the fold
        reads it through its owner, and the batch's other samples store the
        same ion. One left on its own is read by its ion, so it does not.
    :return: The link, and the message's note on it.
    """
    row.owner_peak_assignment_id = None
    formula = row.assigned_formula
    if not formula or row.role not in (ROLE_M0, ROLE_ISO_CHILD):
        return HandLink()
    # The row's new formula and role, and the family this edit moved, are
    # still pending on the session; read without a flush, a session that does
    # not autoflush would answer with the ledger as it stood before the edit.
    await session.flush()
    m0_rows = [
        m0
        for m0 in await _run_m0_rows(session, row)
        if m0.peak_assignment_id != row.peak_assignment_id
    ]
    if row.role == ROLE_ISO_CHILD:
        if len(m0_rows) != 1:
            note = (
                f" No M0 of {formula} in this run, so the peak stands on its own."
                if not m0_rows
                else f" {len(m0_rows)} M0 rows of {formula}, left on its own."
            )
            return HandLink(found=len(m0_rows), unnamed=not row.ion_formula, note=note)
        (owner,) = m0_rows
        row.owner_peak_assignment_id = owner.peak_assignment_id
        row.ion_formula = archived_ion or row.ion_formula
        show_owner_level(row, owner)
        return HandLink(
            owner=owner,
            found=1,
            unnamed=not row.ion_formula,
            note=f" Linked under {formula}'s M0 at m/z {owner.sample_peak_mz:.4f}.",
        )
    if m0_rows:
        # Another M0 of the compound: which of them a line is of, the run
        # cannot say, so neither takes it.
        return HandLink()
    candidates = (
        (
            await session.execute(
                select(PeakAssignment)
                .where(
                    PeakAssignment.peak_assignment_run_id == row.peak_assignment_run_id,
                    PeakAssignment.role == ROLE_ISO_CHILD,
                    PeakAssignment.owner_peak_assignment_id.is_(None),
                    PeakAssignment.source == SOURCE_MANUAL,
                    PeakAssignment.assigned_formula == formula,
                    PeakAssignment.ionization_mechanism_id.is_not_distinct_from(
                        row.ionization_mechanism_id
                    ),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    linked = [line for line in candidates if is_hand_line(line)]
    for line in linked:
        line.owner_peak_assignment_id = row.peak_assignment_id
        show_owner_level(line, row)
    note = (
        f" {len(linked)} isotope peak{'s' if len(linked) != 1 else ''} assigned "
        f"by hand linked under it, at m/z "
        f"{', '.join(f'{line.sample_peak_mz:.4f}' for line in linked)}."
        if linked
        else ""
    )
    return HandLink(linked=tuple(linked), note=note)


def detach_hand_lines(
    family: list[PeakAssignment], formula: str | None, at: str
) -> tuple[list[PeakAssignment], list[PeakAssignment], str]:
    """Detach the hand lines from a family whose owner stops being its M0.

    A hand line keeps everything the person gave it and loses its owner, so
    it stands as a row of its own and shows the level a hand line with no M0
    shows (``identification_level.hand_level``). Its manual block records
    which M0 it left and when. The rest of the family is the caller's to
    demote.

    :param family: The rows the edited row owned as that M0.
    :param formula: The formula it was the M0 of, for the message.
    :param at: The edit's instant.
    :return: ``(the rows to demote, the lines detached, the message's note)``.
    """
    demote = [row for row in family if not is_hand_line(row)]
    detached = [row for row in family if is_hand_line(row)]
    for line in detached:
        manual = dict(line.provenance["manual"])
        manual["detached_from"] = line.owner_peak_assignment_id
        manual["detached_at"] = at
        line.owner_peak_assignment_id = None
        record = hand_level({"role": line.role})
        line.provenance = {
            **line.provenance,
            "manual": manual,
            IDENTIFICATION_LEVEL: record,
        }
        line.level = record["level"]
    note = (
        f" {len(detached)} isotope peak{'s' if len(detached) != 1 else ''} of "
        f"{formula} assigned by hand, at m/z "
        f"{', '.join(f'{line.sample_peak_mz:.4f}' for line in detached)}, "
        f"detached: {'they keep' if len(detached) != 1 else 'it keeps'} "
        "the formula given by hand and "
        f"{'stand' if len(detached) != 1 else 'stands'} on "
        f"{'their' if len(detached) != 1 else 'its'} own."
        if detached
        else ""
    )
    return demote, detached, note


async def link_put_back(
    session, sample_batch_id: str, put_back: list[tuple[str, PeakAssignment]]
) -> list[BatchPeakOccurrence]:
    """Link a withdrawn batch claim's hand lines under the M0 rows it put back.

    Each row put back as an M0 takes the run's ownerless hand lines of its
    compound, as an edit that commits an M0 does (:func:`link_hand_lines`),
    and each line's member in the batch names the M0's batch peak as its
    owner again, as a fold of the linked row writes it.

    :param session: The withdrawal's session, under the batch's fold lock.
    :param sample_batch_id: The batch.
    :param put_back: (the batch peak of the row's member, the row) for each
        row the withdrawal put back.
    :return: The line members linked again, whose batch peaks' consensus
        the caller recomputes.
    """
    owner_of: dict[str, str] = {}
    for batch_peak_id, row in put_back:
        if row.role == ROLE_M0:
            for line in (await link_hand_lines(session, row)).linked:
                owner_of[line.peak_assignment_id] = batch_peak_id
    if not owner_of:
        return []
    members = (
        (
            await session.execute(
                select(BatchPeakOccurrence)
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(
                    BatchPeak.sample_batch_id == sample_batch_id,
                    BatchPeakOccurrence.peak_assignment_id.in_(sorted(owner_of)),
                )
            )
        )
        .scalars()
        .all()
    )
    for member in members:
        member.owner_batch_peak_id = owner_of[member.peak_assignment_id]
    return list(members)
