"""A pair's CH2 and CF2 homologue chains, their anchors and the series test.

Peaky's level scale reads two facts off the company a committed pair keeps on
its own adduct (contract ``v0.11.0b1``; ``docs/dev/assignment_levels.md``,
"The fact map", MAS-1705):

- **The series exclusion** (§5.4), step 1: where the pair sits in an
  *anchored* CH2 or CF2 chain, a competitor of the pair is excluded when the
  competitor shifted by the same k units is a committed ion at none of the
  anchors' spacings.
- **The name hold** (level option ``series_name_hold``, §7.0): a member of a
  CH2 chain of :data:`NAME_HOLD_MIN_MEMBERS` members or more, the pair
  included, takes no 3c from one named compound, anchored or not.

This module records what both read, with no verdict, and is pure. The rule is
read from the contract and its code (peaky's ``levels/routes.py``,
``homologue_facts`` and ``series_exclusions``), which the contract names as
the rule where the two differ:

- **A chain** (:func:`chains_of`) is the contiguous run of committed pairs on
  the pair's adduct whose neutrals are the pair's ± k units, k = 1, 2, ...
  each way until a position holds no committed pair. An ion-only channel
  (:data:`route_fact.ION_ONLY`) has no chain.
- **An anchor** is a chain member seen through two of the reagent's own
  routes ("two routes", the route fact's tag, MAS-1704) whose pooled m/z sits
  k units from the pair's within the run's tolerance: :data:`TOLERANCE_SIGMAS`
  times the run window's sigma, times sqrt(2) for the two masses. A chain with
  :data:`MIN_ANCHORS` anchors or more is *anchored*. The contract counts
  another source's partner as a route too (§10.3), where a run names one;
  Mascope's runs name none, so no member is anchored by one here. A ladder is
  what an anchored chain makes of its pair; it anchors no other member.
- **The pair's best unit**: the one with the most anchors, then the most
  members seen through two routes at any spacing, then the longest chain,
  then CH2 before CF2. The exclusion reads that unit alone.
- **The series test** (:func:`series_test`) of a competitor: its ion shifted
  by each anchor's k units, looked up among the committed ions. Excluded where
  the pair's best chain is anchored and no anchor's shift is a committed ion.
  An isotope-line competitor, and one with no ion, is never tested.

What it leaves to the level (MAS-1634): which pairs are rejected (a chain runs
over the non-rejected pairs), which anchors its internal pass reads as
route-anchored (a member at 5a, say, anchors nothing there), and the fixed
point the exclusion and the ladder iterate to (at most 20 passes). So the
anchors here are every member the pass could read as one, and each tested
competitor records every k of each anchored chain at which its shift is
committed, so the pass can read the test again on any narrower set of
anchors without this module.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional, Sequence

from mascope_tools.composition.route_fact import (
    ION_ONLY,
    counts_key,
    counts_of,
    shifted,
)
from mascope_tools.composition.utils import (
    composition_mass,
    ion_identity,
    parse_composition,
)


#: The homologue units the scale reads, in the order a tie between them falls:
#: methylene and difluoromethylene (peaky's ``LADDER_UNITS``).
UNITS: dict[str, dict[str, int]] = {
    "CH2": {"C": 1, "H": 2},
    "CF2": {"C": 1, "F": 2},
}

#: Each unit's monoisotopic mass in Da.
UNIT_MASS: dict[str, float] = {
    name: composition_mass(parse_composition(name)) for name in UNITS
}

#: The anchors a chain needs to be anchored (peaky's ``HOMO_MIN_ANCHORS``).
MIN_ANCHORS = 2

#: The spacing tolerance in run-window sigmas: the window's own half-width
#: (the contract's ``tol_ppm``, K_SIGMA x the run window's sigma).
TOLERANCE_SIGMAS = 3.0

#: The members, the pair included, a CH2 chain needs for the name hold
#: (peaky's ``SERIES_HOLD_MIN_MEMBERS``). Read by the level, not here.
NAME_HOLD_MIN_MEMBERS = 4

#: How a member anchors a chain: seen through two routes (MAS-1704).
ANCHOR_TWO_ROUTES = "two_routes"

#: Why a competitor is not tested.
UNTESTED_ISOTOPE_LINE = "isotope_line"
UNTESTED_NO_ION = "no_ion"

Key = tuple


@dataclass(frozen=True)
class Pair:
    """A committed pair a chain may hold.

    :ivar pair_id: The row it is (a batch peak).
    :ivar formula: Its neutral formula.
    :ivar adduct: Its mechanism's notation.
    :ivar mz: Its pooled m/z; None where it has none.
    :ivar two_routes: Whether it is seen through two of the reagent's own
        routes (the route fact's tag).
    """

    pair_id: str
    formula: str
    adduct: str
    mz: Optional[float] = None
    two_routes: bool = False


@dataclass(frozen=True)
class Member:
    """One member of a pair's chain.

    :ivar k: Its place, in units from the pair: +1 is one unit up.
    :ivar pair: It.
    :ivar spacing_ok: Whether its pooled m/z sits k units from the pair's
        within the tolerance; False where either has none or no tolerance is
        known.
    """

    k: int
    pair: Pair
    spacing_ok: bool

    @property
    def anchor_by(self) -> Optional[str]:
        """What anchors the chain at it: :data:`ANCHOR_TWO_ROUTES`, or None."""
        return ANCHOR_TWO_ROUTES if self.pair.two_routes and self.spacing_ok else None

    def to_json(self) -> dict:
        return {
            "k": self.k,
            "pair_id": self.pair.pair_id,
            "formula": self.pair.formula,
            "two_routes": self.pair.two_routes,
            "spacing_ok": self.spacing_ok,
            "anchor_by": self.anchor_by,
        }


@dataclass(frozen=True)
class Chain:
    """A pair's chain of one unit.

    :ivar unit: The unit's name (:data:`UNITS`).
    :ivar members: Its other members, by k.
    """

    unit: str
    members: tuple[Member, ...]

    @property
    def size(self) -> int:
        """Its members, the pair included."""
        return len(self.members) + 1

    @property
    def anchors(self) -> tuple[Member, ...]:
        return tuple(member for member in self.members if member.anchor_by)

    @property
    def anchored(self) -> bool:
        return len(self.anchors) >= MIN_ANCHORS

    def rank(self) -> tuple:
        """How it ranks for the pair's best unit, higher first: anchors, then
        members seen through two routes at any spacing, then members."""
        return (
            len(self.anchors),
            sum(1 for member in self.members if member.pair.two_routes),
            len(self.members),
            -list(UNITS).index(self.unit),
        )

    def to_json(self) -> dict:
        return {
            "unit": self.unit,
            "size": self.size,
            "anchored": self.anchored,
            "anchors": [member.k for member in self.anchors],
            "members": [member.to_json() for member in self.members],
        }


@dataclass(frozen=True)
class PairChains:
    """A pair's chains: one per unit that has a member.

    :ivar chains: By unit, in :data:`UNITS` order.
    """

    chains: tuple[Chain, ...] = ()

    @property
    def best(self) -> Optional[Chain]:
        """The chain the exclusion reads; None where the pair has none."""
        return max(self.chains, key=Chain.rank) if self.chains else None

    @property
    def anchored(self) -> bool:
        return self.best is not None and self.best.anchored

    def size_of(self, unit: str) -> int:
        """The pair's chain of ``unit``, the pair included: 1 for none."""
        return next((chain.size for chain in self.chains if chain.unit == unit), 1)

    def to_json(self) -> dict:
        best = self.best
        return {
            "best_unit": None if best is None else best.unit,
            "anchored": self.anchored,
            "ch2_size": self.size_of("CH2"),
            "cf2_size": self.size_of("CF2"),
            "chains": [chain.to_json() for chain in self.chains],
        }


@dataclass(frozen=True)
class SeriesTest:
    """The series test of one competitor of a pair.

    :ivar ion: The competitor's ion, as its record names it.
    :ivar untested: Why it is not tested (:data:`UNTESTED_ISOTOPE_LINE`,
        :data:`UNTESTED_NO_ION`); None where it is.
    :ivar unit: The pair's best unit; None where the pair has no chain.
    :ivar anchors: That chain's anchors' k.
    :ivar excluded: Whether the test excludes it: that chain is anchored and
        the competitor's shift is a committed ion at none of its anchors' k.
    :ivar committed_at: Per anchored chain's unit, each k of that chain's
        members at which the competitor's shift is a committed ion, with that
        ion: what a narrower set of anchors reads the test again from.
    """

    ion: str
    untested: Optional[str] = None
    unit: Optional[str] = None
    anchors: tuple[int, ...] = ()
    excluded: bool = False
    committed_at: Mapping[str, tuple[tuple[int, str], ...]] = field(
        default_factory=dict
    )

    def to_json(self) -> dict:
        if self.untested is not None:
            return {"ion": self.ion, "tested": False, "why": self.untested}
        return {
            "ion": self.ion,
            "tested": True,
            "unit": self.unit,
            "anchors": list(self.anchors),
            "excluded": self.excluded,
            "committed_at": {
                unit: [{"k": k, "ion": ion} for k, ion in found]
                for unit, found in self.committed_at.items()
            },
        }


def tolerance_ppm(sigma_ppm: Optional[float]) -> Optional[float]:
    """The spacing tolerance a run window of ``sigma_ppm`` gives, in ppm
    before the sqrt(2); None where there is no window."""
    if sigma_ppm is None or not math.isfinite(sigma_ppm) or sigma_ppm <= 0:
        return None
    return TOLERANCE_SIGMAS * float(sigma_ppm)


def spacing_ok(
    mz: Optional[float],
    other_mz: Optional[float],
    k: int,
    unit: str,
    tol_ppm: Optional[float],
) -> bool:
    """Whether ``other_mz`` sits ``k`` units of ``unit`` from ``mz`` within
    ``tol_ppm`` x sqrt(2) of the larger m/z."""
    if mz is None or other_mz is None or tol_ppm is None:
        return False
    if not (math.isfinite(mz) and math.isfinite(other_mz)):
        return False
    tolerance = tol_ppm * math.sqrt(2.0) * 1e-6 * max(mz, other_mz)
    return abs((other_mz - mz) - k * UNIT_MASS[unit]) <= tolerance


def _by_adduct(pairs: Iterable[Pair]) -> dict[str, dict[Key, Pair]]:
    found: dict[str, dict[Key, Pair]] = {}
    for pair in pairs:
        key = counts_key(counts_of(pair.formula))
        if key is None:
            continue
        found.setdefault(pair.adduct, {}).setdefault(key, pair)
    return found


def chains_of(
    pairs: Sequence[Pair], *, tol_ppm: Optional[float]
) -> dict[str, PairChains]:
    """Every pair's chains among ``pairs``.

    :param pairs: The committed pairs of one source (a batch's ionization
        mode): every one is a member another's chain may hold.
    :param tol_ppm: The spacing tolerance (:func:`tolerance_ppm`); None
        where the run has no window, so no member's spacing is known.
    :return: Pair id -> its chains; a pair with no chain of either unit, or
        on an ion-only channel, or without a readable formula, holds none.
    """
    by_adduct = _by_adduct(pairs)
    out: dict[str, PairChains] = {}
    for pair in pairs:
        counts = counts_of(pair.formula)
        if counts is None or pair.adduct in ION_ONLY:
            continue
        found = by_adduct.get(pair.adduct, {})
        chains = []
        for unit, delta in UNITS.items():
            members = []
            for sign in (1, -1):
                k = 1
                while True:
                    other = found.get(counts_key(shifted(counts, delta, sign * k)))
                    if other is None:
                        break
                    members.append(
                        Member(
                            sign * k,
                            other,
                            spacing_ok(pair.mz, other.mz, sign * k, unit, tol_ppm),
                        )
                    )
                    k += 1
            if members:
                members.sort(key=lambda member: member.k)
                chains.append(Chain(unit, tuple(members)))
        if chains:
            out[pair.pair_id] = PairChains(tuple(chains))
    return out


def committed_ions(ions: Iterable[Optional[str]]) -> dict[Key, str]:
    """The committed ions of a source, by their key (:func:`ion_key`), each
    as first named."""
    found: dict[Key, str] = {}
    for ion in ions:
        key = ion_key(ion)
        if key is not None:
            found.setdefault(key, str(ion))
    return found


def ion_key(ion: Optional[str]) -> Optional[Key]:
    """An ion's counts and charge; None for no ion, or a text with no
    charge (a neutral, an isotope line's name)."""
    identity = ion_identity(ion)
    if identity is None or not identity[1]:
        return None
    key = counts_key(counts_of(identity[0]))
    return None if key is None else (key, identity[1])


def _shifted_ion(key: Key, delta: Mapping[str, int], k: int) -> Optional[Key]:
    counts, charge = key
    moved = shifted(dict(counts), delta, k)
    return None if moved is None else (counts_key(moved), charge)


def series_test(
    ion: str,
    chains: Optional[PairChains],
    committed: Mapping[Key, str],
    *,
    isotope_line: bool = False,
) -> SeriesTest:
    """The series test of one competitor of a pair.

    :param ion: The competitor's ion, with its charge (``C6H9O4-``).
    :param chains: The pair's chains (:func:`chains_of`); None for none.
    :param committed: The source's committed ions (:func:`committed_ions`).
    :param isotope_line: Whether the competitor is another reading's isotope
        line, which is never tested.
    """
    if isotope_line:
        return SeriesTest(ion, untested=UNTESTED_ISOTOPE_LINE)
    key = ion_key(ion)
    if key is None:
        return SeriesTest(ion, untested=UNTESTED_NO_ION)
    best = None if chains is None else chains.best
    if best is None:
        return SeriesTest(ion)
    committed_at: dict[str, tuple[tuple[int, str], ...]] = {}
    for chain in chains.chains:
        if not chain.anchored:
            continue
        hits = []
        for member in chain.members:
            moved = _shifted_ion(key, UNITS[chain.unit], member.k)
            if moved is not None and moved in committed:
                hits.append((member.k, committed[moved]))
        committed_at[chain.unit] = tuple(hits)
    anchors = tuple(member.k for member in best.anchors)
    held = {k for k, _ in committed_at.get(best.unit, ())}
    return SeriesTest(
        ion,
        unit=best.unit,
        anchors=anchors,
        excluded=best.anchored and not (held & set(anchors)),
        committed_at=committed_at,
    )


__all__ = [
    "ANCHOR_TWO_ROUTES",
    "MIN_ANCHORS",
    "NAME_HOLD_MIN_MEMBERS",
    "TOLERANCE_SIGMAS",
    "UNITS",
    "UNIT_MASS",
    "UNTESTED_ISOTOPE_LINE",
    "UNTESTED_NO_ION",
    "Chain",
    "Member",
    "Pair",
    "PairChains",
    "SeriesTest",
    "chains_of",
    "committed_ions",
    "ion_key",
    "series_test",
    "spacing_ok",
    "tolerance_ppm",
]
