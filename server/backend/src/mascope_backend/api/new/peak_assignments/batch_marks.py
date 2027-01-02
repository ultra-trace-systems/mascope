"""The batch's marks: what a batch stage leaves on a member it rewrites.

A mark keeps what the member read before (:func:`member_state`), so a
withdrawn decision can put it back (:func:`restore_marked`). A member that
held nothing before gets the short mark, which leaves that state out.

Split from ``batch_peaks``, which re-exports every public name here, so
``from ...batch_peaks import mark_member`` keeps working. Of its five modules
this one imports only ``batch_peak_terms``, ``config``, ``level_codes`` and
``tiers``.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Optional

from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    DEFAULT_DRIFT_MARGIN_PPM,
    ROLE_UNASSIGNED,
    _member,
    role_code,
    tier_code,
)
from mascope_backend.api.new.peak_assignments.config import IN_APP_ENGINE
from mascope_backend.api.new.peak_assignments.level_codes import (
    level_state,
    restore_level,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_UNASSIGNED


def resolution_from_tol_ppm(
    tol_ppm: Optional[float], drift_margin_ppm: float = DEFAULT_DRIFT_MARGIN_PPM
) -> Optional[float]:
    """The resolving power an anchor's frozen tolerance was minted at, or None
    where it was minted without one: :func:`resolution_adaptive_tol_ppm`
    inverted, half the FWHM being the tolerance less the drift margin."""
    if tol_ppm is None or not tol_ppm > drift_margin_ppm + 1e-9:
        return None
    return 0.5e6 / (tol_ppm - drift_margin_ppm)


def member_state(member: Any) -> dict:
    """What a member reads - the fields a curation may overwrite and a release
    puts back. ``tier`` and ``role`` stay as the codes the row stores; the
    member's own target compound goes with its ``candidate``, and with it
    whether the fold read it (``target_read``)."""
    return {
        "sample_item_id": _member(member, "sample_item_id"),
        "candidate": _member(member, "candidate"),
        "target_compound_id": _member(member, "target_compound_id"),
        "target_read": bool(_member(member, "target_read")),
        "tier": _member(member, "tier"),
        "fit_score": _member(member, "fit_score"),
        "role": _member(member, "role"),
        "owner_batch_peak_id": _member(member, "owner_batch_peak_id"),
        "p_correct": _member(member, "p_correct"),
        **level_state(member),
    }


def _state_before(member: Any) -> dict:
    """What a mark keeps of a member under ``before``: its own fields and the
    engine that read it (``engine``)."""
    before = member_state(member)
    before.pop("sample_item_id", None)
    before["engine"] = _member(member, "engine")
    return before


#: What a member the in-app fold wrote for an unassigned peak read: nearly
#: every member a batch stage claims. A mark leaves this state out, and one
#: without a ``before`` means it, so a change to it changes what the stored
#: short marks put back.
BLANK_BEFORE = _state_before(
    {
        "tier": tier_code(TIER_UNASSIGNED),
        "role": role_code(ROLE_UNASSIGNED),
        "target_read": True,
        "engine": IN_APP_ENGINE,
    }
)


#: The batch stages that rewrite members, as their marks name them
#: (``batch_staleness.BatchStage`` spells the same names).
MARK_WATER_LADDERS = "water_ladders"
MARK_KNOWN_SPECIES = "known_species"
MARK_SEARCH = "search"
MARK_ISOTOPE_LINES = "isotope_lines"
MARK_SERIES = "series"

#: The version the running batch stage writes at, set by the pass that runs
#: it (``batch_stages``); None for a step run outside a pass.
STAGE_VERSION: ContextVar[Optional[int]] = ContextVar(
    "batch_stage_version", default=None
)


def batch_mark_of(member: Any) -> Optional[dict]:
    """The batch's mark on a member (``batch_written``), or None where the
    member reads its sample's own run or fold."""
    mark = _member(member, "batch_written")
    return mark if isinstance(mark, dict) and mark.get("stage") else None


def batch_mark(member: Any, stage: str) -> dict:
    """The mark a batch stage leaves on a member it is about to rewrite: the
    stage, the version it writes at, and what the member read before - its
    own fields, the engine that read it (``engine``), and the mark an earlier
    stage left nested inside - so a withdrawn decision can put it back.

    A member that read nothing before (:data:`BLANK_BEFORE`) and carries no
    earlier mark gets the stage and the version alone: that is nearly every
    mark, and the state was two fifths of the member's row (MAS-1920).

    It lives on the member, not on the batch peak's record of the decision,
    so it outlives that record (MAS-891): a later stage tells the batch's
    claim from the sample's own by it whatever became of the record.
    """
    mark = {"stage": stage, "version": STAGE_VERSION.get()}
    before = _state_before(member)
    earlier = batch_mark_of(member)
    if earlier is not None:
        before["batch_written"] = earlier
    if before != BLANK_BEFORE:
        mark["before"] = before
    return mark


def mark_member(member: Any, stage: Optional[str]) -> None:
    """Mark a member a batch stage is about to rewrite (:func:`batch_mark`);
    with no stage, take the mark off: a person's or an import's reading is
    not the batch's.

    Either way the member's own target compound comes off, and the flag that
    says the fold read it (``target_read``): that is what its sample matched
    the fold's reading to, and the member is about to read another identity,
    a stage's claim or a person's pin or an import. A stage's mark keeps both
    under ``before``, so a withdrawn claim puts them back
    (:func:`restore_marked`); a pin archives them with the rest of the member
    (``measured_state``), so its release puts them back. Until then the
    member is read as one folded before it kept a target, off its new
    identity's registry entry (``fold_view.member_target_id``). Its stated
    level comes off and goes back too.

    A stage's reading is this server's, whichever engine's run the member was
    folded from, so the member names the in-app engine (``engine``, MAS-1438)
    until the claim is withdrawn. A pin leaves the engine as it is, and an
    import writes its own (``batch_propagation``).
    """
    if stage is None:
        member.batch_written = None
    else:
        member.batch_written = batch_mark(member, stage)
        member.engine = IN_APP_ENGINE
    member.target_compound_id = None
    member.target_read = False
    restore_level(member, {})


def restore_marked(member: Any, stage: str) -> bool:
    """Put back what a member read before a stage's claim on it, where it still
    carries that stage's mark (:func:`batch_mark`): the stage's decision was
    withdrawn. A member a newer fold wrote carries no mark, and one a person
    curated since carries none either, so neither is touched.

    :return: Whether the member was put back.
    """
    mark = batch_mark_of(member)
    if mark is None or mark.get("stage") != stage:
        return False
    # The short mark: the member read nothing before.
    before = mark.get("before", BLANK_BEFORE)
    for key in (
        "candidate",
        "target_compound_id",
        "tier",
        "fit_score",
        "role",
        "owner_batch_peak_id",
        "p_correct",
    ):
        setattr(member, key, before.get(key))
    # A mark made before the flag holds none: the member reads as it did then.
    member.target_read = bool(before.get("target_read"))
    # One made before the engine was kept leaves the member's as it is.
    if "engine" in before:
        member.engine = before["engine"]
    restore_level(member, before)
    member.batch_written = before.get("batch_written")
    return True
