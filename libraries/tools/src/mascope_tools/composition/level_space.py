"""The level space: the ions a reading's level counts as its competitors.

The reference engine's level rules (peaky's evidence-level contract, §5.2, at
``v0.11.0b1``) count a reading's competitors in a space of their own, narrower
than the search's: the context's element space with its Van Krevelen windows,
the contaminant families at least two files hold real evidence for, no
cross-family mixtures, and the curated formulas. This module builds that space
over Mascope's chemistry and enumerates it, as facts with no verdict on the
level (``docs/dev/assignment_levels.md``, "The fact map", step 1):

- **The base space** is the run's resolved element space
  (``ResolvedProfile.element_ranges``, the search's grid) with its context's
  H/C, O/C, N/C and DBE/C windows as a filter, not a weight (the context
  filter of the contract's ``levels/space.py``), on the organonitrate skeleton
  where the run reads one. A neutral outside a window is no competitor; the
  enumeration records it apart (:data:`WINDOWS`).
- **A family** (:data:`FAMILIES`) is a heteroatom the base can lack, opened by
  the committed readings that carry it, and named by the contract's family
  that brings it: sulfur, silicon, fluorine, chlorine and bromine. Mascope
  has no contaminant pass: a family's element reaches a run through a
  reference list, the halogen-twin re-search or the grid, so every committed
  reading that carries it opens the family in its file. Phosphorus and iodine
  open no family, as in the contract: only a curated formula carries them.
- **Real evidence** in a file (:func:`file_families`): a reading of the family
  that counts as *Assigned* (decision MAS-1710, 1C: evidence at or above
  :data:`ASSIGNED_EVIDENCE` and no 5b setter naming it), or the file's own
  diagnostic line of it (:data:`DIAGNOSTIC_LINES`), of an element the neutral
  carries and its channel adds none of. Fluorine has no minor line: it needs a
  CF2 chain of :data:`FAMILY_F_CHAIN_MIN` Assigned fluorine neutrals.
- **The families of a run** (:func:`level_families`): the families at least
  :data:`FAMILY_MIN_FILES` files hold real evidence for enter the space; one
  at least that many files opened, with too few holding evidence, is
  *unevidenced*; one fewer files opened is *dropped*. A one-file source keeps
  every family its file holds evidence for. A bromide (chloride) reagent's own
  halogen is always open (the contract's reagent family).
- **No cross-family mixtures** (:func:`space_profiles`): a family's profile
  raises its element from zero to the family's ceiling and keeps another
  heteroatom of the base only where an open family brings it.
- **The shadow space**: every family enough files opened, mixtures kept. An
  ion only it proposes is no competitor; it is listed apart, *not counted*.
- **A committed reading the space drops** is levelled in the shadow where the
  shadow admits it, or where another channel reads a plausible neutral off its
  ion (:meth:`LevelSpace.reaches`): the space then holds the ion, and counts
  its competitors as it is. Else it is levelled in the space widened to admit
  it (:meth:`LevelSpace.widened`): its element caps raised to its counts, and
  a window failure of the kind its own is admitted, so competitors of its own
  class still count.
- **The curated formulas** (the run's reference lists) pass every profile, the
  windows, the valence tests and the oxygen cap, as the contract's space asks
  a curated formula nothing: a list that names a radical (HO2) names its ion.
  As a *decomposition* of an ion one is still asked the valence tests (§6.2),
  so a listed radical's split stays open.

Chlorine and bromine on a positive run open no family space: the contract's
positive families of them are isotope-gated, and a row opens its halogen for
itself on its own line (``own_line_open``, the backend's).

Written from the contract, not ported. What differs from it, and why: the
contract's contexts declare families that need no evidence (siloxanes on a
uronium run); Mascope's carry no such list, and its base space is the run's
grid, so a declared family's element counts only where the grid holds it. A
TOF's own rules (silicon on its siloxane chain, only the halogen lines
diagnostic, the small-acid band) are MAS-1709's.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any

import numpy as np

from mascope_tools.composition.composition_search import find_compositions
from mascope_tools.composition.decompositions import (
    TEST_ELEMENT_SPACE,
    TEST_ODD_ELECTRON,
    TEST_OXYGEN_CAP,
    VALENCE_TESTS,
    failed_test,
    is_ion_only,
    windows_outside,
)
from mascope_tools.composition.models import CompositionSearchConfig
from mascope_tools.composition.profiles import (
    format_element_ranges,
    parse_element_ranges,
)
from mascope_tools.composition.search_grids import grids_for_targets
from mascope_tools.composition.utils import (
    composition_mass,
    formula_identity,
    ion_counts,
    ion_identity,
    neutral_counts,
    parse_composition,
    parse_ionization,
    to_hill_order,
)


__all__ = [
    "ASSIGNED_EVIDENCE",
    "DIAGNOSTIC_LINES",
    "ELEMENT_CEILING",
    "FAMILIES",
    "FAMILY_F_CHAIN_MIN",
    "FAMILY_MIN_FILES",
    "HETEROATOMS",
    "IN",
    "OUT",
    "WINDOWS",
    "CuratedIons",
    "LevelSpace",
    "Probe",
    "Reading",
    "boxes_of",
    "build_spaces",
    "carried",
    "cf2_chain",
    "channel_adds",
    "counts_of",
    "file_families",
    "is_assigned",
    "level_families",
    "line_isotopes",
    "probe",
    "probe_many",
    "space_profiles",
    "step_chain",
]


#: Evidence (fit x plausibility) at or above which a committed reading counts
#: as *Assigned* where the contract reads its tier (decision MAS-1710, 1C).
#: The level's own copy of today's assigned band
#: (``second_channel.tier_for_evidence``), not read from it: a later change to
#: the tier's bands moves no level.
ASSIGNED_EVIDENCE = 0.75

#: Files that must hold real evidence for a family before it enters the run's
#: space, or open it before it enters the shadow (the contract's
#: ``FAMILY_MIN_FILES``); a one-file source needs its one file.
FAMILY_MIN_FILES = 2

#: Assigned fluorine neutrals a CF2 chain needs before it opens the fluorine
#: family in a file (the contract's ``FAMILY_F_CHAIN_MIN``).
FAMILY_F_CHAIN_MIN = 3

#: The heteroatoms beyond the CHO(N) core.
HETEROATOMS: tuple[str, ...] = ("S", "P", "Si", "F", "Cl", "Br", "I")

#: Each family's element, and the contract's family that brings it.
FAMILIES: dict[str, str] = {
    "S": "organosulfur",
    "Si": "siloxane",
    "F": "fluorinated",
    "Cl": "organochlorine",
    "Br": "organobromine",
}

#: The most atoms of its element a family's profile holds: the contract's
#: element ceiling (``degeneracy.ELEMENT_CEILING``), the widest of its
#: families of the element.
ELEMENT_CEILING: dict[str, int] = {"S": 2, "Si": 12, "F": 25, "Cl": 4, "Br": 2}

#: A family's diagnostic isotope lines: the file's own line of one is real
#: evidence (the contract's ``FAMILY_DIAG_LINES``). Fluorine has none.
DIAGNOSTIC_LINES: dict[str, tuple[str, ...]] = {
    "S": ("34S",),
    "Si": ("29Si", "30Si"),
    "Cl": ("37Cl",),
    "Br": ("81Br",),
}

#: The families that open no space on a positive run: the contract's positive
#: families of chlorine and bromine are isotope-gated, and a row opens its
#: halogen for itself on its own line.
GATED_ON_POSITIVE: frozenset[str] = frozenset({"Cl", "Br"})

#: One CF2 step, the fluorine family's chain.
CF2_STEP: dict[str, int] = {"C": 1, "F": 2}

#: What :meth:`LevelSpace.verdict` answers: the space admits the neutral; only
#: the context's windows keep it out; or it is outside the space.
IN = "in"
WINDOWS = "windows"
OUT = "out"

#: The ppm a probe's search reaches past its window, so a reading on the edge
#: is enumerated and then judged against the window exactly.
PROBE_PAD_PPM = 0.05

#: The most readings a probe asks the search for per channel; a probe that
#: fills it says so (``censored``).
PROBE_MAX_ROWS = 2000


# --- Counts ---------------------------------------------------------------------


def counts_of(formula: str | None) -> dict[str, int] | None:
    """A formula's element counts, zeros left out; None where it is unread."""
    if not formula:
        return None
    try:
        counts = {
            str(symbol): int(count)
            for symbol, count in parse_composition(str(formula)).items()
            if count
        }
    except Exception:  # noqa: BLE001 - an unreadable formula has no counts
        return None
    return counts or None


