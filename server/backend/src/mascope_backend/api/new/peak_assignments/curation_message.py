"""
The message a hand edit of a ledger row answers with (``curation``).

It says what the edit did beyond the row: the isotopologues it demoted,
restored, left alone or could not reach, the isotope peaks it linked or
detached (``hand_lines``), the peaks a hand M0 claimed and the ones it
left (``hand_claims``), and what asking the row's lines came to. Each of
those is also on the rows themselves; the message is how the person who
clicked learns of it.
"""

from typing import NamedTuple


class EditOutcome(NamedTuple):
    """What one edit did, as the message reports it."""

    assigned: str | None
    previous_formula: str | None
    sample_peak_id: str
    sample_name: str
    #: The m/z of each isotope peak demoted with the M0 the row was and left
    #: unassigned; one the new formula claimed is in ``claim_note`` alone.
    demoted_mzs: tuple[float, ...] = ()
    restored: int = 0
    restore_skipped: int = 0
    restore_failed: int = 0
    #: The absent-line reason, where a line the row predicts is missing.
    line_reason: dict | None = None
    #: Whether the run asks lines and the sample's peaks could not be read.
    lines_unread: bool = False
    #: Whether the row is an isotope whose formula its candidate does not name,
    #: so it stores no ion.
    isotope_unnamed: bool = False
    #: ``hand_lines``' notes: the row's link and the lines it detached.
    link_note: str = ""
    detach_note: str = ""
    #: ``hand_claims``' note: the lines a hand M0 claimed, and those it left.
    claim_note: str = ""


#: How many demoted peaks the message names; an imported run can put any
#: number of them under one M0.
NAMED_PEAKS = 8


def _plural(count: int) -> str:
    return "s" if count != 1 else ""


def _notes(outcome: EditOutcome) -> str:
    """What the edit did beyond the row, one sentence each."""
    o = outcome
    notes = []
    # Said here as well as in the row's reasons: the tier the person sees is
    # not the one the evidence alone gave, and this says why.
    if o.line_reason is not None:
        notes.append(
            f" Its {o.line_reason['line']} isotope is not in the spectrum, which "
            "holds it at candidate at most."
        )
    elif o.lines_unread:
        notes.append(
            " Its isotopes were not checked: the sample's peaks could not be read."
        )
    if o.isotope_unnamed:
        notes.append(
            " The isotope's formula was not recorded, so the peak names no ion."
        )
    notes.append(o.link_note)
    notes.append(o.claim_note)
    if o.demoted_mzs:
        count = len(o.demoted_mzs)
        named = ", ".join(f"{mz:.4f}" for mz in sorted(o.demoted_mzs)[:NAMED_PEAKS])
        more = f" and {count - NAMED_PEAKS} more" if count > NAMED_PEAKS else ""
        notes.append(
            f" {count} isotope peak{_plural(count)} of "
            f"'{o.previous_formula}', at m/z {named}{more}, demoted to unassigned."
        )
    notes.append(o.detach_note)
    if o.restored:
        notes.append(
            f" {o.restored} isotopologue{_plural(o.restored)} of "
            f"'{o.assigned}' restored."
        )
    if o.restore_skipped:
        notes.append(
            f" {o.restore_skipped} demoted isotopologue"
            f"{_plural(o.restore_skipped)} left as "
            f"{'they are' if o.restore_skipped != 1 else 'it is'}, curated by "
            "hand since."
        )
    # Said out loud rather than left to the provenance blob: without it the
    # message would report an undo while an isotopologue stayed demoted, and
    # the person clicking has no other way to learn that.
    if o.restore_failed:
        notes.append(
            f" {o.restore_failed} demoted isotopologue"
            f"{_plural(o.restore_failed)} could not be put back: "
            f"{'their rows are' if o.restore_failed != 1 else 'the row is'} gone "
            "from this run, or the archived state cannot be committed."
        )
    return "".join(notes)


def edit_message(outcome: EditOutcome) -> str:
    """The edit's message.

    :param outcome: What the edit did.
    :return: One paragraph, the row first.
    """
    o = outcome
    was = f" (was {o.previous_formula!r})" if o.previous_formula else ""
    return (
        f"Assigned '{o.assigned}' to peak {o.sample_peak_id} of sample "
        f"'{o.sample_name}' by hand{was}.{_notes(o)}"
    )


def undo_message(outcome: EditOutcome, *, by_hand: bool, released: int) -> str:
    """The message an undo of a hand assignment answers with.

    :param outcome: What the undo did: ``assigned`` is the formula put back,
        ``previous_formula`` the one undone.
    :param by_hand: Whether the row put back was itself assigned by hand.
    :param released: How many peaks the undone edit had claimed are unassigned
        again.
    :return: One paragraph, the row first.
    """
    o = outcome
    back = "as it was assigned by hand" if by_hand else "as the run assigned it"
    freed = (
        f" {released} isotope peak{_plural(released)} it had claimed "
        f"{'are' if released != 1 else 'is'} as the run left "
        f"{'them' if released != 1 else 'it'}."
        if released
        else ""
    )
    return (
        f"Undid '{o.previous_formula}' on peak {o.sample_peak_id} of sample "
        f"'{o.sample_name}': '{o.assigned}' is back, {back}.{freed}{_notes(o)}"
    )
