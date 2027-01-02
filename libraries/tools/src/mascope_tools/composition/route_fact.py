"""The route fact: a neutral's two routes co-varying above the run's own bar.

A reagent-ionization source sees one neutral through more than one route: an
acid deprotonated as ``[M-H]-`` and clustered with the reagent as
``[M+NO3]-`` or ``[M+Br]-``, a ketone protonated and clustered with urea.
Where both route ions are one molecule, their heights rise and fall together
across a batch. The reference engine's level scale reads that as a positive
fact of the split (peaky's contract at ``v0.11.0b1``, §1.3 and §8,
``levels/routes.py`` and ``levels/source.py``): a pinned pair whose two routes
co-vary above the run's own bar may read 4a. The fact pins no split and
excludes no rival. This module records it as the contract defines it, for the
identification level to read (``docs/dev/assignment_levels.md``, "The fact map").

It is not the co-variation reading of step 4.2
(:mod:`mascope_tools.composition.coherence`), which is display-only and stays
as it is. The two differ on purpose:

=========================  ==========================  =========================
                           co-variation (4.2)          the route fact
=========================  ==========================  =========================
trace                      every member's height       a member's height where
                                                       its sample commits the
                                                       reading
normalised                 by the reagent signal       no
common mode                median over traces present  median over every
                           in half the spectra         committed M0 there
fewest shared spectra      10                          20
bar                        r 0.6, fixed                the run's own, below
=========================  ==========================  =========================

The common trend
----------------

In ambient air nearly every trace follows the same diel and dilution trend, so
two unrelated compounds correlate. :func:`common_trend_residuals` takes every
committed M0 trace of a partition, in natural log, and removes from each
spectrum the median log height over the traces that spectrum holds. Pearson's
r of two residual traces over the spectra both hold (:func:`route_r`) is then
the route r, read only over :data:`ROUTE_FACT_MIN_SPECTRA` spectra or more.

The run's bar
-------------

The run calibrates its own bar (:func:`calibrate`) on its CHO neutrals seen on
the base route (``[M-H]-``). For each one it reads two kinds of r against the
cluster route:

- **own**: the same neutral's cluster;
- **decoys**: each **formula neighbour's** cluster, the neutral plus or minus
  CH2, O, H2, C2H4, CO, H2O or O2, or plus CH2O (:data:`NEIGHBOUR_DELTAS`, the
  null of peaky's route base rate).

At each r on :data:`ROUTE_FACT_GRID` (0.50 to 0.95), the own share is the share
of the CHO neutrals whose own cluster co-varies at that r or above, and the
null is the median over the deltas of the share whose neighbour's cluster
does. The bar is the lowest r at which at least :data:`ROUTE_FACT_MIN_OWN`
neutrals' own clusters co-vary and the own share is at least
:data:`ROUTE_FACT_LR` times the null. A null of zero with own neutrals passes
(an unbounded ratio). A run with no bar gives no route fact.

Which pairs
-----------

- **A negative run** (any instrument) whose reagent clusters as ``[M+NO3]-`` or
  ``[M+Br]-`` calibrates ``[M-H]-`` against that cluster. A labelled-nitrate
  profile clusters as ``[M+^NO3]-`` and reads none, nor does another reagent's
  cluster (``[M+I]-``, say): their pairs are recorded uncalibrated, for their
  routes and "two routes".
- **A positive Orbitrap run** calibrates every pair of traced positive adducts
  of distinct route classes both ways and takes the lower bar. A pair that
  calibrates neither way gives no fact.
- **A positive TOF run** reads none.

A row has the fact when its other route ion is traced, the two co-vary at the
bar or above, and no exclusion applies (:class:`Exclusion`):

- an N or Br neutral on a negative run, an N neutral on a positive one: its
  ``[M-H]-`` is also ``(M-HNO3).NO3-`` or ``(M-HBr).Br-``, its ``[M+H]+`` also
  ``(M-NH3).NH4+``;
- on a negative run, a neutral whose formate alias ``X - CH2O2`` is committed in
  the run: that alias's ``[M+HCOO]-`` would explain both route ions. Peaky also
  asks that the alias be a plausible neutral of its level space; a committed
  neutral is one the run already read as plausible, and Mascope has no level
  space yet (MAS-1698);
- on a positive run, either route ion's ion formula is another committed
  neutral's ion;
- a labelled-nitrate profile, a negative run's other cluster, a positive TOF.

"Two routes"
------------

The same neutral seen through two of the reagent's own routes (no side channel,
:data:`SIDE_CHANNELS`) in the same file, in at least :data:`ROUTE_COFILES` files
(one on a one-file batch), is a tag, not a fact: it anchors the series
exclusion (§5.4, MAS-1705). Each route the record reads carries the files its
two ions are committed in together.

Pure: traces in, readings out. The batch's records are
``mascope_backend``'s ``peak_assignments/route_facts.py``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Hashable, Iterable, Mapping, Optional, Sequence

import numpy as np

from mascope_tools.composition.utils import parse_composition


#: The r the bar is looked for at, lowest first: 0.50 to 0.95 in steps of 0.05
#: (peaky's ``ROUTE_FACT_GRID``).
ROUTE_FACT_GRID: tuple[float, ...] = tuple(
    round(0.5 + 0.05 * step, 2) for step in range(10)
)

#: How many times as often a neutral's own cluster must co-vary as a formula
#: neighbour's, at the bar (``ROUTE_FACT_LR``).
ROUTE_FACT_LR = 10.0

#: The fewest CHO neutrals whose own cluster co-varies at the bar
#: (``ROUTE_FACT_MIN_OWN``).
ROUTE_FACT_MIN_OWN = 5

#: The fewest spectra both route ions must hold for their r to be read
#: (``ROUTE_FACT_NMIN``).
ROUTE_FACT_MIN_SPECTRA = 20

#: The files "two routes" needs both route ions committed in together
#: (``ROUTE_COFILES``); one on a one-file batch.
ROUTE_COFILES = 2

#: The formula neighbours a run's bar reads as decoys: the neutral plus each
#: delta (peaky's ``BR_DELTAS``, the null of its route base rate).
NEIGHBOUR_DELTAS: dict[str, dict[str, int]] = {
    "+CH2": {"C": 1, "H": 2},
    "-CH2": {"C": -1, "H": -2},
    "+O": {"O": 1},
    "-O": {"O": -1},
    "+H2": {"H": 2},
    "-H2": {"H": -2},
    "+C2H4": {"C": 2, "H": 4},
    "-C2H4": {"C": -2, "H": -4},
    "+CO": {"C": 1, "O": 1},
    "-CO": {"C": -1, "O": -1},
    "+H2O": {"H": 2, "O": 1},
    "-H2O": {"H": -2, "O": -1},
    "+O2": {"O": 2},
    "-O2": {"O": -2},
    "+CH2O": {"C": 1, "H": 2, "O": 1},
}

#: The base route of a negative run.
DEPROTONATION = "[M-H]-"

#: The reagent clusters a negative run's route fact reads against
#: :data:`DEPROTONATION` (peaky reads the profile's detection adduct).
NEGATIVE_CLUSTERS = ("[M+NO3]-", "[M+Br]-")

#: The labelled reagent's cluster: a profile that clusters so reads no route
#: fact.
LABELLED_CLUSTER = "[M+^NO3]-"

#: The formate alias: ``X - CH2O2`` through ``[M+HCOO]-`` is ``X`` through
#: ``[M-H]-`` and, with HNO3 more, through ``[M+NO3]-`` too.
FORMATE_UNIT: dict[str, int] = {"C": 1, "H": 2, "O": 2}

#: A channel whose ion is the neutral's ion only, never a route.
ION_ONLY = frozenset({"[M]-."})

#: The elements whose neutral reads no route fact, by polarity: a twin of the
#: same ion explains both routes.
TWIN_ELEMENTS: dict[str, frozenset[str]] = {
    "-": frozenset({"N", "Br"}),
    "+": frozenset({"N"}),
}

#: Route classes of the notations that share one; any other notation is a
#: class of its own (peaky's ``ROUTE_CLASS``, in Mascope's notations).
ROUTE_CLASS: dict[str, str] = {
    "[M-H]-": "deprotonation",
    "[M+NO3]-": "nitrate cluster",
    "[M+^NO3]-": "nitrate cluster",
    "[M+Br]-": "bromide cluster",
    "[M+HBr+Br]-": "bromide cluster",
    "[M+Cl]-": "chloride cluster",
    "[M+CO3]-": "carbonate",
    "[M+H]+": "protonation",
    "[M+CH4N2O+H]+": "urea cluster",
    "[M+NH4]+": "ammonium",
    "[M+^NH4]+": "ammonium",
    "[M+Na]+": "sodium",
}

#: The side channels, never one of the reagent's own routes (the contract's
#: locked channels, §6.1): "two routes" reads none of them.
SIDE_CHANNELS = frozenset(
    {
        "[M+HCOO]-",
        "[M+CH3COO]-",
        "[M+CO3]-",
        "[M+O2]-",
        "[M+O3]-",
        "[M+Cl]-",
        "[M+NH4]+",
        "[M+^NH4]+",
        "[M+Na]+",
        "[M+K]+",
    }
)

#: Why a route r is not read.
REASON_ABSENT = "absent"
REASON_FEW_SPECTRA = "few_spectra"
REASON_FLAT = "flat"

#: Why a run has no bar.
REASON_NO_CHO_NEUTRALS = "no_cho_neutrals"
REASON_NO_BAR = "no_bar"

#: Why a partition reads no route fact at all.
REASON_NO_ROUTE_CLUSTER = "no_route_cluster"
REASON_UNCALIBRATED_CLUSTER = "uncalibrated_cluster"
REASON_LABELLED_PROFILE = "labelled_profile"
REASON_POSITIVE_TOF = "positive_tof"
REASON_POSITIVE_NOT_ORBITRAP = "positive_not_orbitrap"
REASON_NO_POLARITY = "no_polarity"

#: The exclusions a row's route fact can meet.
EXCLUDED_TWIN = "twin_element"
EXCLUDED_FORMATE_ALIAS = "formate_alias"
EXCLUDED_SHARED_ION = "shared_ion"
EXCLUDED_LABELLED = REASON_LABELLED_PROFILE
EXCLUDED_UNCALIBRATED_CLUSTER = REASON_UNCALIBRATED_CLUSTER
EXCLUDED_POSITIVE_TOF = REASON_POSITIVE_TOF
EXCLUDED_NOT_ORBITRAP = REASON_POSITIVE_NOT_ORBITRAP

#: The instrument types (``mascope_backend``'s ``instrument_type_of``).
ORBITRAP = "orbi"
TOF = "tof"

Counts = tuple[tuple[str, int], ...]
#: A trace: a neutral (its formula identity) through an adduct notation.
Key = tuple[str, str]


# --- formulas -----------------------------------------------------------------


_BASE = re.compile(r"[\^\[\]\d]")


def _base(symbol: str) -> str:
    """The element a symbol counts: ``^N`` and ``N[15]`` count N."""
    return _BASE.sub("", symbol)


def counts_of(formula: Optional[str]) -> Optional[dict[str, int]]:
    """A neutral's element counts, zero counts dropped; None where it does not
    parse or holds nothing."""
    if not formula:
        return None
    try:
        counts = {s: int(n) for s, n in parse_composition(str(formula)).items() if n}
    except Exception:  # noqa: BLE001 - an unreadable formula has no counts
        return None
    return counts or None


def counts_key(counts: Optional[Mapping[str, int]]) -> Optional[Counts]:
    """A hashable key of counts; None for none."""
    return tuple(sorted(counts.items())) if counts else None


def shifted(counts: Mapping[str, int], delta: Mapping[str, int], k: int = 1):
    """``counts + k * delta``; None where a count goes negative or nothing is
    left."""
    out = dict(counts)
    for symbol, n in delta.items():
        out[symbol] = out.get(symbol, 0) + k * n
    if any(n < 0 for n in out.values()):
        return None
    return {s: n for s, n in out.items() if n} or None


def is_cho(counts: Optional[Mapping[str, int]]) -> bool:
    """Whether a neutral holds C, H and O only, unlabelled."""
    return bool(counts) and set(counts) <= {"C", "H", "O"}


def elements_of(counts: Optional[Mapping[str, int]]) -> set[str]:
    """The elements a neutral carries, a label counted as its element."""
    return {_base(symbol) for symbol in counts or {}}


def route_class(adduct: str) -> Optional[str]:
    """The adduct's route class; None for an ion-only channel."""
    if adduct in ION_ONLY:
        return None
    return ROUTE_CLASS.get(adduct, adduct)


