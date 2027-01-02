"""Stored levels derived again from the facts each run recorded.

The level's rules are versioned and kept apart from the facts they read
(``level_rules``), so a change to a rule needs a new rules version and a
re-level from the stored facts, never a new run, as long as it reads facts a
run records (``docs/dev/assignment_levels.md``, "The scale will still
change"). This module re-levels a sample's run from what it stored: each
committed row's ``provenance.peak_facts`` and the run's records (its
measurement model with the instrument class and the calibrated window, its
reagent profile, its level space), by the rules of this build.

Nothing is relabelled. A row whose run did not record a fact the rules read
states no level, its level of an older scale kept apart as
``identification_level_before``, and the run's summary names what is missing
(``needs_rerun``): assigning the sample again records it. A run levelled on
peaky's scale by an earlier rules version is levelled again on this one. A
batch's levels are its pass's: a pass of the batch's stages states them again
from its records (``batch_level``).

Run once after an upgrade that bumps the rules' version (the maintenance
script ``relevel_runs``); a run already on this version is skipped.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from functools import partial
from typing import Any, Optional

from sqlalchemy import select

from mascope_backend.api.new.cheminfo.utils import to_explicit_isotope_format
from mascope_backend.api.new.peak_assignments.config import IN_APP_ENGINE
from mascope_backend.api.new.peak_assignments.identification_level import (
    BEFORE,
    IDENTIFICATION_LEVEL,
    LEVEL_SUMMARY,
    hand_level,
    level_rows,
    of_an_older_scale,
)
from mascope_backend.api.new.peak_assignments.level_inputs import recorded_facts
from mascope_backend.api.new.peak_assignments.level_rules import (
    FINAL_RUN,
    RULES_VERSION,
    Options,
)
from mascope_backend.api.new.peak_assignments.row_terms import LEVEL_SPACE_KEY
from mascope_backend.db import IonizationMechanism, PeakAssignment, PeakAssignmentRun


#: The run statuses whose rows a re-level reads: a run that completed.
COMPLETED = "completed"


def rules_version_of(config: Optional[dict]) -> Optional[int]:
    """The rules' version a run's levels were stated by, or None for a run
    that recorded none: its summary beside the tiering record, or inside it
    for a run from before MAS-1650."""
    config = config if isinstance(config, dict) else {}
    summary = config.get(LEVEL_SUMMARY)
    if not isinstance(summary, dict):
        summary = (config.get("tiering") or {}).get(LEVEL_SUMMARY)
    version = summary.get("level_rules_version") if isinstance(summary, dict) else None
    return version if isinstance(version, int) else None


def is_stale(config: Optional[dict]) -> bool:
    """Whether a run's levels were stated by rules other than this build's."""
    return rules_version_of(config) != RULES_VERSION


def relevel_rows(
    rows: Iterable[dict],
    config: Optional[dict],
    notation_by_id: Mapping[str, str],
    *,
    options: Options = FINAL_RUN,
) -> dict:
    """Level a run's stored rows again by this build's rules.

    :param rows: The run's rows as stored (``role``, ``assigned_formula``,
        ``ion_formula``, ``ionization_mechanism_id``, ``source``, ``level``
        and ``provenance``), mutated in place.
    :param config: The run's stored config.
    :param notation_by_id: The mechanisms' notations by id.
    :return: The run's new level summary (``identification_level.
        level_rows``), which names the facts missing where any is.
    """
    config = config if isinstance(config, dict) else {}
    rows = [row for row in rows if row.get("assigned_formula")]
    before = {}
    for row in rows:
        provenance = row.get("provenance")
        record = (
            provenance.get(IDENTIFICATION_LEVEL)
            if isinstance(provenance, dict)
            else None
        )
        if isinstance(record, dict) and record.get("rules_version") != RULES_VERSION:
            before[id(row)] = record
    run = recorded_facts(rows, config, notation_by_id)
    summary = level_rows(rows, run, options=options)
    for row in rows:
        record = before.get(id(row))
        if of_an_older_scale(record):
            # A level of the scale before peaky's: kept apart, never relabelled.
            row["provenance"][BEFORE] = record
    return summary


async def notations(session) -> dict[str, str]:
    """Every mechanism's notation by id, a labelled element spelled as a run
    spells it (``sample_mechanisms._untargeted_ionization_notations``):
    ``[M+[15N]O3]-`` for ``[M+^NO3]-``."""
    found = (
        await session.execute(
            select(
                IonizationMechanism.ionization_mechanism_id,
                IonizationMechanism.ionization_mechanism,
            )
        )
    ).all()
    return {
        str(mechanism_id): to_explicit_isotope_format(str(notation))[0]
        for mechanism_id, notation in found
    }


def level_in_run(
    row: dict, config: Optional[dict], notation_by_id: Mapping[str, str]
) -> dict:
    """The level of a row no stage of its run elected (``identification_level.
    hand_level``), with the facts the run recorded: what a re-level of the
    run gives the row.

    :param row: The row, as it is written.
    :param config: The run's stored config.
    :param notation_by_id: The mechanisms' notations (:func:`notations`).
    """
    return hand_level(row, recorded_facts([row], config, notation_by_id))


async def in_app_levels(
    session, run_ids: Iterable[str]
) -> dict[str, Callable[[dict], dict]]:
    """What levels a row a batch writes into each of these runs
    (:func:`level_in_run`).

    :param run_ids: The runs whose rows the batch may rewrite.
    :return: By run, the in-app engine's alone: a batch rewrites no row of
        another engine's run.
    """
    config = PeakAssignmentRun.config
    found = (
        await session.execute(
            select(
                PeakAssignmentRun.peak_assignment_run_id,
                config["measurement_model"],
                config[("resolved_profile", "profile")],
                config[(LEVEL_SPACE_KEY, "nox_skeleton")],
            ).where(
                PeakAssignmentRun.peak_assignment_run_id.in_(sorted(set(run_ids))),
                PeakAssignmentRun.engine == IN_APP_ENGINE,
            )
        )
    ).all()
    notation_by_id = await notations(session) if found else {}
    return {
        run_id: partial(
            level_in_run,
            config={
                "measurement_model": model,
                "resolved_profile": {"profile": profile},
                LEVEL_SPACE_KEY: {"nox_skeleton": nox_skeleton},
            },
            notation_by_id=notation_by_id,
        )
        for run_id, model, profile, nox_skeleton in found
    }


_ROW_COLUMNS = (
    "peak_assignment_id",
    "role",
    "assigned_formula",
    "ion_formula",
    "ionization_mechanism_id",
    "owner_peak_assignment_id",
    "source",
    "level",
    "provenance",
)


async def relevel_run(
    session,
    run_id: str,
    *,
    notation_by_id: Optional[Mapping[str, str]] = None,
    dry_run: bool = False,
    options: Options = FINAL_RUN,
) -> dict:
    """Re-level one stored run and write its rows' levels and its summary.

    :param session: An open session; the caller commits.
    :param run_id: The run.
    :param notation_by_id: The mechanisms' notations (:func:`notations`),
        read when not given.
    :param dry_run: Read and level, write nothing.
    :return: ``{"run", "summary", "moved"}``: the new summary and how many
        rows' level changed, by ``"<before> -> <after>"``.
    """
    run = await session.get(PeakAssignmentRun, run_id)
    if run is None:
        raise LookupError(f"No run {run_id}")
    notation_by_id = notation_by_id or await notations(session)
    committed = select(PeakAssignment).where(
        PeakAssignment.peak_assignment_run_id == run_id,
        PeakAssignment.assigned_formula.is_not(None),
    )
    if not dry_run:
        # A person's edit and a batch's stages write these rows too: locked, so
        # the provenance written back holds what they wrote before.
        committed = committed.with_for_update()
    stored = (await session.execute(committed)).scalars().all()
    rows = [
        {key: _copied(getattr(assignment, key)) for key in _ROW_COLUMNS}
        for assignment in stored
    ]
    old = {row["peak_assignment_id"]: row.get("level") for row in rows}
    summary = relevel_rows(rows, run.config, notation_by_id, options=options)
    moved: Counter = Counter()
    by_id = {assignment.peak_assignment_id: assignment for assignment in stored}
    for row in rows:
        before, after = old[row["peak_assignment_id"]], row.get("level")
        if before != after:
            moved[f"{before} -> {after}"] += 1
        if dry_run:
            continue
        assignment = by_id[row["peak_assignment_id"]]
        assignment.level = after
        assignment.provenance = row["provenance"]
    if not dry_run:
        config = dict(run.config or {})
        config[LEVEL_SUMMARY] = summary
        run.config = config
    return {"run": run_id, "summary": summary, "moved": dict(moved)}


def _copied(value: Any) -> Any:
    """A stored value the re-level may change: its provenance copied, so the
    ORM sees the new one as a change."""
    if isinstance(value, dict):
        return {key: _copied(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [_copied(inner) for inner in value]
    return value


async def stale_runs(session, *, limit: Optional[int] = None) -> list[str]:
    """The in-app engine's completed runs whose levels were stated by rules
    other than this build's: every one levelled before peaky's scale, and
    any levelled by an earlier version of its rules."""
    found = (
        await session.execute(
            select(PeakAssignmentRun.peak_assignment_run_id, PeakAssignmentRun.config)
            .where(
                PeakAssignmentRun.engine == IN_APP_ENGINE,
                PeakAssignmentRun.status == COMPLETED,
            )
            .order_by(PeakAssignmentRun.peak_assignment_run_id)
        )
    ).all()
    stale = [run_id for run_id, config in found if is_stale(config)]
    return stale[:limit] if limit is not None else stale


__all__ = [
    "BEFORE",
    "in_app_levels",
    "is_stale",
    "level_in_run",
    "notations",
    "relevel_rows",
    "relevel_run",
    "rules_version_of",
    "stale_runs",
]