def carried(counts: Mapping[str, int]) -> list[str]:
    """The heteroatoms a neutral carries, in :data:`HETEROATOMS` order."""
    return [element for element in HETEROATOMS if counts.get(element, 0) > 0]


@lru_cache(maxsize=256)
def channel_adds(notation: str | None) -> dict[str, int]:
    """What a channel adds to the neutral, per element; empty where it adds
    nothing or nobody can read it."""
    if not notation:
        return {}
    try:
        return dict(ion_counts({}, parse_ionization(str(notation))))
    except Exception:  # noqa: BLE001 - an unread channel adds nothing known
        return {}


#: The count tests a curated formula is not asked (:meth:`LevelSpace.verdict`):
#: all but the odd electron's, as a list makes no radical a rival (MAS-1465).
_CURATED_PASSES = frozenset({*VALENCE_TESTS, TEST_OXYGEN_CAP}) - {TEST_ODD_ELECTRON}


def _count_test(counts: Mapping[str, int], *, radicals: bool = False) -> str | None:
    """The first count test of a plausible neutral it fails (§6.2), the
    element space aside: a negative count, empty, a labelled atom, DBE. A
    half-integer DBE passes where ``radicals`` do."""
    test = failed_test(counts, "", radicals=radicals)
    return None if test == TEST_ELEMENT_SPACE else test