def polarity_of(adduct: str) -> Optional[str]:
    """``"+"`` or ``"-"`` by the sign the notation ends in (a radical's dot
    left off); None for neither."""
    sign = adduct.rstrip(".")[-1:] if adduct else ""
    return sign if sign in ("+", "-") else None


# --- the common trend and the route r -----------------------------------------


def common_trend_residuals(
    traces: Mapping[Hashable, Mapping[str, float]],
) -> dict[Hashable, dict[str, float]]:
    """Every trace's natural log height less its spectrum's median log height
    over every trace the spectrum holds (peaky's ``cm_groups``).

    :param traces: Trace key -> spectrum -> height: every committed M0 of the
        partition, a height only where the spectrum commits it. A height that
        is not positive is a gap.
    :return: Trace key -> spectrum -> residual, gaps left out.
    """
    logs: dict[Hashable, dict[str, float]] = {}
    by_spectrum: dict[str, list[float]] = {}
    for key, trace in traces.items():
        held = {}
        for spectrum, height in trace.items():
            if height is None:
                continue
            height = float(height)
            if height > 0 and math.isfinite(height):
                held[spectrum] = math.log(height)
                by_spectrum.setdefault(spectrum, []).append(held[spectrum])
        if held:
            logs[key] = held
    median = {s: float(np.median(values)) for s, values in by_spectrum.items()}
    return {
        key: {s: value - median[s] for s, value in held.items()}
        for key, held in logs.items()
    }


