"""The amine gate's inputs and the NH4 admissibility rule's, read off a reading.

On a uronium run X ``[M+H]+`` and Y = X - NH3 ``[M+NH4]+`` are one ion, so the
mass and the lines cannot say which neutral it is. The reference engine's
level rules (peaky's evidence-level contract, §6.5, at ``v0.11.0b1``) settle
which readings stay in the split's decomposition set by two rules, and this
module reads what each of them asks, as facts with no verdict
(``docs/dev/assignment_levels.md``, "The fact map", step 2):

- **The amine gate** decides each ``[M+NH4]+`` reading: Si in Y keeps it; a
  protected Y keeps it; an NH4 trace that tracks the best of Y's own uronium
  parents' traces (``[M+H]+``, the urea cluster) at r of at least
  :data:`AMINE_R_MIN` over at least :data:`AMINE_MIN_BINS` two-hour bins keeps
  it; otherwise a multifunctional Y keeps it and a weak one is read again as
  the amine Y + NH3 ``[M+H]+``, unless that amine is valence-impossible.
  :func:`neutral_facts` reads what of Y it asks (Si, the class, the amine and
  its valence), and :func:`tracking` the traces (each parent's r over the bins
  both traces hold, the count, whether the parent is shaped).
- **The NH4 admissibility rule**: for a committed ``[M+H]+`` X, the reading Y
  ``[M+NH4]+`` is admissible only where an ion of Y ``[M+H]+`` or of Y's urea
  cluster is in the run, under any reading, or both lie outside the scan.
  :func:`uronium_parents` reads each of those ions, its m/z, whether it is in
  the scan, and the readings the run commits it under.

Written from the contract and the engine it describes
(``cleanup.prefer_amine_over_ammonium`` and ``_covariation_verdict``,
``levels/split.py``'s ``AmineGate``), not ported. Who is protected, and what
the gate then decides, is the level's, and not here.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from mascope_tools.composition.decompositions import valence_test
from mascope_tools.composition.series import ion_mz
from mascope_tools.composition.utils import (
    combine_counts_and_ionization,
    ion_identity,
    parse_composition,
    parse_ionization,
    to_hill_order,
)


__all__ = [
    "AMINE_MIN_BINS",
    "AMINE_R_MIN",
    "AMINE_R_REJECT",
    "BIN_SECONDS",
    "CLASS_MULTIFUNCTIONAL",
    "CLASS_WEAK",
    "FLAT_CV",
    "NH4",
    "PARENT_PPM",
    "PROTONATED",
    "UREA_CLUSTER",
    "URONIUM_PARENTS",
    "WEAK_MAX_C",
    "WEAK_MAX_O",
    "WEAK_TRACKED_MAX_C",
    "admissible",
    "binned_trace",
    "ion_index",
    "neutral_facts",
    "track",
    "tracking",
    "uronium_parents",
]

#: The channel the gate decides: an ammonium adduct, the same ion as the
#: amine Y + NH3 protonated.
NH4 = "[M+NH4]+"
#: Y's protonated ion, its first uronium parent.
PROTONATED = "[M+H]+"
#: Y's urea cluster, its second, as Mascope spells the uronium profile's.
UREA_CLUSTER = "[M+CH4N2O+H]+"
#: Y's uronium parents, the ions the gate tracks and the rule asks for.
URONIUM_PARENTS: tuple[str, ...] = (PROTONATED, UREA_CLUSTER)

#: The r an NH4 trace tracks its parent at (the engine's ``amine_r_min``).
AMINE_R_MIN = 0.6
#: The r at or under which a shaped parent's trace refutes the NH4 reading
#: (``prefer_amine_over_ammonium``'s ``r_reject``).
AMINE_R_REJECT = 0.2
#: The two-hour bins both traces must hold before r is read
#: (``min_overlap``).
AMINE_MIN_BINS = 12
#: A bin's width: two hours of acquisition time.
BIN_SECONDS = 7200
#: The coefficient of variation under which a parent's trace is flat, too
#: steady to track (the engine's ``cluster.FLAT_CV``).
FLAT_CV = 0.30
#: How far a parent's ion may sit from the trace that stands for it, in ppm
#: (the engine finds the time-series bin within 8 ppm).
PARENT_PPM = 8.0

#: Y with at most this many O is weak: neither its trace nor the default
#: settles its NH4 reading against the protonated amide or amine.
WEAK_MAX_O = 1
#: ... and so is Y with at most this many C.
WEAK_MAX_C = 4
#: A weak Y whose NH4 trace tracks its parent still pins nothing at up to this
#: many C, or with no O at all (``nh4_weak_tracked``).
WEAK_TRACKED_MAX_C = 6

#: Y's classes: weak (:data:`WEAK_MAX_O`, :data:`WEAK_MAX_C`), or
#: multifunctional, at least two O on at least five C.
CLASS_WEAK = "weak"
CLASS_MULTIFUNCTIONAL = "multifunctional"

#: The amine is Y + NH3.
_AMMONIA = {"N": 1, "H": 3}


def _counts(formula: str | None) -> dict[str, int] | None:
    """A neutral's counts, zeros left out; None where it does not parse."""
    if not formula:
        return None
    try:
        counts = {
            element: int(count)
            for element, count in parse_composition(str(formula)).items()
            if count
        }
    except Exception:  # noqa: BLE001 - a formula nobody can read has no facts
        return None
    return counts or None