def _inside(counts: Mapping[str, int], ranges: Mapping[str, tuple[int, int]]) -> bool:
    for element, count in counts.items():
        bounds = ranges.get(element)
        if bounds is None or not bounds[0] <= count <= bounds[1]:
            return False
    return all(counts.get(element, 0) >= low for element, (low, _) in ranges.items())


# --- The spaces ------------------------------------------------------------------


Ranges = dict[str, tuple[int, int]]


def space_profiles(
    base: Mapping[str, tuple[int, int]],
    families: Iterable[str],
    *,
    mixtures: bool,
) -> list[Ranges]:
    """The element spaces a space admits a neutral in: the base, and one per
    open family whose element the base holds none of, raised to the family's
    ceiling. Without ``mixtures`` (the level space) a family's profile keeps
    another heteroatom of the base only where an open family brings it too:
    nitrogen, the core, always.

    :param base: The base element space.
    :param families: The open families' elements.
    :param mixtures: Whether a family's profile keeps the base's other
        heteroatoms (the shadow space).
    """
    families = [element for element in families if element in FAMILIES]
    out: list[Ranges] = [dict(base)]
    for element in families:
        if base.get(element, (0, 0))[1] > 0:
            continue  # the base holds it: the family raises no cap
        profile = dict(base)
        profile[element] = (0, ELEMENT_CEILING[element])
        if not mixtures:
            for other in HETEROATOMS:
                if other != element and other in profile and other not in families:
                    profile.pop(other)
        if profile not in out:
            out.append(profile)
    return out