@dataclass(frozen=True)
class RouteR:
    """Two route ions' r beyond the common trend.

    :ivar r: Pearson's r over the spectra both hold; None where it was not
        read.
    :ivar n_spectra: The spectra both hold.
    :ivar reason: Why r was not read (:data:`REASON_ABSENT`,
        :data:`REASON_FEW_SPECTRA`, :data:`REASON_FLAT`); None where it was.
    """

    r: Optional[float]
    n_spectra: int
    reason: Optional[str] = None

    def clears(self, bar: Optional[float]) -> bool:
        """Whether r is read and at the bar or above; never without a bar."""
        return bar is not None and self.r is not None and self.r >= bar

    def to_json(self) -> dict:
        return {
            "r": None if self.r is None else round(self.r, 4),
            "n_spectra": self.n_spectra,
            "r_reason": self.reason,
        }


def route_r(
    residuals: Mapping[Hashable, Mapping[str, float]],
    a: Hashable,
    b: Hashable,
    *,
    min_spectra: int = ROUTE_FACT_MIN_SPECTRA,
) -> RouteR:
    """Two residual traces' r over the spectra both hold (peaky's
    ``covary_cm``).

    :param residuals: :func:`common_trend_residuals`.
    :param a: One trace's key.
    :param b: The other's.
    :param min_spectra: The fewest shared spectra r is read over.
    """
    one, other = residuals.get(a), residuals.get(b)
    if one is None or other is None:
        return RouteR(None, 0, REASON_ABSENT)
    shared = sorted(set(one) & set(other))
    n = len(shared)
    if n < min_spectra:
        return RouteR(None, n, REASON_FEW_SPECTRA)
    x = np.array([one[s] for s in shared], dtype=float)
    y = np.array([other[s] for s in shared], dtype=float)
    if np.std(x) == 0 or np.std(y) == 0:
        return RouteR(None, n, REASON_FLAT)
    return RouteR(float(np.corrcoef(x, y)[0, 1]), n)


