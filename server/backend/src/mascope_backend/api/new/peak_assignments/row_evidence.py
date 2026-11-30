"""What a committed row's own records say about it, read in one place.

A row's ``provenance`` block and the second observations the passes before the
tiering rules recorded in it: the channels that committed its neutral, and the
batch series that anchors it. The tiering pass asks these of every row.
Below it, so a reader that needs the same answer imports no rule of it.
"""

from __future__ import annotations

from mascope_backend.api.new.peak_assignments.cross_channel import (
    CHANNELS_FOR_CORROBORATION,
)


#: The provenance block a row carries where its batch's series detection
#: vouches for its formula (``batch_series.series_record``): the unit, the
#: anchor it was stepped from and that anchor's formula, and ``has_anchor``.
#: Written by the run before the tiering pass reads it (``batch_lines.stamp_series``).
SERIES = "series"


def provenance_of(row: dict) -> dict:
    """A row's provenance block, put on the row where it has none."""
    provenance = row.get("provenance")
    if not isinstance(provenance, dict):
        provenance = {}
        row["provenance"] = provenance
    return provenance


def corroborating_channels(row: dict) -> int:
    """How many of the run's channels committed this row's neutral.

    Read off what the cross-channel pass recorded rather than recomputed, so
    the two cannot disagree about the same ledger. An isotopologue row carries an
    inherited block with no channels of its own and answers 0; it is judged
    through its owner instead.

    :param row: A committed assignment.
    :return: The channel count, or 0 when the pass recorded none.
    """
    channels = (provenance_of(row).get("cross_channel") or {}).get("channels")
    return len(channels) if isinstance(channels, list) else 0


def is_corroborated(row: dict) -> bool:
    """Whether anything outside this reading saw the same neutral."""
    return corroborating_channels(row) >= CHANNELS_FOR_CORROBORATION


def series_anchor(row: dict) -> dict | None:
    """The batch series that anchors this row's formula, or None.

    :param row: A committed assignment.
    :return: The row's :data:`SERIES` block where it says ``has_anchor``.
    """
    block = provenance_of(row).get(SERIES)
    if isinstance(block, dict) and block.get("has_anchor"):
        return block
    return None