@dataclass(frozen=True, eq=False)
class LevelSpace:
    """A space the level counts competitors in.

    :param profiles: Its element spaces (:func:`space_profiles`).
    :param windows: The context's ratio windows, a filter.
    :param nox_skeleton: Whether the windows read an organonitrate's skeleton.
    :param curated: The curated formulas' identities, which pass every
        profile, the windows, the oxygen cap and the valence tests but the odd
        electron's.
    :param accepts: The window kinds a widened space admits (:meth:`widened`).
    :param families: The open families' elements, for the record.
    """

    profiles: tuple[Ranges, ...]
    windows: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    nox_skeleton: bool = False
    curated: frozenset[str] = frozenset()
    accepts: frozenset[str] = frozenset()
    families: tuple[str, ...] = ()

    def verdict(
        self,
        counts: Mapping[str, int],
        formula: str | None = None,
        *,
        committed: bool = False,
    ) -> tuple[str, Any]:
        """Whether the space admits a neutral.

        :param counts: The neutral's element counts.
        :param formula: Its formula, asked whether it is curated.
        :param committed: Whether it is the reading being levelled. One is not
            refused for being a radical (decision MAS-1710, 3A), which any
            other ion's neutral is, a curated one too: no radical is a
            competitor (decision MAS-1465).
        :return: ``(IN, None)``; ``(WINDOWS, [ratio, ...])`` where it passes
            an element space and only the windows keep it out; or
            ``(OUT, test)`` with the first test it fails.
        """
        held = {element: count for element, count in counts.items() if count}
        test = _count_test(held, radicals=committed)
        if test in (None, *_CURATED_PASSES) and self.is_curated(formula):
            return IN, None
        if test is not None:
            return OUT, test
        if not any(_inside(held, profile) for profile in self.profiles):
            return OUT, TEST_ELEMENT_SPACE
        outside = windows_outside(held, self.windows, self.nox_skeleton)
        if not outside or set(outside) <= self.accepts:
            return IN, None
        return WINDOWS, outside

    def is_curated(self, formula: str | None) -> bool:
        """Whether the run's lists name a neutral, whatever channel each
        reads it through."""
        return bool(formula) and formula_identity(formula) in self.curated

    def admits(
        self,
        counts: Mapping[str, int],
        formula: str | None = None,
        *,
        committed: bool = False,
    ) -> bool:
        """Whether the space admits a neutral (:meth:`verdict` is ``IN``)."""
        return self.verdict(counts, formula, committed=committed)[0] == IN

    def reaches(self, ion: str | None, channels: Iterable[str]) -> bool:
        """Whether a channel reads a plausible neutral of the space off an ion:
        one that passes the count tests, a curated one too (§6.2), and that
        the space admits. The ion-only channels read none.

        :param ion: The ion's formula, with its charge.
        :param channels: The channels, as notations.
        """
        identity = ion_identity(ion)
        held = counts_of(identity[0]) if identity else None
        for notation in channels if held else ():
            if not notation or is_ion_only(notation):
                continue
            try:
                neutral = neutral_counts(held, parse_ionization(str(notation)))
            except Exception:  # noqa: BLE001 - an unread channel reads nothing
                continue
            if neutral and _count_test(neutral) is None:
                if self.admits(neutral, to_hill_order(neutral)):
                    return True
        return False

    def widened(
        self, counts: Mapping[str, int], formula: str | None = None
    ) -> tuple[LevelSpace, dict] | None:
        """This space widened to admit a committed neutral's class.

        Each profile's element caps are raised to the neutral's counts, and a
        window failure of a kind its own is admitted: a competitor that fails
        the same window counts, so the reading does not read unique by
        default (the contract's ``Space.relaxed``).

        :return: The widened space and what was widened (``raised``: each
            element's cap before and after; ``accepts``: the window kinds
            admitted); None where no widening admits it, as where it fails a
            count test other than a radical's odd electron.
        """
        held = {element: count for element, count in counts.items() if count}
        raised: dict[str, list[int]] = {}
        profiles = []
        for profile in self.profiles:
            wide = dict(profile)
            for element, count in held.items():
                low, high = wide.get(element, (0, 0))
                if count > high or count < low:
                    raised.setdefault(element, [high, count])
                    wide[element] = (min(low, count), max(high, count))
            profiles.append(wide)
        accepts = frozenset(windows_outside(held, self.windows, self.nox_skeleton))
        space = replace(self, profiles=tuple(profiles), accepts=self.accepts | accepts)
        if not space.admits(held, formula, committed=True):
            return None
        return space, {
            "raised": {element: raised[element] for element in sorted(raised)},
            "accepts": sorted(accepts),
        }

    def element_ranges(self) -> list[str]:
        """The boxes a probe of the space enumerates (:func:`boxes_of`)."""
        return boxes_of([self])

    def to_json(self) -> dict:
        """The space as a record names it: its families and profiles."""
        return {
            "families": list(self.families),
            "profiles": [format_element_ranges(profile) for profile in self.profiles],
        }


def _within(inner: Ranges, outer: Ranges) -> bool:
    """Whether every neutral one profile admits, another admits too."""
    return all(
        element in outer and outer[element][0] <= low and high <= outer[element][1]
        for element, (low, high) in inner.items()
    ) and all(
        inner.get(element, (0, 0))[0] >= low for element, (low, _) in outer.items()
    )


def boxes_of(spaces: Iterable[LevelSpace | None]) -> list[str]:
    """The boxes a probe of every space enumerates: each profile of them that
    no other holds, as the finder's range string. A family's profile never
    mixes with another family's, so each is enumerated alone: one box of
    every element at once would hold mixtures neither space admits, and
    cost the most of all."""
    profiles: list[Ranges] = []
    for space in spaces:
        if space is not None:
            profiles.extend(space.profiles)
    kept: list[Ranges] = []
    for index, profile in enumerate(profiles):
        held = any(
            _within(profile, other) and (other != profile or other_index < index)
            for other_index, other in enumerate(profiles)
            if other_index != index
        )
        if not held:
            kept.append(profile)
    return [format_element_ranges(profile) for profile in kept]