# --- the run's bar ------------------------------------------------------------


@dataclass(frozen=True)
class BarRow:
    """The shares at one r of the grid.

    :ivar bar: The r.
    :ivar n_own: The CHO neutrals whose own cluster co-varies at it or above.
    :ivar own_share: Their share of the CHO neutrals.
    :ivar null_median: The median over the deltas of the share whose
        neighbour's cluster does.
    :ivar lr: ``own_share / null_median``; None where the null is zero.
    :ivar unbounded: Whether the null is zero and some own cluster co-varies:
        the ratio is unbounded and passes.
    """

    bar: float
    n_own: int
    own_share: float
    null_median: float
    lr: Optional[float]
    unbounded: bool

    def passes(self, min_own: int, min_lr: float) -> bool:
        return self.n_own >= min_own and (
            self.unbounded or (self.lr is not None and self.lr >= min_lr)
        )

    def to_json(self) -> dict:
        return {
            "bar": self.bar,
            "n_own": self.n_own,
            "own_share": round(self.own_share, 4),
            "null_median": round(self.null_median, 4),
            "lr": None if self.lr is None else round(self.lr, 3),
            "unbounded": self.unbounded,
        }


@dataclass(frozen=True)
class RouteBar:
    """A run's bar for one route pair, read from its base route to its other.

    :ivar base: The route the CHO neutrals are taken on.
    :ivar cluster: The route their own and their neighbours' ions are read on.
    :ivar neutrals: The CHO neutrals on the base, in order.
    :ivar own: Each neutral's r against its own cluster, in that order.
    :ivar decoys: Delta -> the neutrals whose neighbour's cluster is traced,
        each with its r.
    :ivar rows: The shares at each r of the grid.
    :ivar bar: The lowest r that passes; None for none.
    :ivar reason: Why there is no bar (:data:`REASON_NO_CHO_NEUTRALS`,
        :data:`REASON_NO_BAR`); None where there is one.
    """

    base: str
    cluster: str
    neutrals: tuple[str, ...] = ()
    own: tuple[RouteR, ...] = ()
    decoys: Mapping[str, tuple[tuple[str, RouteR], ...]] = field(default_factory=dict)
    rows: tuple[BarRow, ...] = ()
    bar: Optional[float] = None
    reason: Optional[str] = REASON_NO_CHO_NEUTRALS

    @property
    def row(self) -> Optional[BarRow]:
        """The row of the bar; None without one."""
        return next((row for row in self.rows if row.bar == self.bar), None)

    def to_json(self) -> dict:
        """The calibration as a run's record keeps it: the neutrals and the
        decoys it read, the shares at each r, the bar or why there is none."""
        row = self.row
        return {
            "base": self.base,
            "cluster": self.cluster,
            "bar": self.bar,
            "reason": self.reason,
            "lr": None if row is None or row.lr is None else round(row.lr, 3),
            "unbounded": bool(row and row.unbounded),
            "n_neutrals": len(self.neutrals),
            "n_own_read": sum(1 for one in self.own if one.r is not None),
            "neutrals": [
                {"formula": formula, **one.to_json()}
                for formula, one in zip(self.neutrals, self.own)
            ],
            "decoys": {
                delta: [{"formula": formula, **one.to_json()} for formula, one in pairs]
                for delta, pairs in self.decoys.items()
            },
            "rows": [one.to_json() for one in self.rows],
        }

    def summary(self) -> dict:
        """The calibration without the neutrals and decoys, for a row's
        record."""
        row = self.row
        return {
            "base": self.base,
            "cluster": self.cluster,
            "bar": self.bar,
            "reason": self.reason,
            "lr": None if row is None or row.lr is None else round(row.lr, 3),
            "unbounded": bool(row and row.unbounded),
            "n_own": None if row is None else row.n_own,
            "n_neutrals": len(self.neutrals),
        }


