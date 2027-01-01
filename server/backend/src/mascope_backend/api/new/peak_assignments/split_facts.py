"""The split's decompositions, recorded as a committed row's fact.

The reference engine's level rules ask whether a committed neutral and its
channel are the only plausible split of the ion (peaky's contract, §6; the fact
map of ``docs/dev/assignment_levels.md``, step 2). The decompositions they read
are enumerated by ``mascope_tools.composition.decompositions``: every reading
of the ion over the contract's grid, each with its plausibility test and the
context window's verdict, and the readings only a locked side channel gives,
apart. This module records them, with no verdict on the split:

- **On each committed monoisotopic row** that carries its facts record
  (``peak_facts.PEAK_FACTS``), as :data:`peak_facts.SPLIT` (:func:`record_splits`),
  over the run's grid: the reagent profile's own channels as the reference
  lists them (``decompositions.PROFILE_CHANNELS``) and every channel the run
  committed a reading through. Beside the readings, the label's pin
  inputs (:func:`label_inputs`): whether the row's channel, its ion and its
  neutral carry the labelled reagent's atom; and the space the readings were
  judged in, by name.
- **On each batch peak** (:func:`batch_split`), the batch level stage records
  the decompositions of its consensus ion over the batch's grid: every
  channel its members' runs read in, pooled, in the space their records name.

The space they are judged in here is the run's search grid. The identification
level reads them in its own space, where the competitors are counted: a family
the run opened on evidence and a formula its lists name are in that one and
not in the grid, so it asks each reading's elements and windows again
(``level_inputs.split_space``). The cross-channel pass's own record of a
same-ion family (``cross_channel``, ``ambiguous_nitrogen``,
``same_ion_settled``) stays as it is: the tier reads it. The batch's label
vetoes and the twins' alien set are the batch checks' facts (MAS-1701), on the
batch peak.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from mascope_backend.api.new.peak_assignments.cross_channel import carries_label
from mascope_backend.api.new.peak_assignments.peak_facts import (
    PEAK_FACTS,
    SPLIT,
    provenance_of,
)
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_M0
from mascope_tools.composition.decompositions import (
    SplitSpace,
    decompositions,
    is_ion_only,
    is_uronium,
    profile_channels,
    split_grid,
)
from mascope_tools.composition.profiles import get_reagent_profile


#: The key a batch peak's level record holds its split facts under
#: (:func:`batch_split`).
BATCH_SPLIT = "split_facts"


def space_of(resolved: Any) -> SplitSpace:
    """The space a run's readings are judged in: its resolved element space and
    its context's windows (a ``profiles.ResolvedProfile``)."""
    return SplitSpace(
        element_ranges=resolved.element_ranges,
        windows=resolved.context.ratio_windows(),
        nox_skeleton=bool(resolved.nox_skeleton),
        profile=resolved.profile.name,
        context=resolved.context.name,
    )


def label_inputs(
    notation: str | None, ion_formula: str | None, formula: str | None
) -> dict[str, bool] | None:
    """What the 15N label's pin reads of a reading (§6.4): whether its channel
    (``adduct``), its ion (``ion``) and its neutral (``neutral``) carry the
    labelled reagent's atom; None where none does."""
    inputs = {
        "adduct": carries_label(notation),
        "ion": carries_label(ion_formula),
        "neutral": carries_label(formula),
    }
    return inputs if any(inputs.values()) else None


def _split_record(
    ion_formula: str | None,
    own: str | None,
    formula: str | None,
    grid: Sequence[str],
    locked: Sequence[str],
    space: SplitSpace,
) -> dict:
    record = decompositions(ion_formula, own, grid, locked, space)
    label = label_inputs(own, ion_formula, formula)
    if label is not None:
        record["label"] = label
    record["space"] = space.to_json()
    return record