def build_spaces(
    element_ranges: str,
    windows: Mapping[str, tuple[float, float]],
    *,
    families: Iterable[str],
    opened: Iterable[str],
    nox_skeleton: bool = False,
    curated: Iterable[str] = (),
    positive: bool = False,
) -> tuple[LevelSpace, LevelSpace | None]:
    """A run's level space and its shadow.

    :param element_ranges: The base element space, the run's resolved grid.
    :param windows: The context's ratio windows.
    :param families: The families open in the level space
        (:func:`level_families`).
    :param opened: The families enough files opened, the shadow's.
    :param nox_skeleton: Whether the windows read the organonitrate skeleton.
    :param curated: The run's curated formulas.
    :param positive: Whether the run is positive, whose chlorine and bromine
        families open no space (:data:`GATED_ON_POSITIVE`).
    :return: The level space, and the shadow where its profiles differ.
    """
    base = parse_element_ranges(element_ranges)
    gated = GATED_ON_POSITIVE if positive else frozenset()
    level_families_ = tuple(f for f in families if f in FAMILIES and f not in gated)
    shadow_families = tuple(
        dict.fromkeys(
            [*level_families_, *(f for f in opened if f in FAMILIES and f not in gated)]
        )
    )
    curated_ids = frozenset(formula_identity(formula) for formula in curated)
    level = LevelSpace(
        profiles=tuple(space_profiles(base, level_families_, mixtures=False)),
        windows=dict(windows),
        nox_skeleton=nox_skeleton,
        curated=curated_ids,
        families=level_families_,
    )
    shadow_profiles = tuple(space_profiles(base, shadow_families, mixtures=True))
    if list(shadow_profiles) == list(level.profiles):
        return level, None
    return level, replace(level, profiles=shadow_profiles, families=shadow_families)


# --- The families of a file and of a run --------------------------------------------


@dataclass(frozen=True)
class Reading:
    """A committed reading of a file, as the family evidence reads it.

    :param formula: Its neutral.
    :param channel: The channel it was read through.
    :param evidence: Its evidence, fit x plausibility; None where unscored.
    :param setters: The 5b setters that name it (decision MAS-1710, 3A).
    :param lines: The isotopes its committed isotope lines name
        (:func:`line_isotopes`).
    :param row: Its row's id, for the record.
    """

    formula: str
    channel: str | None = None
    evidence: float | None = None
    setters: tuple[str, ...] = ()
    lines: frozenset[str] = frozenset()
    row: str | None = None


def is_assigned(reading: Reading) -> bool:
    """Whether a reading counts as *Assigned* (decision MAS-1710, 1C)."""
    return (
        reading.evidence is not None
        and reading.evidence >= ASSIGNED_EVIDENCE
        and not reading.setters
    )


def line_isotopes(label: str | None) -> set[str]:
    """The heavy isotopes an isotopologue's label names, one per isotope:
    ``"37Cl2"`` and ``"13C+37Cl"`` both name ``37Cl``."""
    isotopes: set[str] = set()
    for part in str(label or "").split("+"):
        part = part.strip()
        digits = len(part) - len(part.lstrip("0123456789"))
        if not digits:
            continue
        rest = part[digits:]
        symbol = rest[:2] if len(rest) > 1 and rest[1].islower() else rest[:1]
        if symbol:
            isotopes.add(part[:digits] + symbol)
    return isotopes


def step_chain(
    neutrals: Iterable[str], step: Mapping[str, int], need: str
) -> list[str]:
    """The longest chain among neutrals one ``step`` apart, each keeping a
    carbon and some ``need``; its members, by formula, lightest first."""
    found = {}
    for neutral in neutrals:
        counts = counts_of(neutral)
        if counts and counts.get("C", 0) >= 1 and counts.get(need, 0) >= 1:
            found[to_hill_order(counts)] = counts
    best: list[str] = []
    seen: set[str] = set()
    for start in sorted(found):
        if start in seen:
            continue
        chain, stack = {start}, [start]
        while stack:
            counts = found[stack.pop()]
            for sign in (-1, 1):
                moved = dict(counts)
                for element, count in step.items():
                    moved[element] = moved.get(element, 0) + sign * count
                if any(count < 0 for count in moved.values()):
                    continue
                key = to_hill_order({e: c for e, c in moved.items() if c})
                if key in found and key not in chain:
                    chain.add(key)
                    stack.append(key)
        seen |= chain
        if len(chain) > len(best):
            best = sorted(chain, key=lambda f: (found[f].get("C", 0), f))
    return best