def calibrate(
    residuals: Mapping[Key, Mapping[str, float]],
    base: str,
    cluster: str,
    *,
    grid: Sequence[float] = ROUTE_FACT_GRID,
    min_own: int = ROUTE_FACT_MIN_OWN,
    min_lr: float = ROUTE_FACT_LR,
    min_spectra: int = ROUTE_FACT_MIN_SPECTRA,
) -> RouteBar:
    """The run's own bar for ``base`` read against ``cluster`` (peaky's
    ``route_calibration``).

    :param residuals: :func:`common_trend_residuals`, keyed by (neutral
        formula identity, adduct notation).
    :param base: The route the CHO neutrals are taken on.
    :param cluster: The route their own and their neighbours' ions are read on.
    :return: The calibration.
    """
    on_cluster: dict[Counts, Key] = {}
    for key in residuals:
        if key[1] == cluster:
            ck = counts_key(counts_of(key[0]))
            if ck:
                on_cluster[ck] = key
    neutrals = sorted(
        key for key in residuals if key[1] == base and is_cho(counts_of(key[0]))
    )
    if not neutrals:
        return RouteBar(base, cluster)
    own: list[RouteR] = []
    decoys: dict[str, list[tuple[str, RouteR]]] = {d: [] for d in NEIGHBOUR_DELTAS}
    neighbour_r: dict[str, list[Optional[float]]] = {d: [] for d in NEIGHBOUR_DELTAS}
    for key in neutrals:
        counts = counts_of(key[0])
        mine = on_cluster.get(counts_key(counts))
        own.append(
            route_r(residuals, key, mine, min_spectra=min_spectra)
            if mine
            else RouteR(None, 0, REASON_ABSENT)
        )
        for delta, unit in NEIGHBOUR_DELTAS.items():
            neighbour = on_cluster.get(counts_key(shifted(counts, unit)))
            if neighbour is None:
                neighbour_r[delta].append(None)
                continue
            one = route_r(residuals, key, neighbour, min_spectra=min_spectra)
            decoys[delta].append((key[0], one))
            neighbour_r[delta].append(one.r)
    n = len(neutrals)
    rows: list[BarRow] = []
    bar: Optional[float] = None
    for t in grid:
        n_own = sum(1 for one in own if one.r is not None and one.r >= t)
        null = float(
            np.median(
                [
                    sum(1 for r in values if r is not None and r >= t) / n
                    for values in neighbour_r.values()
                ]
            )
        )
        lr = (n_own / n) / null if null > 0 else None
        row = BarRow(t, n_own, n_own / n, null, lr, null == 0 and n_own > 0)
        rows.append(row)
        if bar is None and row.passes(min_own, min_lr):
            bar = t
    return RouteBar(
        base=base,
        cluster=cluster,
        neutrals=tuple(key[0] for key in neutrals),
        own=tuple(own),
        decoys={d: tuple(pairs) for d, pairs in decoys.items()},
        rows=tuple(rows),
        bar=bar,
        reason=None if bar is not None else REASON_NO_BAR,
    )


# --- a partition's route facts --------------------------------------------------


@dataclass(frozen=True)
class Reading:
    """A committed M0 a route fact may be read for.

    :ivar reading_id: The row it is (a batch peak).
    :ivar formula: Its neutral formula identity.
    :ivar adduct: Its mechanism's notation.
    :ivar ion_formula: Its ion formula with its charge; None where unknown.
    """

    reading_id: str
    formula: str
    adduct: str
    ion_formula: Optional[str] = None

    @property
    def key(self) -> Key:
        return (self.formula, self.adduct)


@dataclass(frozen=True)
class Exclusion:
    """Why a row reads no route fact whatever its r.

    :ivar kind: :data:`EXCLUDED_TWIN`, :data:`EXCLUDED_FORMATE_ALIAS`,
        :data:`EXCLUDED_SHARED_ION`, :data:`EXCLUDED_LABELLED`,
        :data:`EXCLUDED_UNCALIBRATED_CLUSTER`, :data:`EXCLUDED_POSITIVE_TOF`
        or :data:`EXCLUDED_NOT_ORBITRAP`.
    :ivar detail: What it names: the twin elements, the alias, the ion and the
        neutrals that share it.
    """

    kind: str
    detail: Mapping = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"kind": self.kind, **self.detail}


