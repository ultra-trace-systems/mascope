"""The second channels a row does not count, as its own record names them.

``shared_lines`` decides them once the readings have settled and writes them
on the row. Every reader of the row's second channels asks the row
(:func:`uncounted_ids`): the cross-channel pass, the second-channel cap and
the tiering pass's separated partners. Below all of them, so each reads one
decision and none is handed it.
"""

from __future__ import annotations

from collections.abc import Iterable


#: The provenance block of a row with partners it does not count, one entry
#: per partner: the partner's channel (``via``), row and m/z, the other
#: neutral whose isotope lines both peaks are (``owner``), and the line each
#: peak is, with the owner's row that predicts it (``line``,
#: ``partner_line``); and ``claimed`` where the run has since read the
#: partner's peak as that line. Absent on a row that counts every partner.
UNCOUNTED_PARTNERS = "uncounted_partners"

#: The reason of a row a channel stopped counting for. It caps nothing: what
#: the row lacks without the channel is for the other rules to say.
REASON_SHARED_LINES = "shared_isotope_lines"


def _entries(row: dict) -> list[dict]:
    """A row's :data:`UNCOUNTED_PARTNERS` entries."""
    found = (row.get("provenance") or {}).get(UNCOUNTED_PARTNERS)
    return found if isinstance(found, list) else []


def uncounted_ids(row: dict) -> frozenset[str]:
    """The ids of the partner rows this row does not count."""
    return frozenset(entry["partner_peak_assignment_id"] for entry in _entries(row))


def counts_a_partner(row: dict, partners: Iterable[tuple[str, str]]) -> bool:
    """Whether any of a neutral's partners, each its mechanism id and its row
    id, is a second channel of this row: through another channel than the
    row's, and one the row counts."""
    own, left_out = str(row.get("ionization_mechanism_id")), uncounted_ids(row)
    return any(
        channel != own and row_id not in left_out for channel, row_id in partners
    )


def _stopped(row: dict) -> list[dict]:
    """The entries of the channels that no longer count for the row: one of
    its neutral on another peak through the channel keeps it counting."""
    cross_channel = (row.get("provenance") or {}).get("cross_channel") or {}
    counted = cross_channel.get("channels") or ()
    return [entry for entry in _entries(row) if entry["via"] not in counted]


def no_second_channel(row: dict) -> str:
    """How a reason says that no second channel supports a row: on a row one
    stopped counting for, not that none committed its neutral."""
    if _stopped(row):
        return "no second channel of this run that counts committed the same neutral"
    return "no second channel of this run committed the same neutral"


def shared_lines_reason(row: dict) -> dict | None:
    """Why a channel that commits the row's neutral does not support it.

    The sentence opens on the other neutral, which the card shows beside the
    reason's name.

    :param row: A committed monoisotopic row, its channels recorded.
    :return: The reason, or None where every channel counts.
    """
    stopped = _stopped(row)
    if not stopped:
        return None
    formula = row.get("assigned_formula")
    lines = "; ".join(
        f"{entry['owner']}'s {entry['line']['label']} line is found and kept on this "
        f"peak, and its {entry['partner_line']['label']} line on the peak at m/z "
        f"{entry['partner_mz']:.4f}"
        + (
            f", which the run now reads as that line, not as {formula} through "
            if entry.get("claimed")
            else " read through "
        )
        + entry["via"]
        for entry in stopped
    )
    channels = sorted({entry["via"] for entry in stopped})
    one = len(channels) == 1
    return {
        "rule": REASON_SHARED_LINES,
        "detail": f"{lines}. Two neutrals of one mass overlap in every channel, so "
        f"{', '.join(channels)} {'does' if one else 'do'} not count as "
        f"{'a second channel' if one else 'second channels'} of "
        f"{formula}",
        "caps": False,
    }