def cf2_chain(neutrals: Iterable[str]) -> list[str]:
    """The longest CF2 chain among fluorine neutrals (:func:`step_chain`)."""
    return step_chain(neutrals, CF2_STEP, "F")


def _row_entry(reading: Reading) -> dict:
    entry: dict[str, Any] = {"formula": reading.formula}
    if reading.evidence is not None:
        entry["evidence"] = round(float(reading.evidence), 4)
    if reading.setters:
        entry["setters"] = list(reading.setters)
    if reading.row:
        entry["row"] = reading.row
    return entry


def file_families(readings: Sequence[Reading], *, listed: int = 20) -> dict[str, dict]:
    """The families a file's committed readings open, each with its evidence.

    :param readings: The file's committed monoisotopic readings.
    :param listed: How many rows a record names of each kind.
    :return: Per family element: ``name``; ``rows``, how many readings carry
        it, and ``formulas``, the first of them; ``assigned``, the readings
        that count as Assigned with their evidence (``assigned_total`` all);
        ``lines``, the readings whose own diagnostic line the file committed,
        with the line; for fluorine ``chain``, the longest CF2 chain of
        Assigned fluorine neutrals; and ``evidence``: ``assigned``, ``line``,
        ``chain`` or None, what holds the family open in the file.
    """
    out: dict[str, dict] = {}
    for element, name in FAMILIES.items():
        carrying = []
        for reading in readings:
            counts = counts_of(reading.formula)
            if counts and counts.get(element, 0) > 0:
                carrying.append(reading)
        if not carrying:
            continue
        assigned = [reading for reading in carrying if is_assigned(reading)]
        record: dict[str, Any] = {
            "name": name,
            "rows": len(carrying),
            "formulas": sorted({reading.formula for reading in carrying})[:listed],
            "assigned": [_row_entry(reading) for reading in assigned[:listed]],
            "assigned_total": len(assigned),
        }
        evidence = None
        if element == "F":
            chain = cf2_chain(reading.formula for reading in assigned)
            record["chain"] = chain
            if len(chain) >= FAMILY_F_CHAIN_MIN:
                evidence = "chain"
        else:
            lines = []
            for reading in carrying:
                if channel_adds(reading.channel).get(element, 0) > 0:
                    continue  # the channel's own atom: its line is the adduct's
                own = sorted(reading.lines & set(DIAGNOSTIC_LINES.get(element, ())))
                if own:
                    lines.append({**_row_entry(reading), "lines": own})
            record["lines"] = lines[:listed]
            if assigned:
                evidence = "assigned"
            elif lines:
                evidence = "line"
        record["evidence"] = evidence
        out[element] = record
    return out


def level_families(
    files: Mapping[str, Mapping[str, dict]],
    *,
    reagent_family: str | None = None,
) -> dict[str, Any]:
    """The families of a run, from its files' (:func:`file_families`).

    :param files: Each file's families, by file.
    :param reagent_family: The reagent's own halogen, always open.
    :return: ``open``, the families at least :data:`FAMILY_MIN_FILES` files
        hold evidence for (every one of a one-file source's), the reagent's
        first; ``unevidenced``, those enough files opened and too few hold
        evidence for; ``dropped``, those fewer files opened; ``shadow``, every
        family enough files opened; and per family the files that opened it
        and those that hold evidence, by file.
    """
    need = min(FAMILY_MIN_FILES, max(1, len(files)))
    opened: dict[str, list[str]] = {}
    evidenced: dict[str, list[str]] = {}
    for file_id in sorted(files):
        for element, record in (files[file_id] or {}).items():
            opened.setdefault(element, []).append(file_id)
            if record.get("evidence"):
                evidenced.setdefault(element, []).append(file_id)
    order = [element for element in FAMILIES if element in opened]
    open_ = [element for element in order if len(evidenced.get(element, ())) >= need]
    if reagent_family in FAMILIES and reagent_family not in open_:
        open_.insert(0, reagent_family)
    shadow = [element for element in order if len(opened[element]) >= need]
    if reagent_family in FAMILIES and reagent_family not in shadow:
        shadow.insert(0, reagent_family)
    return {
        "min_files": need,
        "open": open_,
        "unevidenced": [e for e in shadow if e not in open_],
        "dropped": [e for e in order if len(opened[e]) < need and e not in open_],
        "shadow": shadow,
        "files": {
            element: {
                "opened": opened[element],
                "evidenced": evidenced.get(element, []),
            }
            for element in order
        },
    }