@dataclass(frozen=True)
class Route:
    """One route pair a row is read on.

    :ivar adduct: The row's own route.
    :ivar partner_adduct: The other route.
    :ivar partner_id: The other route ion's row.
    :ivar route_r: Their r beyond the common trend.
    :ivar bar: The bar the pair is held to; None where it has none.
    :ivar calibration: The calibration that bar came from, None where no
        calibration was read.
    :ivar files_together: The files both route ions are committed in, sorted.
    :ivar own_routes: Whether both are the reagent's own routes (no side
        channel), so the pair can be "two routes".
    :ivar two_routes: Whether it is: own routes, together in
        :data:`ROUTE_COFILES` files or more (one on a one-file batch).
    :ivar exclusions: What keeps this route from giving the fact, whatever
        its r: on a positive run, the other route ion's ion formula is another
        committed neutral's ion (:data:`EXCLUDED_SHARED_ION`).
    """

    adduct: str
    partner_adduct: str
    partner_id: str
    route_r: RouteR
    bar: Optional[float]
    calibration: Optional[RouteBar]
    files_together: tuple[str, ...]
    own_routes: bool
    two_routes: bool
    exclusions: tuple[Exclusion, ...] = ()

    @property
    def clears(self) -> bool:
        """Whether its r is at its bar or above."""
        return self.route_r.clears(self.bar)

    @property
    def holds(self) -> bool:
        """Whether it clears and nothing of its own excludes it."""
        return self.clears and not self.exclusions

    def to_json(self) -> dict:
        return {
            "adduct": self.adduct,
            "partner_adduct": self.partner_adduct,
            "partner_id": self.partner_id,
            **self.route_r.to_json(),
            "bar": self.bar,
            "clears": self.clears,
            "calibration": (
                None if self.calibration is None else self.calibration.summary()
            ),
            "files_together": list(self.files_together),
            "n_files_together": len(self.files_together),
            "own_routes": self.own_routes,
            "two_routes": self.two_routes,
            "exclusions": [one.to_json() for one in self.exclusions],
        }


@dataclass(frozen=True)
class RouteFact:
    """A row's route fact.

    :ivar reading: The row.
    :ivar routes: Each route pair it is read on whose other ion is traced.
    :ivar exclusions: What keeps the fact off every route, whatever the r.
    """

    reading: Reading
    routes: tuple[Route, ...]
    exclusions: tuple[Exclusion, ...] = ()

    @property
    def fact(self) -> bool:
        """Whether the row has the fact: a route clears its bar and nothing
        excludes it."""
        return not self.exclusions and any(route.holds for route in self.routes)

    @property
    def two_routes(self) -> bool:
        return any(route.two_routes for route in self.routes)

    def to_json(self) -> dict:
        return {
            "fact": self.fact,
            "two_routes": self.two_routes,
            "exclusions": [one.to_json() for one in self.exclusions],
            "routes": [route.to_json() for route in self.routes],
        }


@dataclass(frozen=True)
class PartitionRouteFacts:
    """A partition's route facts.

    :ivar polarity: ``"+"``, ``"-"`` or None.
    :ivar bars: Every calibration read, each route pair's ways in order.
    :ivar chosen: Route pair (its two adducts, sorted) -> the calibration it is
        held to; None where the partition calibrates none (a labelled
        profile, a negative run's other cluster, a positive run off an
        Orbitrap).
    :ivar facts: Row id -> its route fact.
    :ivar reason: Why the partition reads no route fact at all; None where it
        reads one.
    :ivar n_traces: The committed M0 traces the common trend is read over.
    :ivar n_files: The files the partition holds.
    """

    polarity: Optional[str]
    bars: tuple[RouteBar, ...]
    chosen: Mapping[tuple[str, str], RouteBar]
    facts: Mapping[str, RouteFact]
    reason: Optional[str]
    n_traces: int
    n_files: int

    def summary(self) -> dict:
        """The partition's record in a run's summary: every bar it read, with
        its neutrals, decoys and shares, and how many rows the fact holds
        for."""
        return {
            "polarity": self.polarity,
            "reason": self.reason,
            "traces": self.n_traces,
            "files": self.n_files,
            "bars": [bar.to_json() for bar in self.bars],
            "route_pairs": [
                {
                    "adducts": list(pair),
                    "base": None if cal is None else cal.base,
                    "bar": None if cal is None else cal.bar,
                }
                for pair, cal in sorted(self.chosen.items())
            ],
            "rows_read": len(self.facts),
            "rows_with_fact": sum(1 for one in self.facts.values() if one.fact),
            "rows_excluded": sum(1 for one in self.facts.values() if one.exclusions),
            "rows_two_routes": sum(1 for one in self.facts.values() if one.two_routes),
        }


def _negative_routes(clusters: Iterable[str]) -> set[str]:
    """The clusters a negative partition pairs with :data:`DEPROTONATION`:
    every negative cluster that is a route."""
    return {
        c
        for c in clusters
        if polarity_of(c) == "-"
        and route_class(c) is not None
        and route_class(c) != route_class(DEPROTONATION)
    }


def _shared_ions(readings: Sequence[Reading]) -> dict[str, set[str]]:
    """Ion formula -> the neutrals committed through it, where more than one
    is."""
    by_ion: dict[str, set[str]] = {}
    for reading in readings:
        if reading.ion_formula:
            by_ion.setdefault(reading.ion_formula, set()).add(reading.formula)
    return {ion: neutrals for ion, neutrals in by_ion.items() if len(neutrals) > 1}


