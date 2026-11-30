"""What a batch member stores of the identification level the batch stated of
its reading, and how that goes off and back with the reading. ``member_levels``
reads it."""

from __future__ import annotations

from typing import Any


#: The member's columns (``BatchPeakOccurrence``).
LEVEL_FIELDS = ("level", "level_by", "level_evidence", "level_lift")


def level_state(member: Any) -> dict:
    """The level a member stores, as an archived state keeps it: the fields
    that are set, so a member with none archives nothing."""
    read = (
        member.get if isinstance(member, dict) else lambda k: getattr(member, k, None)
    )
    return {key: value for key in LEVEL_FIELDS if (value := read(key)) is not None}


def restore_level(member: Any, state: dict) -> None:
    """Put back the level an archived state holds; none where it holds none."""
    for key in LEVEL_FIELDS:
        setattr(member, key, state.get(key))