# --- The probes -----------------------------------------------------------------------


@dataclass(frozen=True)
class Probe:
    """One ion a probe found in its window.

    :param formula: Its neutral.
    :param mechanism: The channel it was read through.
    :param ion: Its ion formula, with its charge.
    :param ppm: The measured m/z's error from it.
    :param counts: The neutral's element counts.
    """

    formula: str
    mechanism: str
    ion: str
    ppm: float
    counts: Mapping[str, int]

    @property
    def key(self) -> tuple[str, str] | None:
        """Its ion's identity (``utils.ion_identity``)."""
        return ion_identity(self.ion)


def _mass_of(counts: Mapping[str, int]) -> float | None:
    """A neutral's monoisotopic mass; None where nobody can mass it."""
    try:
        return composition_mass(parse_composition(to_hill_order(counts)))
    except Exception:  # noqa: BLE001 - a neutral nobody can mass has no ion
        return None


def _ion_of(
    counts: Mapping[str, int], mechanism: Any, mass: float | None = None
) -> tuple[str, float] | None:
    """An ion's formula and m/z for a neutral through a mechanism."""
    ion = ion_counts(counts, mechanism)
    if not ion or any(count < 0 for count in ion.values()):
        return None
    mass = _mass_of(counts) if mass is None else mass
    if mass is None:
        return None
    return to_hill_order(ion) + mechanism.charge_signs, mechanism.ion_mz(mass)


@dataclass(frozen=True)
class CuratedIons:
    """The curated formulas' ions over a run's channels, by m/z."""

    mzs: tuple[float, ...]
    entries: tuple[tuple[str, str, str, dict], ...]

    @classmethod
    def of(cls, formulas: Iterable[str], channels: Iterable[str]) -> CuratedIons:
        """Every curated formula's ion through every channel."""
        mechanisms = []
        for notation in dict.fromkeys(channels):
            try:
                mechanisms.append((notation, parse_ionization(str(notation))))
            except Exception:  # noqa: BLE001 - an unread channel reads nothing
                continue
        found = []
        for formula in sorted(set(formulas)):
            counts = counts_of(formula)
            mass = None if not counts else _mass_of(counts)
            if mass is None:
                continue
            for notation, mechanism in mechanisms:
                ion = _ion_of(counts, mechanism, mass)
                if ion is not None:
                    found.append((ion[1], (formula, notation, ion[0], counts)))
        found.sort(key=lambda item: item[0])
        return cls(
            mzs=tuple(mz for mz, _ in found),
            entries=tuple(entry for _, entry in found),
        )

    def within(self, mz: float, low_ppm: float, high_ppm: float) -> list[Probe]:
        """The curated ions whose error at ``mz`` lies in the window."""
        lightest = mz / (1.0 + high_ppm * 1e-6)
        heaviest = mz / (1.0 + low_ppm * 1e-6)
        first = bisect.bisect_left(self.mzs, lightest - 1e-9)
        last = bisect.bisect_right(self.mzs, heaviest + 1e-9)
        out = []
        for index in range(first, last):
            formula, notation, ion, counts = self.entries[index]
            ion_mz = self.mzs[index]
            out.append(
                Probe(formula, notation, ion, (mz - ion_mz) / ion_mz * 1e6, counts)
            )
        return out


def _read(
    results: Iterable[dict], target: float, mz: float, low_ppm: float, high_ppm: float
) -> list[Probe]:
    """The finder's readings of a target as probes of a measured m/z, those
    whose error from it lies in the window."""
    found = []
    for result in results:
        error = float(result.get("composition_error_ppm") or 0.0)
        ion_mz = target / (1.0 + error * 1e-6)
        ppm = (mz - ion_mz) / ion_mz * 1e6
        if not low_ppm - 1e-6 <= ppm <= high_ppm + 1e-6:
            continue
        counts = counts_of(result.get("formula"))
        if not counts or not result.get("ion"):
            continue
        found.append(
            Probe(
                to_hill_order(counts),
                str(result.get("ionization_mechanism") or ""),
                str(result["ion"]),
                ppm,
                counts,
            )
        )
    return found