def read_partition(
    readings: Sequence[Reading],
    traces: Mapping[Key, Mapping[str, float]],
    *,
    instrument_type: Optional[str],
    clusters: Iterable[str] = (),
    labelled: bool = False,
    n_files: Optional[int] = None,
) -> PartitionRouteFacts:
    """Read one partition's route facts.

    :param readings: Its committed M0s, one per row; their keys name the
        traces.
    :param traces: Key -> file -> height, where the file commits it: the
        traces the common trend is read over and the route r on.
    :param instrument_type: :data:`ORBITRAP`, :data:`TOF` or None.
    :param clusters: The reagent's cluster notations on the partition's
        profiles (their detection adducts); a negative run calibrates those
        of :data:`NEGATIVE_CLUSTERS` and records its other route clusters
        uncalibrated.
    :param labelled: Whether a profile of the partition is a labelled
        reagent's.
    :param n_files: The files the partition holds; every file a trace holds
        when omitted.
    :return: The partition's route facts.
    """
    residuals = common_trend_residuals(traces)
    files = {f for trace in traces.values() for f in trace}
    n_files = len(files) if n_files is None else n_files
    cofiles = ROUTE_COFILES if n_files >= ROUTE_COFILES else 1
    signs = {polarity_of(r.adduct) for r in readings} - {None}
    polarity = signs.pop() if len(signs) == 1 else None
    by_key: dict[Key, list[Reading]] = {}
    for reading in readings:
        by_key.setdefault(reading.key, []).append(reading)

    def done(bars=(), chosen=None, facts=None, reason=None) -> PartitionRouteFacts:
        return PartitionRouteFacts(
            polarity,
            tuple(bars),
            chosen or {},
            facts or {},
            reason,
            len(residuals),
            n_files,
        )

    if polarity is None:
        return done(reason=REASON_NO_POLARITY)

    pairs = _route_pairs(residuals, polarity, instrument_type, clusters, labelled)
    if pairs is None:
        return done(reason=REASON_NO_ROUTE_CLUSTER)
    bars, chosen, exclude_all, reason = pairs
    committed = {counts_key(counts_of(r.formula)) for r in readings} - {None}
    shared = _shared_ions(readings) if polarity == "+" else {}
    facts: dict[str, RouteFact] = {}
    for reading in sorted(readings, key=lambda r: r.reading_id):
        routes = []
        for pair, cal in chosen.items():
            if reading.adduct not in pair:
                continue
            other = pair[1] if pair[0] == reading.adduct else pair[0]
            partners = by_key.get((reading.formula, other))
            if partners:
                partner = min(partners, key=lambda r: r.reading_id)
                routes.append(
                    _route(reading, partner, cal, traces, residuals, shared, cofiles)
                )
        if routes:
            exclusions = exclude_all + _exclusions_of(
                reading, polarity, committed, shared
            )
            facts[reading.reading_id] = RouteFact(
                reading, tuple(routes), tuple(exclusions)
            )
    return done(bars, chosen, facts, reason)


def _route_pairs(
    residuals: Mapping[Key, Mapping[str, float]],
    polarity: str,
    instrument_type: Optional[str],
    clusters: Iterable[str],
    labelled: bool,
):
    """A partition's route pairs and the calibration each is held to.

    :return: Every calibration read; route pair (its adducts sorted) -> the
        calibration it is held to, None where none is read; the exclusions
        every row of the partition meets; and why the partition reads no
        fact, or None. None altogether for a negative run with no route
        cluster (none of its clusters is a route, as ``[M]-.`` is not).
    """
    bars: list[RouteBar] = []
    chosen: dict[tuple[str, str], Optional[RouteBar]] = {}
    exclude_all: list[Exclusion] = []
    reason: Optional[str] = None
    if polarity == "-":
        routes = _negative_routes(clusters)
        if not routes:
            return None
        calibrated = set() if labelled else routes & set(NEGATIVE_CLUSTERS)
        if labelled:
            reason = REASON_LABELLED_PROFILE
            exclude_all.append(Exclusion(EXCLUDED_LABELLED))
        elif not calibrated:
            # Another reagent's cluster (iodide, say): no fact is read, but
            # its pair still records its routes and "two routes".
            reason = REASON_UNCALIBRATED_CLUSTER
            exclude_all.append(Exclusion(EXCLUDED_UNCALIBRATED_CLUSTER))
        for cluster in sorted(routes):
            pair = tuple(sorted((DEPROTONATION, cluster)))
            chosen[pair] = (
                calibrate(residuals, DEPROTONATION, cluster)
                if cluster in calibrated
                else None
            )
            if chosen[pair] is not None:
                bars.append(chosen[pair])
        return bars, chosen, exclude_all, reason
    adducts = sorted(
        {
            key[1]
            for key in residuals
            if route_class(key[1]) is not None and polarity_of(key[1]) == "+"
        }
    )
    if instrument_type != ORBITRAP:
        reason = (
            REASON_POSITIVE_TOF
            if instrument_type == TOF
            else REASON_POSITIVE_NOT_ORBITRAP
        )
        exclude_all.append(Exclusion(reason))
    for i, a in enumerate(adducts):
        for b in adducts[i + 1 :]:
            if route_class(a) == route_class(b):
                continue
            if exclude_all:
                chosen[(a, b)] = None
                continue
            ways = (calibrate(residuals, a, b), calibrate(residuals, b, a))
            bars.extend(ways)
            held = [cal for cal in ways if cal.bar is not None]
            # The lower of both ways; the first way on a tie. A pair that
            # calibrates neither way keeps the first for its reason.
            chosen[(a, b)] = min(held, key=lambda cal: cal.bar) if held else ways[0]
    return bars, chosen, exclude_all, reason