def neutral_facts(formula: str | None) -> dict | None:
    """What the gate asks of Y itself, its trace aside.

    :param formula: Y, the neutral of the ``[M+NH4]+`` reading.
    :return: ``si`` (Si in Y), ``carbon`` and ``oxygen`` (its counts),
        ``class`` (:data:`CLASS_WEAK` or :data:`CLASS_MULTIFUNCTIONAL`), and
        ``amine``: the amine Y + NH3's ``formula``, whether it is valence-
        ``possible``, and the valence test it ``fails`` where it is not
        (``decompositions.valence_test``). None where Y does not parse.
    """
    counts = _counts(formula)
    if counts is None:
        return None
    carbon, oxygen = counts.get("C", 0), counts.get("O", 0)
    weak = oxygen <= WEAK_MAX_O or carbon <= WEAK_MAX_C
    amine = dict(counts)
    for element, count in _AMMONIA.items():
        amine[element] = amine.get(element, 0) + count
    fails = valence_test(amine)
    amine_facts: dict[str, Any] = {
        "formula": to_hill_order(amine),
        "possible": fails is None,
    }
    if fails is not None:
        amine_facts["fails"] = fails
    return {
        "si": counts.get("Si", 0) > 0,
        "carbon": carbon,
        "oxygen": oxygen,
        "class": CLASS_WEAK if weak else CLASS_MULTIFUNCTIONAL,
        "amine": amine_facts,
    }


def _identity(ion_formula: str | None) -> tuple[str, str] | None:
    identity = ion_identity(ion_formula)
    return identity if identity and identity[0] and identity[1] else None


def ion_index(
    readings: Iterable[tuple[str | None, str | None, str | None]],
) -> dict[tuple[str, str], list[dict]]:
    """The run's ions, each with the readings it is committed under.

    :param readings: ``(formula, mechanism, ion formula)`` of each committed
        reading: every monoisotopic row of the run, or of every sample and the
        batch ledger.
    :return: Ion identity (``utils.ion_identity``) -> its readings, each a
        ``formula`` and ``mechanism``, each once, sorted.
    """
    found: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for formula, mechanism, ion_formula in readings:
        identity = _identity(ion_formula)
        if identity is None or not formula or not mechanism:
            continue
        found.setdefault(identity, set()).add((str(formula), str(mechanism)))
    return {
        identity: [
            {"formula": formula, "mechanism": mechanism}
            for formula, mechanism in sorted(pairs)
        ]
        for identity, pairs in found.items()
    }


def uronium_parents(
    formula: str | None,
    ions: Mapping[tuple[str, str], Sequence[dict]],
    scan: tuple[float, float] | None,
) -> list[dict] | None:
    """Y's uronium ions and where the run holds them: the NH4 admissibility
    rule's inputs, and the gate's parents by name.

    :param formula: Y.
    :param ions: The run's ions (:func:`ion_index`).
    :param scan: The run's first and last m/z; None where it read none, when
        every ion counts as in it.
    :return: One entry per parent (:data:`URONIUM_PARENTS`): its
        ``mechanism``, ``ion``, ``mz``, whether it is ``in_scan``, and the
        readings the run commits that ion under (``present_as``, empty where
        it commits none). None where Y does not parse.
    """
    counts = _counts(formula)
    if counts is None:
        return None
    out = []
    for notation in URONIUM_PARENTS:
        ion = combine_counts_and_ionization(counts, parse_ionization(notation))
        mz = round(ion_mz(counts, notation), 6)
        out.append(
            {
                "mechanism": notation,
                "ion": ion,
                "mz": mz,
                "in_scan": scan is None or scan[0] <= mz <= scan[1],
                "present_as": [dict(r) for r in ions.get(_identity(ion), ())],
            }
        )
    return out