def committed_channels(
    rows: Iterable[dict], notation_by_id: Mapping[str, str]
) -> list[str]:
    """The channels a run committed a monoisotopic reading through, each once,
    in ledger order; an ion-only one too, which the grid leaves out."""
    channels: dict[str, None] = {}
    for row in rows:
        if row.get("role") != ROLE_M0 or not row.get("assigned_formula"):
            continue
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if notation:
            channels[notation] = None
    return list(channels)


def record_splits(
    rows: Iterable[dict],
    *,
    notation_by_id: Mapping[str, str],
    resolved: Any,
) -> int:
    """Record each committed monoisotopic row's decompositions as its fact.

    Recorded only on a row that carries its facts record, as the rival tests
    are (``rival_tests.judge_rivals``): a row from before them reads its other
    facts off its tier reasons, which a record of its split alone would hide.

    :param rows: The run's rows, mutated in place.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param resolved: The run's resolved chemistry (``profiles.ResolvedProfile``).
    :return: How many rows it recorded.
    """
    rows = list(rows)
    recording = [
        row
        for row in rows
        if row.get("role") == ROLE_M0
        and row.get("assigned_formula")
        and isinstance((row.get("provenance") or {}).get(PEAK_FACTS), dict)
    ]
    if not recording:
        return 0
    space = space_of(resolved)
    # The profile's channels as the reference lists them, not its detection
    # fingerprint: a nitrate run's grid holds [M-H]- though it committed none.
    own_channels = profile_channels(resolved.profile)
    # Every channel the run committed through, a row's that carries no facts
    # record too.
    committed = committed_channels(rows, notation_by_id)
    uronium = is_uronium(resolved.profile)
    grids: dict[str | None, tuple[list[str], list[str]]] = {}
    for row in recording:
        own = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if own not in grids:
            grids[own] = split_grid(own_channels, committed, own, uronium=uronium)
        grid, locked = grids[own]
        provenance_of(row)[PEAK_FACTS][SPLIT] = _split_record(
            row.get("ion_formula"),
            own,
            row.get("assigned_formula"),
            grid,
            locked,
            space,
        )
    return len(recording)


def batch_grid(records: Iterable[dict | None]) -> list[str]:
    """The batch's channels: every channel a member's run read in, pooled from
    their split records (each its run's grid and its own channel), each once
    in the order first seen."""
    channels: dict[str, None] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        for notation in [*(record.get("grid") or []), record.get("channel")]:
            if notation and not is_ion_only(notation):
                channels[str(notation)] = None
    return list(channels)


def batch_split(
    ion_formula: str | None,
    formula: str | None,
    members: Sequence[dict | None],
    channels: Sequence[str],
) -> dict | None:
    """A batch peak's decompositions: its consensus ion over the batch's grid.

    :param ion_formula: The consensus ion.
    :param formula: The consensus neutral.
    :param members: The split records of its members whose run committed the
        consensus formula; the first that reads its ion names the channel and
        the space, and where none does the first names the space alone.
    :param channels: The batch's grid (:func:`batch_grid`).
    :return: The record, as a row's (:func:`record_splits`); None where no
        member carries one.
    """
    held = [record for record in members if isinstance(record, dict)]
    if not held:
        return None
    reading = next(
        (record for record in held if record.get("ion") == ion_formula), None
    )
    space = SplitSpace.from_json((reading or held[0]).get("space"))
    if space is None:
        return None
    try:
        profile = get_reagent_profile(str(space.profile))
    except (KeyError, ValueError):
        profile = None
    # The channel is a member's that reads the consensus ion; none, none.
    own = reading.get("channel") if reading is not None else None
    grid, locked = split_grid(channels, (), own, uronium=is_uronium(profile))
    return _split_record(ion_formula, own, formula, grid, locked, space)


__all__ = [
    "BATCH_SPLIT",
    "batch_grid",
    "batch_split",
    "committed_channels",
    "label_inputs",
    "record_splits",
    "space_of",
]