def _route(
    reading: Reading,
    partner: Reading,
    cal: Optional[RouteBar],
    traces: Mapping[Key, Mapping[str, float]],
    residuals: Mapping[Key, Mapping[str, float]],
    shared: Mapping[str, set[str]],
    cofiles: int,
) -> Route:
    """One route pair of a row, read against its other route ion."""
    mine, theirs = traces.get(reading.key, {}), traces.get(partner.key, {})
    together = tuple(sorted(set(mine) & set(theirs)))
    own_routes = not ({reading.adduct, partner.adduct} & SIDE_CHANNELS)
    return Route(
        adduct=reading.adduct,
        partner_adduct=partner.adduct,
        partner_id=partner.reading_id,
        route_r=route_r(residuals, reading.key, partner.key),
        bar=None if cal is None else cal.bar,
        calibration=cal,
        files_together=together,
        own_routes=own_routes,
        two_routes=own_routes and len(together) >= cofiles,
        exclusions=(
            (_shared(partner.ion_formula, shared),)
            if partner.ion_formula in shared
            else ()
        ),
    )


def _exclusions_of(
    reading: Reading,
    polarity: str,
    committed: set,
    shared: Mapping[str, set[str]],
) -> list[Exclusion]:
    """What keeps a row's route fact off, by its own neutral and ion."""
    exclusions = []
    counts = counts_of(reading.formula) or {}
    held = sorted(elements_of(counts) & TWIN_ELEMENTS[polarity])
    if held:
        exclusions.append(Exclusion(EXCLUDED_TWIN, {"elements": held}))
    if polarity == "-":
        alias = shifted(counts, FORMATE_UNIT, -1)
        if alias and counts_key(alias) in committed:
            exclusions.append(
                Exclusion(EXCLUDED_FORMATE_ALIAS, {"alias": _formula_text(alias)})
            )
    elif reading.ion_formula in shared:
        exclusions.append(_shared(reading.ion_formula, shared))
    return exclusions


def _shared(ion: str, shared: Mapping[str, set[str]]) -> Exclusion:
    return Exclusion(
        EXCLUDED_SHARED_ION, {"ion_formula": ion, "neutrals": sorted(shared[ion])}
    )


def _formula_text(counts: Mapping[str, int]) -> str:
    """Counts in Hill order: C, H, then the rest alphabetically."""
    order = sorted(counts, key=lambda s: (s != "C", s != "H", s))
    return "".join(f"{s}{counts[s] if counts[s] != 1 else ''}" for s in order)


__all__ = [
    "DEPROTONATION",
    "EXCLUDED_FORMATE_ALIAS",
    "EXCLUDED_LABELLED",
    "EXCLUDED_UNCALIBRATED_CLUSTER",
    "EXCLUDED_NOT_ORBITRAP",
    "EXCLUDED_POSITIVE_TOF",
    "EXCLUDED_SHARED_ION",
    "EXCLUDED_TWIN",
    "FORMATE_UNIT",
    "ION_ONLY",
    "LABELLED_CLUSTER",
    "NEGATIVE_CLUSTERS",
    "NEIGHBOUR_DELTAS",
    "ORBITRAP",
    "REASON_ABSENT",
    "REASON_FEW_SPECTRA",
    "REASON_FLAT",
    "REASON_LABELLED_PROFILE",
    "REASON_NO_BAR",
    "REASON_NO_CHO_NEUTRALS",
    "REASON_NO_POLARITY",
    "REASON_NO_ROUTE_CLUSTER",
    "REASON_UNCALIBRATED_CLUSTER",
    "REASON_POSITIVE_NOT_ORBITRAP",
    "REASON_POSITIVE_TOF",
    "ROUTE_CLASS",
    "ROUTE_COFILES",
    "ROUTE_FACT_GRID",
    "ROUTE_FACT_LR",
    "ROUTE_FACT_MIN_OWN",
    "ROUTE_FACT_MIN_SPECTRA",
    "SIDE_CHANNELS",
    "TOF",
    "TWIN_ELEMENTS",
    "BarRow",
    "Exclusion",
    "PartitionRouteFacts",
    "Reading",
    "Route",
    "RouteBar",
    "RouteFact",
    "RouteR",
    "calibrate",
    "common_trend_residuals",
    "counts_key",
    "counts_of",
    "elements_of",
    "is_cho",
    "polarity_of",
    "read_partition",
    "route_class",
    "route_r",
    "shifted",
]