def admissible(parents: Sequence[dict]) -> bool:
    """The NH4 admissibility rule read off Y's parents (:func:`uronium_parents`):
    an ion of Y's is present, or neither lies in the scan."""
    return any(p["present_as"] for p in parents) or not any(
        p["in_scan"] for p in parents
    )


def binned_trace(
    heights: Mapping[str, float | None], times: Mapping[str, datetime]
) -> dict[int, float]:
    """A trace in two-hour bins: per bin of acquisition time
    (:data:`BIN_SECONDS`), the median height of the samples in it that hold
    the peak; a sample with no time, or no height, is left out.

    :param heights: Sample -> its member's height.
    :param times: Sample -> its acquisition time.
    :return: Bin -> its median height, every height above zero.
    """
    by_bin: dict[int, list[float]] = {}
    for sample, height in heights.items():
        when = times.get(sample)
        if when is None or height is None or not height > 0:
            continue
        by_bin.setdefault(int(when.timestamp() // BIN_SECONDS), []).append(
            float(height)
        )
    return {key: statistics.median(values) for key, values in by_bin.items()}


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy)


def track(nh4: Mapping[int, float], parent: Mapping[int, float]) -> dict:
    """The NH4 trace against one parent's, over the bins both hold.

    :param nh4: The NH4 reading's binned trace (:func:`binned_trace`).
    :param parent: The parent's.
    :return: ``bins`` (the bins both hold), and from
        :data:`AMINE_MIN_BINS` of them on: ``r`` (Pearson's r of the log10
        heights; None where either is constant) and ``shaped`` (whether the
        parent's coefficient of variation over those bins reaches
        :data:`FLAT_CV`); both None under that count.
    """
    shared = sorted(set(nh4) & set(parent))
    out: dict[str, Any] = {"bins": len(shared), "r": None, "shaped": None}
    if len(shared) < AMINE_MIN_BINS:
        return out
    r = _pearson(
        [math.log10(nh4[key]) for key in shared],
        [math.log10(parent[key]) for key in shared],
    )
    out["r"] = None if r is None else round(r, 4)
    values = [parent[key] for key in shared]
    mean = sum(values) / len(values)
    out["shaped"] = mean > 0 and statistics.pstdev(values) / mean >= FLAT_CV
    return out


def tracking(
    nh4: Mapping[int, float] | None,
    parents: Mapping[str, Mapping[int, float] | None],
) -> dict:
    """Y's NH4 trace against each of its uronium parents' traces.

    :param nh4: The NH4 reading's binned trace; None where the batch holds
        none.
    :param parents: Parent mechanism -> its binned trace, None where no trace
        of the batch stands for it.
    :return: ``bins`` (the NH4 trace's), ``parents`` (each its ``mechanism``,
        whether a ``trace`` stands for it, and :func:`track`'s ``bins``, ``r``
        and ``shaped``), and ``best``: the parent with the highest r, its
        ``mechanism``, ``r`` and ``bins``, None where no parent has an r.
    """
    entries = []
    for notation in URONIUM_PARENTS:
        trace = parents.get(notation)
        entry: dict[str, Any] = {"mechanism": notation, "trace": trace is not None}
        if nh4 is not None and trace is not None:
            entry.update(track(nh4, trace))
        else:
            entry.update(bins=0, r=None, shaped=None)
        entries.append(entry)
    rated = [entry for entry in entries if entry["r"] is not None]
    best = max(rated, key=lambda entry: entry["r"]) if rated else None
    return {
        "bins": len(nh4 or {}),
        "parents": entries,
        "best": (
            {key: best[key] for key in ("mechanism", "r", "bins")} if best else None
        ),
    }