def probe_many(
    windows: Sequence[tuple[float, float, float]],
    channels: Sequence[str],
    element_ranges: str | Sequence[str],
    *,
    curated: CuratedIons | None = None,
    max_rows: int = PROBE_MAX_ROWS,
) -> list[tuple[list[Probe], bool]]:
    """Every ion of an element box, and every curated ion, whose error at a
    measured m/z lies in a window, for many m/z at once.

    One channel at a time, over grids shared by the targets of a band
    (``search_grids.grids_for_targets``), as ``degeneracy`` walks a box: the
    targets are each centred on their window, and searched as wide as the
    widest window, then judged against their own exactly.

    :param windows: Per probe, the measured m/z and the window's low and high
        ends, as errors (measured - ion) / ion in ppm.
    :param channels: The channels a reading may come through.
    :param element_ranges: The boxes the search enumerates, each alone
        (:func:`boxes_of`); an ion two boxes hold is found once.
    :param curated: The curated ions, found by mass whatever their elements.
    :param max_rows: The most readings asked per channel, box and probe.
    :return: Per probe, in the order given: the ions found, and whether a
        channel filled ``max_rows`` there (the list is then a lower bound).
    """
    boxes = [element_ranges] if isinstance(element_ranges, str) else element_ranges
    out: list[tuple[list[Probe], bool]] = [([], False) for _ in windows]
    for box in dict.fromkeys(boxes):
        for index, (found, censored) in enumerate(
            _probe_box(windows, channels, box, max_rows)
        ):
            seen = {(p.formula, p.mechanism) for p in out[index][0]}
            out[index][0].extend(
                p for p in found if (p.formula, p.mechanism) not in seen
            )
            out[index] = (out[index][0], out[index][1] or censored)
    if curated is not None:
        asked = [channel for channel in dict.fromkeys(channels) if channel]
        for index, (mz, low, high) in enumerate(windows):
            if mz and mz > 0:
                seen = {(p.formula, p.mechanism) for p in out[index][0]}
                out[index][0].extend(
                    entry
                    for entry in curated.within(mz, low, high)
                    if entry.mechanism in asked
                    and (entry.formula, entry.mechanism) not in seen
                )
    return out


def _probe_box(
    windows: Sequence[tuple[float, float, float]],
    channels: Sequence[str],
    element_ranges: str,
    max_rows: int,
) -> list[tuple[list[Probe], bool]]:
    """:func:`probe_many` over one box, the curated ions aside."""
    out: list[tuple[list[Probe], bool]] = [([], False) for _ in windows]
    channels = [channel for channel in dict.fromkeys(channels) if channel]
    asked = [
        (index, float(mz), float(low), float(high))
        for index, (mz, low, high) in enumerate(windows)
        if mz and mz > 0 and high >= low
    ]
    if channels and element_ranges and asked:
        half = max((high - low) / 2.0 for _, _, low, high in asked) + PROBE_PAD_PPM
        asked.sort(key=lambda item: item[1] / (1.0 + (item[2] + item[3]) * 5e-7))
        targets = np.asarray(
            [mz / (1.0 + (low + high) * 5e-7) for _, mz, low, high in asked]
        )
        for channel in channels:
            try:
                mechanism = parse_ionization(channel)
            except Exception:  # noqa: BLE001 - an unread channel reads nothing
                continue
            config = CompositionSearchConfig(
                ionizations=channel,
                element_count_ranges=element_ranges,
                mass_range_ppm=half,
                max_result_rows=max_rows,
            )
            try:
                grids = list(grids_for_targets(targets, config, [mechanism]))
            except Exception:  # noqa: BLE001 - a box nobody can grid is asked per target
                grids = [(target, None) for target in targets]
            for (index, mz, low, high), (target, grid) in zip(asked, grids):
                try:
                    results = find_compositions(float(target), config, grid=grid)
                except Exception:  # noqa: BLE001 - a target nobody can search finds nothing
                    results = []
                found, censored = out[index]
                found.extend(_read(results, float(target), mz, low, high))
                out[index] = (found, censored or len(results) >= max_rows)
    return out


def probe(
    mz: float,
    low_ppm: float,
    high_ppm: float,
    channels: Sequence[str],
    element_ranges: str | Sequence[str],
    *,
    curated: CuratedIons | None = None,
    max_rows: int = PROBE_MAX_ROWS,
) -> tuple[list[Probe], bool]:
    """One probe (:func:`probe_many`): every ion of an element box, and every
    curated ion, whose error at a measured m/z lies in a window."""
    return probe_many(
        [(mz, low_ppm, high_ppm)],
        channels,
        element_ranges,
        curated=curated,
        max_rows=max_rows,
    )[0]
