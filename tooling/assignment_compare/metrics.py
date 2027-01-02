"""The gate card's metrics, as code (assignment quality plan, step 6.4).

Every metric of the measurement log's table (``docs/dev/assignment_quality_plan_log.md``,
"Metrics and targets") and of the plan's stage 3 text (G9 to G14, defined under
"Baselines on the chamber dataset" in the log) is one function here, its
docstring opening with the log's own definition. The functions read the frame
``compare_runs.join_ledgers`` builds, one row per peak, pooled over a set's
samples, with engine A's reading of the peak in the ``a_*`` columns and engine
B's, the reference's, in the ``b_*`` ones. The card adds:

- ``reference``: whether the row's sample carries a reference run. A sample
  without one is in the frame with ``b_role`` ``missing`` on every row, so the
  intrinsic metrics read it; every metric that reads the reference leaves it
  out.
- ``a_unsearched``: the peaks engine A's untargeted stage was never offered
  (``compare_runs.unsearched_peaks``), for G5.
- ``sulfur_free``: whether the set's chemistry holds no sulfur, for G9.
- What engine A's committed rows recorded of their tier reasons, mass gate,
  predicted envelope and separation, read off the ledger
  (:func:`ledger_columns`) or, from a server whose ledger predates those
  columns, through the detail read (:func:`provenance_columns`):
  ``a_reasons``, ``a_mass_gate_corroborated``, ``a_absent_lines``,
  ``a_unseparated`` and ``a_series_anchor``, for the reason coverage, G7,
  G13, G14 and G12's series escape; and
  ``a_detail_failed``, the rows whose detail read failed.

A set that carries an authors' list, the neutral formulas a study's authors
published for its data, also reads both engines against it
(:func:`truth_readings`): readings no target names, since a list is not
exhaustive.

A metric returns a reading, ``{"value": ..., "n": ...}``: the number the card
prints and the count it is a share of (or counted over). The value is None
where the metric cannot be read on the frame - no reference run for a metric
that reads one, no row to take a share of, a record the run predates - which
the card prints as such rather than as a zero.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet

import numpy as np
import pandas as pd

from mascope_tools.composition.formula_shape import (
    PLAUSIBILITY_FLOOR,
    perfluoro_acid,
)
from mascope_tools.composition.heuristic_filter import oxygen_free_cluster
from mascope_tools.composition.implausibility import (
    CARBON_FREE,
    OXYGEN_LATTICE,
    implausible_signatures,
)
from mascope_tools.composition.reagents import reagent_library
from mascope_tools.composition.utils import parse_composition


ROLE_MAIN = "M0"
ASSIGNED = "assigned"
CANDIDATE = "candidate"
BELOW_ASSIGNABILITY = "below_assignability"
ROLE_ISOTOPE = "iso_child"
#: The roles the reference commits something on. A peak it gives none of these
#: is one it says nothing about (G1's third part).
REFERENCE_SPEAKS = ("M0", "iso_child", "reagent", "artifact")
#: The roles that name a source's own ion (G4, G10).
SOURCE_ROLES = ("reagent", "artifact")
#: The verdict of a peak both engines read as the same ion split into another
#: neutral and adduct (``compare_runs.verdict``).
SAME_ION_OTHER_SPLIT = "same_ion_other_split"
SAME_FORMULA = "same_formula"
#: The standard notations G11 reads (step 3.3b).
DEPROTONATION = "[M-H]-"
FORMATE = "[M+HCOO]-"
#: The carbon number of the acid G11 reads as C(n+1): the C11 acid whose
#: formate reading is a C10 product of the chamber's monoterpene, as the plan
#: owner's passes count it ("deprotonated C11 CHO readings"). Read at any n, a
#: CHO acid and a neutral lighter by CH2O2 are both committed on a quarter of
#: a bromide set's assigned intensity, which says nothing about formate.
FORMATE_ACID_CARBONS = 11
#: A list's tag for a source's own background, the contaminant family G10
#: counts as named when a list names it (step 3.3f).
BACKGROUND_TAG = "background"
#: A reagent ion counts against G10 only where its peak reaches this share of
#: the sample's base peak: the reagent pre-pass's own floor
#: (``mascope_tools.composition.reagents.DEFAULT_REAGENT_MIN_RELATIVE_INTENSITY``),
#: so a trace at the noise floor on a reagent's mass is not an ion the run
#: failed to name.
SOURCE_ION_MIN_RELATIVE = 1e-4

_ELEMENT = re.compile(r"([A-Z][a-z]?)(\d*)")


def reading(value=None, n=None) -> dict:
    """A metric's reading: its value, and the count it is a share of."""
    return {
        "value": None if value is None else _plain(value),
        "n": None if n is None else int(n),
    }


def _true(value) -> bool:
    """Whether a cell holds True: a frame cell may be a numpy bool, or NaN."""
    return isinstance(value, (bool, np.bool_)) and bool(value)


def _plain(value):
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    return float(value)


def pct(numerator, denominator) -> float | None:
    """A share in percent to one decimal, as the log quotes it; None of nothing."""
    return (
        round(100.0 * float(numerator) / float(denominator), 1) if denominator else None
    )


def _share(mask: pd.Series) -> dict:
    """The share of rows ``mask`` holds, over all of its rows."""
    return reading(pct(int(mask.sum()), len(mask)), len(mask))


def element_counts(formula) -> dict[str, int]:
    """Element counts of a formula; an isotope's mass number is dropped."""
    if not isinstance(formula, str) or not formula:
        return {}
    counts: dict[str, int] = {}
    for element, n in _ELEMENT.findall(re.sub(r"\[\d+|\]|\^", "", formula)):
        counts[element] = counts.get(element, 0) + (int(n) if n else 1)
    return counts


def double_bond_equivalents(counts: Mapping[str, int]) -> float:
    """Rings plus double bonds, with the halogens monovalent and Si tetravalent."""
    tetravalent = counts.get("C", 0) + counts.get("Si", 0)
    monovalent = sum(counts.get(e, 0) for e in ("H", "F", "Cl", "Br", "I"))
    trivalent = counts.get("N", 0) + counts.get("P", 0)
    return tetravalent - monovalent / 2 + trivalent / 2 + 1


def _column(frame: pd.DataFrame, name: str, default=None) -> pd.Series:
    if name in frame.columns:
        return frame[name]
    return pd.Series(default, index=frame.index, dtype=object)


def with_reference(frame: pd.DataFrame) -> pd.DataFrame:
    """The rows of the samples that carry a reference run."""
    if "reference" not in frame.columns:
        return frame
    return frame[frame["reference"].fillna(False).astype(bool)]


def _a_main(frame: pd.DataFrame) -> pd.DataFrame:
    return frame[frame["a_role"] == ROLE_MAIN]


def _a_assigned_main(frame: pd.DataFrame) -> pd.DataFrame:
    return frame[(frame["a_role"] == ROLE_MAIN) & (frame["a_tier"] == ASSIGNED)]


def _a_committed(frame: pd.DataFrame) -> pd.DataFrame:
    """Engine A's committed rows: monoisotopic and isotopologue rows with a
    formula, the ones whose provenance the card reads."""
    return frame[
        frame["a_role"].isin([ROLE_MAIN, "iso_child"]) & frame["a_formula"].notna()
    ]


def _b_engine_assigned(frame: pd.DataFrame) -> pd.Series:
    """The rows the reference commits an M0 on at its own Assigned tier."""
    tier = _column(frame, "b_engine_tier").astype(str).str.lower()
    return (frame["b_role"] == ROLE_MAIN) & (tier == ASSIGNED)


# --- On the level (decision 39, MAS-1631) ------------------------------------------


#: The reference's codes read on Mascope's scale. Since MAS-1634 Mascope
#: states the reference's own scale (peaky's, scale 0.13), so every code reads
#: as it is; up to it the card read the reference's 4c as Mascope's 4b, its 4b
#: as 4a and its 2c as 2b.
REFERENCE_LEVEL_ON_MASCOPE: dict[str, str] = {}
#: The reference's bucket for a row not assessed on its instrument class: no
#: level, as on every per-file row of a TOF.
NOT_ASSESSED = "NA"
#: The scale's two buckets, which both engines state where they level
#: nothing: no level, so no share's rows (MAS-1634).
BUCKETS = ("reagent", NOT_ASSESSED)
#: The highest level number the readings on the level count: a formula, at
#: 4 or above (a smaller number).
LEVEL_FORMULA = 4


def reference_level(value) -> str | None:
    """The reference's level as the card reads it, on Mascope's scale
    (:data:`REFERENCE_LEVEL_ON_MASCOPE`); its buckets and anything not a code
    of the scale pass through, so they read as no level."""
    if not isinstance(value, str) or not value:
        return None
    return REFERENCE_LEVEL_ON_MASCOPE.get(value, value)


def at_4_or_above(levels: pd.Series) -> pd.Series:
    """Whether each level states a formula: a number of 4 or less. A bucket,
    none and anything not on the scale is not."""
    return levels.map(
        lambda one: (n := _number(one)) is not None and n <= LEVEL_FORMULA
    ).astype(bool)


def _levelled(levels: pd.Series) -> pd.Series:
    """Whether each cell holds a level of the scale: a bucket is none."""
    return levels.map(lambda one: _number(one) is not None).astype(bool)


def _a_states_levels(frame: pd.DataFrame) -> bool:
    """Whether any of engine A's monoisotopic rows states a level: none on a
    run from before the level, which a reading on the level does not read."""
    return bool(_levelled(_column(_a_main(frame), "a_level")).any())


def _a_held_main(frame: pd.DataFrame, on_level: bool) -> pd.DataFrame:
    """Engine A's monoisotopic rows a reading counts: at assigned, or on the
    level at 4 or above."""
    if not on_level:
        return _a_assigned_main(frame)
    main = _a_main(frame)
    return main[at_4_or_above(_column(main, "a_level"))]


def _b_levels(frame: pd.DataFrame) -> pd.Series:
    """The reference's own level on each row, on Mascope's scale."""
    return _column(frame, "b_engine_level").map(reference_level)


def _b_states_levels(frame: pd.DataFrame) -> bool:
    """Whether any of the reference's M0 rows states a level: none where its
    runs predate the level read, or every row is a bucket (a per-file TOF)."""
    main = frame["b_role"] == ROLE_MAIN
    return bool((main & _levelled(_b_levels(frame))).any())


def _b_held(frame: pd.DataFrame, on_level: bool) -> pd.Series:
    """The reference's M0 rows a reading counts: at its own Assigned tier, or
    on the level at its own 4 or above."""
    if not on_level:
        return _b_engine_assigned(frame)
    return (frame["b_role"] == ROLE_MAIN) & at_4_or_above(_b_levels(frame))


def _unread_on_level(frame: pd.DataFrame, on_level: bool, side: str = "a") -> bool:
    """Whether a reading on the level cannot be read on ``frame``: the engine
    it counts the rows of states no level on it."""
    if not on_level:
        return False
    return not (_a_states_levels(frame) if side == "a" else _b_states_levels(frame))


# --- G1 to G8, the mass error and the reasons: the log's table -------------------


def g1_unconfirmed(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G1: "assigned" rows the reference does not confirm.

    The share of engine A's assigned monoisotopic rows on which the reference
    does not commit the same formula through the same adduct, over the samples
    that carry a reference run. A reading from stage 3 on (decision 27).

    On the level (``on_level``, decision 39): the share of engine A's
    monoisotopic rows at level 4 or above on which the reference commits
    another formula, or nothing; not read where engine A states no level.
    """
    ref = with_reference(frame)
    if ref.empty or _unread_on_level(ref, on_level):
        return reading()
    mine = _a_held_main(ref, on_level)
    return _share(mine["verdict"] != SAME_FORMULA)


def g1_parts(frame: pd.DataFrame, *, on_level: bool = False) -> dict[str, dict]:
    """G1's three parts, which sum to it: contradicts, same ion other split, silent.

    Over engine A's assigned monoisotopic rows (on the level, its rows at 4 or
    above): the reference reads the peak as
    another ion, as another compound's isotopologue, or as reagent or artifact
    (contradicts); it reads the same ion as another neutral and adduct, which no
    spectrum can separate (the split); or it commits nothing on the peak at all.
    """
    ref = with_reference(frame)
    if ref.empty or _unread_on_level(ref, on_level):
        return {key: reading() for key in ("contradicts", "split", "silent")}
    mine = _a_held_main(ref, on_level)
    silent = ~mine["b_role"].isin(REFERENCE_SPEAKS)
    split = mine["verdict"] == SAME_ION_OTHER_SPLIT
    agree = mine["verdict"] == SAME_FORMULA
    return {
        "contradicts": _share(~silent & ~split & ~agree),
        "split": _share(split),
        "silent": _share(silent),
    }


def g1_conditioned(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G1 conditioned: G1 over the assigned rows the reference commits an M0 on.

    Decision 14: the unconfirmed share of engine A's assigned monoisotopic rows
    (on the level, its rows at 4 or above)
    on the peaks where the reference commits an analyte, so its silence is not
    counted as disagreement; the same-ion splits stay in the count.
    """
    ref = with_reference(frame)
    if ref.empty or _unread_on_level(ref, on_level):
        return reading()
    mine = _a_held_main(ref, on_level)
    mine = mine[mine["b_role"] == ROLE_MAIN]
    return _share(mine["verdict"] != SAME_FORMULA)


def g2_recovered(frame: pd.DataFrame, *, on_level: bool = False) -> dict[str, dict]:
    """G2: reference Assigned peaks recovered: same formula / same ion.

    Of the peaks the reference commits an M0 on at its own Assigned tier, the
    share engine A commits the same formula on, and the share it reads as the
    same ion (the same formula, or the same ion split into another neutral and
    adduct).

    On the level (``on_level``, decision 39): of the peaks the reference
    commits an M0 on at its own level 4 or above, the same two shares, and
    ``formula_at_4``, the share engine A commits the same formula on and also
    states at 4 or above. Not read where the reference states no level (a run
    from before the level, or a per-file run of a TOF, which it does not
    assess); ``formula_at_4`` not where engine A states none either.
    """
    keys = ("formula", "ion") + (("formula_at_4",) if on_level else ())
    ref = with_reference(frame)
    if ref.empty or _unread_on_level(ref, on_level, side="b"):
        return {key: reading() for key in keys}
    theirs = ref[_b_held(ref, on_level)]
    same = theirs["verdict"] == SAME_FORMULA
    out = {
        "formula": _share(same),
        "ion": _share(theirs["verdict"].isin([SAME_FORMULA, SAME_ION_OTHER_SPLIT])),
    }
    if on_level:
        out["formula_at_4"] = (
            reading()
            if _unread_on_level(ref, on_level)
            else _share(same & at_4_or_above(_column(theirs, "a_level")))
        )
    return out


def g2_held_below_4(frame: pd.DataFrame) -> dict[str, dict]:
    """The reference's rows at 4 or above that engine A holds below 4, and
    the rule that holds each (MAS-1634).

    Of G2 on the level's rows (the peaks the reference commits an M0 on at
    its own level 4 or above), ``held`` counts those engine A commits the same
    formula on, through the same adduct, at no level of 4 or above: 5a, 5b, a
    bucket or no level, the rows ``formula`` holds and ``formula_at_4`` does
    not. Each ``held_<hold>`` counts those of them held by that rule
    (:func:`level_hold`, :data:`LEVEL_HOLDS`), so they add up to ``held``.
    Not read where either engine states no level.
    """
    keys = ("held", *(f"held_{hold}" for hold in LEVEL_HOLDS))
    ref = with_reference(frame)
    if (
        ref.empty
        or _unread_on_level(ref, True, side="b")
        or _unread_on_level(ref, True)
    ):
        return {key: reading() for key in keys}
    theirs = ref[_b_held(ref, True)]
    held = theirs[
        (theirs["verdict"] == SAME_FORMULA) & ~at_4_or_above(_column(theirs, "a_level"))
    ]
    holds = _holds(held)
    return {
        "held": reading(len(held), len(theirs)),
        **{
            f"held_{hold}": reading(int((holds == hold).sum()), len(held))
            for hold in LEVEL_HOLDS
        },
    }


def g3_nitrogen_rich(frame: pd.DataFrame) -> dict:
    """G3: committed formulas with N >= 5.

    The share of engine A's committed monoisotopic formulas that carry carbon
    and five or more nitrogens.
    """
    main = _a_main(frame)
    organic = main[main["a_C"] > 0]
    return _share(organic["a_N"] >= 5)


def g3_carbon_free(frame: pd.DataFrame, *, untargeted_only: bool = False) -> dict:
    """G3: carbon-free formulas ("0 off the allowlist").

    The count of engine A's committed monoisotopic formulas without carbon. The
    curated lists are the allowlist, so the target reads the ones the
    untargeted stage wrote (``untargeted_only``); the count over every source is
    reported beside it.
    """
    main = _a_main(frame)
    carbon_free = (main["a_C"] == 0) & main["a_formula"].notna()
    if untargeted_only:
        carbon_free &= _column(main, "a_source") == "untargeted"
    return reading(int(carbon_free.sum()), len(main))


def g4_reagent_agreement(frame: pd.DataFrame, *, naming_an_ion: bool = False) -> dict:
    """G4: reference reagent peaks labelled reagent or artifact.

    Of the peaks the reference calls reagent, the share engine A parks as
    reagent or artifact. G4a (``naming_an_ion``): of those, the ones whose
    reference row names an ion.
    """
    ref = with_reference(frame)
    if ref.empty:
        return reading()
    theirs = ref[ref["b_role"] == "reagent"]
    if naming_an_ion:
        ion = _column(theirs, "b_ion")
        theirs = theirs[ion.notna() & (ion.astype(str).str.strip() != "")]
    return _share(theirs["a_role"].isin(SOURCE_ROLES))


def g5_unsearched(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G5: reference Assigned peaks never searched.

    The count of peaks the reference commits an M0 on at its own Assigned tier
    that engine A's untargeted stage was never offered: past its peak cap, or
    under its intensity threshold. A peak a pre-pass or the curated stage
    explained was looked at, and is not one. On the level (``on_level``,
    decision 39): the reference's M0 rows at its own level 4 or above.
    """
    ref = with_reference(frame)
    if ref.empty or _unread_on_level(ref, on_level, side="b"):
        return reading()
    theirs = _b_held(ref, on_level)
    unsearched = _column(ref, "a_unsearched", False).fillna(False).astype(bool)
    return reading(int((theirs & unsearched).sum()), int(theirs.sum()))


def g6_main_on_isotopologue(
    frame: pd.DataFrame, *, assigned_only: bool = False, on_level: bool = False
) -> dict:
    """G6: main peaks on reference isotopologues.

    The count of peaks engine A commits a monoisotopic row on that the
    reference reads as another compound's isotopologue; at the assigned tier
    only with ``assigned_only``, the reading the stage 2 target is set on, and
    at level 4 or above only with ``on_level``.
    """
    ref = with_reference(frame)
    if ref.empty or _unread_on_level(ref, on_level):
        return reading()
    if on_level or assigned_only:
        mine = _a_held_main(ref, on_level)
    else:
        mine = _a_main(ref)
    return reading(int((mine["b_role"] == "iso_child").sum()), len(mine))


def g7_uncorroborated_beyond_3(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G7: uncorroborated commits beyond 3 sigma.

    The count of engine A's assigned monoisotopic rows (on the level, its rows
    at 4 or above) whose mass error sits
    more than three of the run's fitted widths from its fitted centre
    (``mass_z``) with nothing but the mass fit behind them: the mass gate names
    no corroboration (``provenance.mass_gate.corroborated_by``). A row whose
    provenance was not read counts as uncorroborated.
    """
    if _unread_on_level(frame, on_level):
        return reading()
    mine = _a_held_main(frame, on_level)
    if "a_mass_gate_corroborated" not in mine.columns:
        return reading()
    z = pd.to_numeric(_column(mine, "a_mass_z"), errors="coerce").abs()
    beyond = z > 3
    corroborated = mine["a_mass_gate_corroborated"].map(_true)
    return reading(int((beyond & ~corroborated).sum()), len(mine))


def g8_ownerless(frame: pd.DataFrame) -> dict:
    """G8: untargeted isotopologue rows without an owner.

    The count of engine A's isotopologue rows from the untargeted stage that
    name no monoisotopic row they belong to (step 1.5's coherence count).
    """
    ownerless = _column(frame, "a_ownerless", False).map(_true)
    iso = frame["a_role"] == "iso_child"
    untargeted = _column(frame, "a_source") == "untargeted"
    return reading(int((ownerless & untargeted).sum()), int((iso & untargeted).sum()))


def mass_error_mad(frame: pd.DataFrame) -> dict:
    """Mass error of committed peaks, MAD.

    The median absolute deviation from their median of the mass errors of
    engine A's committed monoisotopic rows, in ppm, to three decimals.
    """
    errors = pd.to_numeric(_a_main(frame)["a_ppm"], errors="coerce").dropna()
    if errors.empty:
        return reading(None, 0)
    mad = (errors - errors.median()).abs().median()
    return reading(round(float(mad), 3), len(errors))


def reason_coverage(frame: pd.DataFrame) -> dict:
    """Every committed row carries tier reasons.

    The share of engine A's committed rows, monoisotopic and isotopologue rows
    with a formula, whose provenance carries at least one tier reason.
    """
    if "a_reasons" not in frame.columns:
        return reading()
    committed = _a_committed(frame)
    read = committed[committed["a_reasons"].notna()]
    if read.empty:
        return reading(None, 0)
    return _share(read["a_reasons"].map(_true))


# --- G9 to G14: the plan's stage 3 ------------------------------------------------


def implausible(counts: Mapping[str, int], *, sulfur_free: bool) -> bool:
    """Whether a neutral is one G9 counts: N >= 2 with O < 2N, sulfur in a
    sulfur-free system, H/C above 2.4, or a negative double-bond equivalent."""
    nitrogen, oxygen = counts.get("N", 0), counts.get("O", 0)
    carbon = counts.get("C", 0)
    return bool(
        (nitrogen >= 2 and oxygen < 2 * nitrogen)
        or (sulfur_free and counts.get("S", 0) > 0)
        or (carbon > 0 and counts.get("H", 0) / carbon > 2.4)
        or double_bond_equivalents(counts) < 0
    )


def g9_implausible(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G9: implausible assigned neutrals.

    The share of assigned M0 neutrals (on the level, the M0 neutrals at 4 or
    above) that carry sulfur in a sulfur-free
    system, or two or more nitrogens with fewer than two oxygens per nitrogen,
    or H/C above 2.4, or a negative double-bond equivalent. Whether a set's
    system is sulfur-free is the set's (``sulfur_free``).
    """
    if _unread_on_level(frame, on_level):
        return reading()
    mine = _a_held_main(frame, on_level)
    mine = mine[mine["a_formula"].notna()]
    sulfur_free = _column(mine, "sulfur_free", False).map(_true)
    flags = [
        implausible(element_counts(formula), sulfur_free=free)
        for formula, free in zip(mine["a_formula"], sulfur_free)
    ]
    return _share(pd.Series(flags, index=mine.index, dtype=bool))


def source_ion_peaks(
    peaks: pd.DataFrame, ions: Iterable[float], ppm: float
) -> pd.DataFrame:
    """The peaks a source's ions sit on: the brightest peak within ``ppm`` of
    each ion's m/z that reaches :data:`SOURCE_ION_MIN_RELATIVE` of the base peak.

    :param peaks: One sample's rows, with ``mz`` and ``intensity``.
    :param ions: The ions' m/z.
    :param ppm: The run's match window.
    :return: The rows those ions sit on, each once.
    """
    if peaks.empty:
        return peaks
    intensity = peaks["intensity"].astype(float)
    bright = peaks[intensity >= intensity.max() * SOURCE_ION_MIN_RELATIVE]
    mz = bright["mz"].astype(float).to_numpy()
    taken: list = []
    for ion in ions:
        near = np.flatnonzero(np.abs(mz - ion) <= ion * ppm * 1e-6)
        if near.size:
            best = bright.iloc[near]["intensity"].astype(float).idxmax()
            if best not in taken:
                taken.append(best)
    return peaks.loc[taken]


def profile_source_ions(config: Mapping) -> tuple[list[float], float | None]:
    """The m/z of the source ions step 3.3's list holds for the profile a run
    resolved (``mascope_tools.composition.reagents.reagent_library``), every
    family of it, and the run's match window in ppm.

    :param config: The run's stored config.
    """
    profile = config.get("resolved_profile") or {}
    name = profile.get("profile")
    ions = [cluster.mz for cluster in reagent_library(name)] if name else []
    return ions, profile.get("mz_precision_ppm")


def _named_by_a_list(row) -> bool:
    listing = row.get("a_listing")
    return (
        row.get("a_role") == ROLE_MAIN
        and isinstance(listing, Mapping)
        and BACKGROUND_TAG in (listing.get("tags") or [])
    )


def g10_source_ions_named(
    frame: pd.DataFrame, source_ions: Mapping[str, tuple[Iterable[float], float]]
) -> dict:
    """G10: source ions named.

    The share of the summed intensity on the source and reagent ions of step
    3.3's list that a run names: parked as reagent or artifact, or, for the
    contaminant family, assigned from a list (3.3f). The list is the reagent
    library of the profile each run resolved, every family of it, each ion read
    on the brightest peak within the run's match window that reaches the
    pre-pass's own floor; a row a list tagged as background names its peak.

    :param frame: The set's frame.
    :param source_ions: Per sample, the m/z of its profile's source ions and
        its run's match window in ppm. A sample absent from it, or with no
        ions, is not read.
    """
    on_ions = []
    for sample, peaks in frame.groupby("sample_item_id", sort=False):
        ions, ppm = source_ions.get(sample, ((), None))
        ions = list(ions)
        if not ions or not ppm:
            continue
        on_ions.append(source_ion_peaks(peaks, ions, float(ppm)))
    if not on_ions:
        return reading()
    rows = pd.concat(on_ions)
    if rows.empty:
        return reading(None, 0)
    named = rows["a_role"].isin(SOURCE_ROLES) | rows.apply(_named_by_a_list, axis=1)
    intensity = rows["intensity"].astype(float)
    return reading(pct(intensity[named].sum(), intensity.sum()), len(rows))


def _formate_partner(counts: Mapping[str, int]) -> str | None:
    """The neutral a C(n+1) acid's ion reads as through formate: the acid less
    formic acid, CH2O2, in the canonical spelling; None where none is left."""
    rest = dict(counts)
    for element, n in (("C", 1), ("H", 2), ("O", 2)):
        rest[element] = rest.get(element, 0) - n
    if rest.get("C", 0) < 1 or any(n < 0 for n in rest.values()):
        return None
    return "".join(f"{e}{rest[e]}" for e in sorted(rest) if rest[e] > 0)


def g11_formate_pseudo_acids(
    frame: pd.DataFrame, *, committed: bool = False, on_level: bool = False
) -> dict:
    """G11: formate pseudo-acids.

    The share of the assigned M0 intensity on assigned rows read as a C(n+1)
    acid, a CHO neutral deprotonated, whose C(n) formate reading - the same
    ion read as the acid less formic acid through ``[M+HCOO]-`` - has a partner
    assigned in the sample: that lighter neutral committed through another
    channel at the assigned tier. C(n+1) is C11 (:data:`FORMATE_ACID_CARBONS`).
    The target is 0 at assigned; with ``committed`` the share is read over the
    assigned-plus-candidate rows and their intensity, the reading the log
    quotes beside it. On the level (``on_level``), every one of those rows is
    one at level 4 or above: the acids, their partners and the intensity.
    """
    if _unread_on_level(frame, on_level):
        return reading()
    if on_level:
        main = _a_held_main(frame, on_level)
        partners = main[main["a_adduct"] != FORMATE]
    else:
        tiers = [ASSIGNED, CANDIDATE] if committed else [ASSIGNED]
        main = frame[(frame["a_role"] == ROLE_MAIN) & frame["a_tier"].isin(tiers)]
        partners = main[(main["a_tier"] == ASSIGNED) & (main["a_adduct"] != FORMATE)]
    if main.empty:
        return reading(None, 0)
    held = set(zip(partners["sample_item_id"], partners["a_formula"]))
    acids = main[main["a_adduct"] == DEPROTONATION]
    pseudo = []
    for index, sample, formula in zip(
        acids.index, acids["sample_item_id"], acids["a_formula"]
    ):
        counts = element_counts(formula)
        if set(counts) != {"C", "H", "O"} or counts["C"] != FORMATE_ACID_CARBONS:
            continue
        lighter = _formate_partner(counts)
        if lighter is not None and (sample, lighter) in held:
            pseudo.append(index)
    intensity = main["intensity"].astype(float)
    return reading(pct(intensity.loc[pseudo].sum(), intensity.sum()), len(main))


#: The second observations that take a formula-search row out of
#: ``lone_peak`` (``tiering.lone_peak_reason``), by the tier reason a row that
#: keeps its tier on one names (``tiering.standing_reasons``). G12 reads the
#: first three off the ledger's own rows, as the rule does off the run: an
#: isotopologue row of its own, the channels committing its neutral
#: (``corroboration_channels``) and what a list calls it
#: (``reference_listing``). The fourth, a homologous series of the batch, is
#: in no row but the anchored one's: the run copies the series' record onto
#: it, and the ledger serves only the reason it raises
#: (``tier_reason_rules``), so G12 reads that (``a_series_anchor``).
LONE_PEAK_ESCAPES = ("second_line", "corroborated", "series_anchor", "on_a_list")
#: The tier reason of a row a series of its batch anchors
#: (``tiering.REASON_SERIES_ANCHOR``).
SERIES_ANCHOR = "series_anchor"


def _search_rows(
    frame: pd.DataFrame, on_level: bool = False
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """Engine A's assigned M0 rows from the formula search (on the level, its
    M0 rows at 4 or above), with which of them nothing in their run saw twice
    but a series, and which a series anchors.

    :return: The rows; whether each has no isotopologue row of its own, fewer
        than two channels committing its neutral and no list naming it; and
        whether its tier reasons cite :data:`SERIES_ANCHOR`.
    """
    mine = _a_held_main(frame, on_level)
    mine = mine[_column(mine, "a_source") == "untargeted"]
    iso = frame[(frame["a_role"] == "iso_child") & frame["a_formula"].notna()]
    owners = set(zip(iso["sample_item_id"], _column(iso, "a_owner_id").astype(str)))
    owned = [
        (sample, str(row_id)) in owners
        for sample, row_id in zip(
            mine["sample_item_id"], _column(mine, "a_assignment_id")
        )
    ]
    channels = pd.to_numeric(_column(mine, "a_channels"), errors="coerce").fillna(1)
    listed = _column(mine, "a_listing").map(
        lambda v: isinstance(v, Mapping) and bool(v)
    )
    lone = ~pd.Series(owned, index=mine.index, dtype=bool) & (channels < 2) & ~listed
    series = _column(mine, "a_series_anchor").map(_true).astype(bool)
    return mine, lone, series


def g12_lone_peaks(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G12: lone peaks.

    The count of assigned M0 rows from the search with no committed
    isotopologue row, no second channel committing the neutral, no reference
    list naming it and no series of its batch anchoring it: the four escapes
    of the tiering rule (:data:`LONE_PEAK_ESCAPES`). A row only the series
    saw twice is not counted here but in :func:`series_lifted`.

    On the level (``on_level``, decision 39): the search's M0 rows at 4 or
    above, with the same four escapes. A reading only: a lone peak may reach
    level 4 when every rival is excluded (MAS-1635), so it says how many rows
    at 4 rest on one observation. Where no search row reads 4 or above it is
    not read, never 0, which would look like a rule that holds.
    """
    if _unread_on_level(frame, on_level):
        return reading()
    mine, lone, series = _search_rows(frame, on_level)
    if mine.empty:
        return reading(None, 0) if on_level else reading(0, 0)
    return reading(int((lone & ~series).sum()), len(mine))


#: The series-lifted lone peaks' readings beside G12, after their count: key,
#: label, unit. ``same``, ``other`` and ``silent`` split the rows, over the
#: samples with a reference run, by what the reference commits on the peak:
#: the same formula through the same adduct, any other reading, nothing.
SERIES_LIFTED_METRICS = (
    ("G12_series", "G12 exempt: lone peaks a batch series lifts", "count"),
    ("G12_series_same", "  lifted: the reference gives the same formula", "%"),
    ("G12_series_other", "  lifted: the reference reads the peak otherwise", "%"),
    ("G12_series_silent", "  lifted: the reference commits nothing", "%"),
    (
        "G12_yardstick_same",
        "  beside them, the other assigned search rows: the same formula",
        "%",
    ),
    (
        "G12_yardstick_other",
        "  beside them, the other assigned search rows: read otherwise",
        "%",
    ),
    (
        "G12_yardstick_silent",
        "  beside them, the other assigned search rows: nothing committed",
        "%",
    ),
)


def _reference_split(rows: pd.DataFrame, referenced: bool) -> dict[str, dict]:
    """The share of ``rows`` on which the reference commits the same formula,
    another reading, and nothing, over the samples that carry a reference
    run; not read where no sample of the frame does (``referenced``)."""
    if not referenced:
        return {key: reading() for key in ("same", "other", "silent")}
    ref = with_reference(rows)
    same = ref["verdict"] == SAME_FORMULA
    silent = ~ref["b_role"].isin(REFERENCE_SPEAKS)
    return {
        "same": _share(same),
        "other": _share(~same & ~silent),
        "silent": _share(silent),
    }


def series_lifted(frame: pd.DataFrame) -> dict[str, dict]:
    """The series-lifted lone peaks: the rows G12 would count but for a
    homologous series of their batch (decision of MAS-1255).

    Their count over the assigned search rows, and how the reference reads
    them beside how it reads the run's other assigned search rows, the
    yardstick (:data:`SERIES_LIFTED_METRICS`). Readings, never gated. Empty
    where the frame holds no such row, so a card whose runs read no series,
    the control's, is the card it was.
    """
    mine, lone, series = _search_rows(frame)
    lifted = lone & series
    if not lifted.any():
        return {}
    referenced = not with_reference(frame).empty
    theirs = _reference_split(mine[lifted], referenced)
    others = _reference_split(mine[~lifted], referenced)
    return {
        "G12_series": reading(int(lifted.sum()), len(mine)),
        **{f"G12_series_{key}": one for key, one in theirs.items()},
        **{f"G12_yardstick_{key}": one for key, one in others.items()},
    }


def _recorded_count(
    frame: pd.DataFrame, column: str, hit, on_level: bool = False
) -> dict:
    """How many of engine A's assigned M0 rows (on the level, its M0 rows at
    4 or above) a record of theirs flags, over the rows that carry the record;
    None where none does (the run predates it, or states no level)."""
    if _unread_on_level(frame, on_level):
        return reading()
    mine = _a_held_main(frame, on_level)
    if column not in mine.columns:
        return reading()
    recorded = mine[mine[column].notna()]
    if recorded.empty:
        return reading(None, 0)
    return reading(int(recorded[column].map(hit).sum()), len(recorded))


def g13_absent_lines(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G13: absent lines.

    The count of assigned M0 rows whose predicted envelope holds a line the
    detectability gate says the spectrum should have shown and the spectrum
    does not hold (step 3.4e), read off each row's ``predicted_envelope``.
    On the level (``on_level``): the M0 rows at 4 or above, where any count
    is a break, since the level puts such a row at 5b.
    """
    return _recorded_count(frame, "a_absent_lines", lambda n: n > 0, on_level)


def g14_unseparated(frame: pd.DataFrame, *, on_level: bool = False) -> dict:
    """G14: unseparated peaks.

    The count of assigned M0 rows whose peak the instrument did not separate
    from a neighbour and whose neutral no separated partner channel commits
    (step 3.4f), read off each row's ``peak_separation`` and
    ``cross_channel.separated_through``. On the level (``on_level``): the M0
    rows at 4 or above, where any count is a break, since the level puts
    such a row at 5b.
    """
    return _recorded_count(frame, "a_unseparated", _true, on_level)


def _shape_setters(formula, adduct, listed) -> bool:
    """Whether a 5b setter of the formula's shape names a reading (decision
    MAS-1710): the oxygen lattice and a carbon-free formula, which a list
    naming it is spared, and the oxygen-free cluster, which none is. Read on
    every organonitrate skeleton (``nox_skeleton``), so a row a run spares by
    its skeleton is never counted: the check can miss, it cannot cry wolf."""
    if not isinstance(formula, str) or not formula:
        return False
    named = bool(listed) and not _missing(listed)
    signatures = set(implausible_signatures(formula, nox_skeleton=True))
    if not named and signatures & {OXYGEN_LATTICE, CARBON_FREE}:
        return True
    return isinstance(adduct, str) and oxygen_free_cluster(formula, adduct)


def g15_level_5b_rules(frame: pd.DataFrame) -> dict:
    """G15 on the level: engine A's M0 rows at 4 or above that a 5b rule of
    the level names (MAS-1634, in G13's and G14's place on the level): a fact
    its record names (its own lines contradicting it, a refuted CF2 ladder, a
    neutral outside the enumerable space, the mass gate's z past 6, a
    plausibility under the floor; the server's ``level_5b_facts``), or a
    setter of its formula's shape. The rules put such a row at 5b, so any
    count is a break. None where the run states no level or records no facts.
    """
    if _unread_on_level(frame, True):
        return reading()
    mine = _a_held_main(frame, True)
    if "a_level_5b_facts" not in mine.columns:
        return reading()
    recorded = mine[
        mine["a_level_5b_facts"].map(lambda one: one is not None and not _missing(one))
    ]
    if recorded.empty:
        return reading(None, 0)
    named = recorded["a_level_5b_facts"].map(lambda facts: bool(len(facts)))
    shapes = [
        _shape_setters(formula, adduct, listing)
        for formula, adduct, listing in zip(
            _column(recorded, "a_formula"),
            _column(recorded, "a_adduct"),
            _column(recorded, "a_listing"),
        )
    ]
    return reading(
        int((named | pd.Series(shapes, index=recorded.index)).sum()), len(recorded)
    )


# --- The identification level (step 5.8) -------------------------------------------


#: The levels a sample's run states (step 5.8), each read as a share on the card.
CARD_LEVELS = ("2c", "3c", "4a", "4b", "4c", "5a", "5b")


def _a_levelled_main(frame: pd.DataFrame) -> pd.DataFrame:
    """Engine A's committed monoisotopic rows that state a level: none on a
    run from before the level, or a ledger of an engine that states none. A
    bucket (``reagent``, ``NA``) is no level, so a TOF set, whose samples
    alone read NA, is read on none (MAS-1634)."""
    if "a_level" not in frame.columns:
        return frame.iloc[:0]
    main = _a_main(frame)
    return main[main["a_level"].notna() & ~main["a_level"].isin(BUCKETS)]


def level_share(frame: pd.DataFrame, level: str) -> dict:
    """The share of the committed monoisotopic rows that state ``level``.

    Over the rows that state one, so a set whose runs predate the level is
    not read rather than read as none at it.
    """
    rows = _a_levelled_main(frame)
    if rows.empty:
        return reading()
    return _share(rows["a_level"] == level)


#: The rule that holds a row below 4 (MAS-1634), as the head of its level
#: line names it (``level_evidence``, the contract's evidence string): the
#: level's rules write the rule that decided first, in peaky's order
#: (``level_rules.decide``). ``other`` is a line below 4 the card does not
#: know, so a line the rules write anew shows there, under no rule it is not.
LEVEL_HOLDS = (
    "competitors",
    "lowconf",
    "fluorine",
    "tof_ceiling",
    "radical",
    "not_enumerated",
    "veto",
    "chemistry_rule",
    "own_lines",
    "untestable",
    "reagent",
    "not_assessed",
    "no_level",
    "other",
)

#: What each hold says on the card.
LEVEL_HOLD_WORDS = {
    "competitors": "a competitor left in the window (5a)",
    "lowconf": "the lowconf ceiling (5a)",
    "fluorine": "the fluorine ceiling (5a)",
    "tof_ceiling": "a TOF ceiling (5a)",
    "radical": "the ceiling on a radical only the search names (5a)",
    "not_enumerated": "competitors no run enumerated (5a)",
    "veto": "a veto of the batch (5b)",
    "chemistry_rule": "a rule of implausible chemistry (5b)",
    "own_lines": "its own isotope lines (5b)",
    "untestable": "nothing testable (5b)",
    "reagent": "the reagent bucket",
    "not_assessed": "the NA bucket, not assessed",
    "no_level": "no calibrated window (no level)",
    "other": "a line the card does not know",
}

#: The holds a 5b row's line can name: the rows of the 5b split, which cover
#: every 5b row.
LEVEL_5B_HOLDS = ("veto", "chemistry_rule", "own_lines", "untestable", "other")

#: The heads of a line below 4 and the hold each names: a 5b rejection by its
#: first token in peaky's order (``why_codes_of``: the batch's vetoes, the
#: chemistry rule, the own lines' tests), nothing to enumerate or test, the 5a
#: competitors, a record-made row's competitors no run enumerated
#: (``identification_level.HAND_UNENUMERATED``), and each 5a ceiling
#: (``level_scale.CEILING_TEXT``; the lowconf one's head stops before its bar,
#: which the line names and a decision can move).
LEVEL_LINE_HEADS = (
    ("5b: rejected: the batch's ", "veto"),
    ("5b: rejected: implausible chemistry", "chemistry_rule"),
    ("5b: rejected: its own lines", "own_lines"),
    ("5b: untestable", "untestable"),
    ("5a: competitors left", "competitors"),
    ("5a: competitors not enumerated", "not_enumerated"),
    ("5a: the evidence is under ", "lowconf"),
    ("5a: the fluorine count", "fluorine"),
    ("5a: the committed reading's own mass", "tof_ceiling"),
    ("5a: the silicon count", "tof_ceiling"),
    ("5a: a radical only the formula search names", "radical"),
)


def level_hold(level, line) -> str:
    """The rule that holds a row at ``level`` below 4 (:data:`LEVEL_HOLDS`):
    a bucket or no level off the level itself, a 5a or a 5b off the head of
    its level line (:data:`LEVEL_LINE_HEADS`), and ``other`` where the head
    is none of them."""
    if _missing(level) or level == "":
        return "no_level"
    if level == "reagent":
        return "reagent"
    if level == NOT_ASSESSED:
        return "not_assessed"
    text = line if isinstance(line, str) else ""
    for head, hold in LEVEL_LINE_HEADS:
        if text.startswith(head):
            return hold
    return "other"


def _holds(rows: pd.DataFrame) -> pd.Series:
    """Each row's hold (:func:`level_hold`), off engine A's level and line."""
    return pd.Series(
        [
            level_hold(level, line)
            for level, line in zip(
                _column(rows, "a_level"), _column(rows, "a_level_evidence")
            )
        ],
        index=rows.index,
        dtype=object,
    )


def level_5b_hold(frame: pd.DataFrame, hold: str) -> dict:
    """The share of the committed monoisotopic rows at 5b that ``hold`` puts
    there (:data:`LEVEL_5B_HOLDS`): the first rule the row's line names, so
    the shares cover every 5b row.

    :param hold: One of :data:`LEVEL_5B_HOLDS`.
    """
    rows = _a_levelled_main(frame)
    if rows.empty:
        return reading()
    rows = rows[rows["a_level"] == "5b"]
    return _share(_holds(rows) == hold)


def _number(level) -> int | None:
    """A level's number, its first character; None for none, which a frame
    holds as NaN and so reads as neither 5 nor 4 or above."""
    text = str(level or "")
    return int(text[0]) if text[:1].isdigit() else None


def level_crossing(frame: pd.DataFrame, *, assigned: bool) -> dict:
    """Where the tier and the level cross (step 5.8, MAS-945).

    :param assigned: True for the share of the assigned rows that state a
        level 5, a mass; False for the share of the rows under assigned that
        state 4 or above, a formula. Each over the rows of that tier that
        state a level.
    """
    rows = _a_levelled_main(frame)
    if rows.empty:
        return reading()
    numbers = rows["a_level"].map(_number)
    if assigned:
        held = rows["a_tier"] == ASSIGNED
        return _share(numbers[held] == 5)
    under = rows["a_tier"] != ASSIGNED
    return _share(numbers[under] <= 4)


def level_counts(
    ledger: pd.DataFrame, radical: Callable[[str], bool | None] | None = None
) -> dict:
    """What a decoy arm's count reads of a ledger's levels: its committed
    monoisotopic rows that state a level, those at 4 or above, and of these
    the ones whose neutral is a radical (``radicals_at_4``, where ``radical``
    says which is). A bucket is no level: a TOF sample alone reads NA, and
    counts in none."""
    counts = {"levelled": 0, "at_4_or_above": 0}
    if radical is not None:
        counts["radicals_at_4"] = 0
    if "level" not in ledger.columns:
        return counts
    role = ledger["role"].fillna("unassigned")
    level = ledger["level"]
    rows = ledger[(role == ROLE_MAIN) & level.notna() & ~level.isin(BUCKETS)]
    held = rows[rows["level"].map(_number) <= 4]
    counts.update(levelled=int(len(rows)), at_4_or_above=int(len(held)))
    if radical is not None:
        named = held["assigned_formula"].map(radical)
        counts["radicals_at_4"] = int(named.eq(True).sum())
    return counts


# --- The level against the reference's (decision 39, MAS-1631) --------------------


def level_at_4_share(frame: pd.DataFrame, *, reference: bool = False) -> dict:
    """The share of an engine's monoisotopic rows that state a level which
    state one at 4 or above: engine A's, or the reference's (``reference``),
    on the samples that carry a reference run and on Mascope's scale. Not read
    where the engine states no level; a bucket is no level."""
    if reference:
        ref = with_reference(frame)
        levels = _b_levels(ref)[ref["b_role"] == ROLE_MAIN]
    else:
        levels = _column(_a_main(frame), "a_level")
    levels = levels[_levelled(levels)]
    if levels.empty:
        return reading()
    return _share(at_4_or_above(levels))


def radicals_at_4(frame: pd.DataFrame) -> dict:
    """Engine A's monoisotopic rows at level 4 or above whose neutral is a
    radical (``compare_runs.odd_electron_neutral``), of its rows there. The
    level's rules read one 4c at most, and the reference's search commits none,
    so it cannot confirm them (MAS-1634). Not read where no row states a
    level."""
    main = _a_main(frame)
    levels = _column(main, "a_level")
    if not _levelled(levels).any():
        return reading()
    held = main[at_4_or_above(levels)]
    return reading(int(_column(held, "a_odd_electron").eq(True).sum()), len(held))


#: The reference's levels the card reads as shares, on Mascope's scale: those
#: engine A's shares read (:data:`CARD_LEVELS`), and above them 2 or 3, a
#: named compound or a class.
REFERENCE_CARD_LEVELS = ("above_4",) + ("4a", "4b", "4c", "5a", "5b")


def reference_level_share(frame: pd.DataFrame, level: str) -> dict:
    """The share of the reference's levelled M0 rows at ``level`` on Mascope's
    scale (:func:`reference_level`), or at 2 or 3 for ``above_4``; over the
    samples that carry a reference run, and not read where it states none."""
    ref = with_reference(frame)
    levels = _b_levels(ref)[ref["b_role"] == ROLE_MAIN]
    levels = levels[_levelled(levels)]
    if levels.empty:
        return reading()
    if level == "above_4":
        return _share(levels.map(lambda one: _number(one) < LEVEL_FORMULA))
    return _share(levels == level)


def reference_not_assessed(frame: pd.DataFrame) -> dict:
    """The share of the reference's M0 rows that state a level or a bucket
    which state ``NA``: not assessed on the instrument class, as every
    per-file row of a TOF reads. Not read where it states nothing."""
    ref = with_reference(frame)
    stated = _column(ref, "b_engine_level")[ref["b_role"] == ROLE_MAIN]
    stated = stated[stated.map(lambda one: isinstance(one, str) and bool(one))]
    if stated.empty:
        return reading()
    return _share(stated == NOT_ASSESSED)


def reference_level_failed(frame: pd.DataFrame) -> dict:
    """The count of the reference's M0 rows whose level the detail read
    failed on (``compare_runs.reference_levels``), over its M0 rows."""
    ref = with_reference(frame)
    if ref.empty:
        return reading()
    main = ref[ref["b_role"] == ROLE_MAIN]
    failed = _column(main, "b_level_failed", False).map(_true)
    return reading(int(failed.sum()), len(main))


#: How engine A's level stands against the reference's on a peak both read as
#: the same formula through the same adduct and both level: the same level;
#: the same number and another letter; engine A's number the lower, the
#: stronger claim; the reference's number the lower.
LEVEL_AGAINST = ("same", "letter", "first_lower", "reference_lower")


def level_against_reference(frame: pd.DataFrame) -> dict[str, dict]:
    """Engine A's level against the reference's, on the peaks both commit the
    same formula on and both state a level on (:data:`LEVEL_AGAINST`), the
    reference's on Mascope's scale. Each a share of those peaks; not read
    where there is no such peak's level to read."""
    ref = with_reference(frame)
    if ref.empty or _unread_on_level(ref, True) or _unread_on_level(ref, True, "b"):
        return {key: reading() for key in LEVEL_AGAINST}
    same = ref[ref["verdict"] == SAME_FORMULA]
    mine, theirs = _column(same, "a_level"), _b_levels(same)
    both = _levelled(mine) & _levelled(theirs)
    mine, theirs = mine[both], theirs[both]
    a_number, b_number = mine.map(_number), theirs.map(_number)
    equal = mine == theirs
    return {
        "same": _share(equal),
        "letter": _share(~equal & (a_number == b_number)),
        "first_lower": _share(a_number < b_number),
        "reference_lower": _share(b_number < a_number),
    }


#: The tiers a decoy arm's committed rows are counted at, in the card's order.
DECOY_TIERS = (ASSIGNED, CANDIDATE, BELOW_ASSIGNABILITY)
#: The two ways an arm's rows are counted at each tier: its monoisotopic rows
#: (the main peaks), and those with their isotope lines.
DECOY_PARTS = ("main", "all")


def tier_count_names() -> list[str]:
    """The names of an arm's row counts, in the card's order: per tier of
    :data:`DECOY_TIERS` and per part of :data:`DECOY_PARTS`, then the
    committed rows they add up to."""
    return [
        f"{tier}_{part}"
        for tier in DECOY_TIERS + ("committed",)
        for part in DECOY_PARTS
    ]


def tier_counts(ledger: pd.DataFrame) -> dict:
    """A decoy arm's committed rows counted per tier: at assigned, candidate and
    below assignability, its main peaks (``<tier>_main``) and its rows with
    their isotope lines (``<tier>_all``); and every committed row, whatever its
    tier says (``committed_main``, ``committed_all``), which the tiers add up
    to. A committed row is a monoisotopic or an isotope-line row; a peak left
    unassigned, or read as the source's own, is none."""
    role = ledger["role"].fillna("unassigned")
    tier = ledger["tier"].fillna("unassigned")
    main = role == ROLE_MAIN
    committed = main | (role == ROLE_ISOTOPE)
    out = {}
    for one in DECOY_TIERS:
        at = tier == one
        out[f"{one}_main"] = int((main & at).sum())
        out[f"{one}_all"] = int((committed & at).sum())
    out["committed_main"] = int(main.sum())
    out["committed_all"] = int(committed.sum())
    return out


# --- What the detail read gives each row -----------------------------------------


def detail_failed(frame: pd.DataFrame) -> dict:
    """Committed rows whose detail read failed.

    The count of engine A's committed rows whose provenance the card could not
    read, over every committed row. Where it is above 0, a reading of
    :data:`DETAIL_METRICS` that meets its target is not read: the rows it left
    out could hold the miss.
    """
    if "a_detail_failed" not in frame.columns:
        return reading()
    committed = _a_committed(frame)
    return reading(int(committed["a_detail_failed"].map(_true).sum()), len(committed))


def provenance_columns(provenance: Mapping | None, formula: str | None = None) -> dict:
    """The card's columns from one committed row's provenance.

    :param provenance: The row's ``provenance`` (the detail read), or None.
    :param formula: The row's neutral, which the 5b rules ask of its fluorine.
    :return: ``a_reasons`` (whether it carries a tier reason),
        ``a_mass_gate_corroborated`` (whether the mass gate names a
        corroboration), ``a_absent_lines`` (how many asked lines of its
        predicted envelope are absent, None without the record) and
        ``a_unseparated`` (whether its peak is unseparated with no separated
        partner, None without the record) and ``a_series_anchor`` (whether a
        tier reason of its cites :data:`SERIES_ANCHOR`, G12's fourth escape).
    """
    if not isinstance(provenance, Mapping):
        return {
            "a_reasons": None,
            "a_mass_gate_corroborated": None,
            "a_absent_lines": None,
            "a_unseparated": None,
            "a_series_anchor": None,
            "a_level_5b_facts": None,
        }
    reasons = provenance.get("tier_reasons")
    gate = provenance.get("mass_gate") or {}
    envelope = provenance.get("predicted_envelope")
    separation = provenance.get("peak_separation")
    through = (provenance.get("cross_channel") or {}).get("separated_through")
    return {
        "a_reasons": isinstance(reasons, list) and len(reasons) > 0,
        "a_mass_gate_corroborated": bool(gate.get("corroborated_by")),
        "a_absent_lines": (
            sum(
                1
                for line in envelope.get("lines") or []
                if line.get("state") == "absent"
            )
            if isinstance(envelope, Mapping)
            else None
        ),
        "a_unseparated": (
            separation.get("separated") is False and not through
            if isinstance(separation, Mapping)
            else None
        ),
        "a_series_anchor": isinstance(reasons, list)
        and any(
            isinstance(reason, Mapping) and reason.get("rule") == SERIES_ANCHOR
            for reason in reasons
        ),
        "a_level_5b_facts": level_5b_facts_of(provenance, formula),
    }


#: The level's 5b rules a row's recorded facts name, as the server reads them
#: (``ledger_reads.level_5b_facts``, served as ``level_5b_facts``).
LEVEL_5B_RULES = (
    "contradicted_own_lines",
    "refuted_cf2_ladder",
    "outside_enumerable_space",
    "off_calibration",
    "plausibility_floor",
)


def _refuted_fluorine(facts: Mapping, formula: str | None) -> bool:
    """Whether a line refutes the CF2 ladder of a fluorine count in doubt: one
    the row's fluorine fact calls unconfirmed, of no perfluorocarboxylic acid.
    On any other row a refuted ladder is no rule of the level's (the server's
    ``fluorine_facts.read_fluorine``)."""
    return bool(
        (facts.get("fluorine") or {}).get("unconfirmed")
        and (facts.get("cf2_ladder") or {}).get("refuted_by")
        and not perfluoro_acid(parse_composition(str(formula or "")))
    )


def level_5b_facts_of(
    provenance: Mapping, formula: str | None = None
) -> list[str] | None:
    """The 5b rules a row's provenance names (:data:`LEVEL_5B_RULES`), as the
    server reads them off its facts; None on a row with no facts record."""
    facts = provenance.get("peak_facts")
    if not isinstance(facts, Mapping):
        return None
    lines = ((facts.get("isotope_lines") or {}).get("source")) or {}
    widened = (facts.get("competitors") or {}).get("widened") or {}
    z = provenance.get("mass_z")
    plausibility = provenance.get("plausibility")
    found = {
        "contradicted_own_lines": bool(lines.get("contradicted")),
        "refuted_cf2_ladder": _refuted_fluorine(facts, formula),
        "outside_enumerable_space": isinstance(widened, Mapping)
        and widened.get("admitted") is False,
        "off_calibration": isinstance(z, (int, float)) and abs(z) > 6.0,
        "plausibility_floor": isinstance(plausibility, (int, float))
        and plausibility < PLAUSIBILITY_FLOOR,
    }
    return [name for name in LEVEL_5B_RULES if found[name]]


#: The ledger's columns :func:`ledger_columns` reads: what the server flattens
#: off each row's provenance for the four columns :func:`provenance_columns`
#: derives from the detail read. A server from before them serves none.
LEDGER_RULE_RECORDS = (
    "tier_reason_rules",
    "mass_gate_corroborated",
    "envelope_absent_lines",
    "peak_unseparated",
)


def _missing(value) -> bool:
    """Whether a ledger cell holds no value: None, or NaN a frame put there."""
    return value is None or (isinstance(value, float) and np.isnan(value))


def ledger_columns(row: Mapping) -> dict:
    """The card's columns from one committed ledger row's flattened records.

    The same values :func:`provenance_columns` derives from the row's
    provenance, read off the columns the server flattens from it
    (:data:`LEDGER_RULE_RECORDS`), so a run is one paged read rather than one
    detail read per row. A row with no record reads as one with an empty
    provenance would: no tier reason, no corroboration, and None for the two
    records G13 and G14 count only where they exist.

    :param row: One ledger row, a mapping of its columns.
    """
    rules = row.get("tier_reason_rules")
    corroborated = row.get("mass_gate_corroborated")
    absent = row.get("envelope_absent_lines")
    unseparated = row.get("peak_unseparated")
    named = row.get("level_5b_facts")
    return {
        "a_reasons": isinstance(rules, (list, tuple, np.ndarray)) and len(rules) > 0,
        "a_mass_gate_corroborated": _true(corroborated),
        "a_absent_lines": None if _missing(absent) else int(absent),
        "a_unseparated": None if _missing(unseparated) else _true(unseparated),
        "a_series_anchor": isinstance(rules, (list, tuple, np.ndarray))
        and SERIES_ANCHOR in list(rules),
        "a_level_5b_facts": list(named)
        if isinstance(named, (list, tuple, np.ndarray))
        else None,
    }


# --- The decoy arms ----------------------------------------------------------------


#: What the card reads of each arm's pooled total (``compare_runs.decoy_rates``).
DECOY_READINGS = (
    ("held", "held_pct", "rows"),
    ("held_lt_350", "held_lt_350_pct", "rows_lt_350"),
    ("held_ge_350", "held_ge_350_pct", "rows_ge_350"),
    ("held_intensity", "held_intensity_pct", "rows"),
    ("new_ion", "new_ion_pct", "rows"),
)


#: The measurement model version a run from before its record is counted at
#: (``compare_runs.model_version``): such a run is no version 1.
MODEL_BEFORE = "before"
#: The versions a card always reads, so two cards hold the same rows; a version
#: a run states beyond them adds its own.
MODEL_VERSIONS = ("v1", "v2", MODEL_BEFORE)


def _versions(seen: Iterable[str]) -> list[str]:
    """:data:`MODEL_VERSIONS`, then any other version seen, in order."""
    return list(MODEL_VERSIONS) + sorted(set(seen) - set(MODEL_VERSIONS))


def model_readings(model_versions: Mapping[str, int] | None) -> dict[str, dict]:
    """How many of a column's samples were read off a run at each measurement
    model version (``model_v1``, ``model_v2``, ``model_before``), or nothing
    read where the counts are not given. Readings: no target."""
    if model_versions is None:
        return {f"model_{version}": reading() for version in MODEL_VERSIONS}
    return {
        f"model_{version}": reading(int(model_versions.get(version, 0)))
        for version in _versions(model_versions)
    }


def decoy_arm_readings(arm_total: Mapping) -> dict[str, dict]:
    """The decoy arm's readings: the share of its control's assigned rows (below
    and above m/z 350) and of their intensity the arm still holds at assigned,
    the rows it assigns on the control's reagent peaks, and on the adduct arm
    the share that are new ions. The one with a target is ``at_4_or_above``,
    on an Orbitrap (decision 44).

    A decoy reads its control's measurement model unchanged, so the held share
    is also read per model version of the controls (``held_model_v1``, ...: of
    the rows of the controls at that version, the share the arm holds), and
    the arms whose decoy states another version than its control are counted
    (``model_differs``), which should be none.

    :param arm_total: One arm's total over the set (``compare_runs.decoy_report``'s
        ``pooled`` entry).
    """
    control = arm_total.get("control") or {}
    decoy = arm_total.get("decoy") or {}
    out = {}
    for name, rate, base in DECOY_READINGS:
        if rate in arm_total:
            out[name] = reading(arm_total[rate], control.get(base))
    # MAS-1516: the arm's committed rows as counts per tier, so a move of one
    # row is read as one; an arm from before the counts reads none.
    for name in tier_count_names():
        if name in decoy:
            out[name] = reading(decoy[name])
    out["on_control_reagent"] = reading(
        decoy.get("on_control_reagent", 0), decoy.get("rows")
    )
    # Step 5.8: the share of the arm's committed rows that state a formula,
    # level 4 or above, expected near none on a shifted arm.
    if "at_4_or_above_pct" in arm_total:
        out["at_4_or_above"] = reading(
            arm_total["at_4_or_above_pct"], decoy.get("levelled")
        )
    if "radicals_at_4" in decoy:
        out["radicals_at_4"] = reading(
            decoy["radicals_at_4"], decoy.get("at_4_or_above")
        )
    if "by_model" in arm_total:
        by_model = arm_total["by_model"]
        for version in _versions(by_model):
            part = by_model.get(version) or {}
            out[f"held_model_{version}"] = reading(
                part.get("held_pct"), (part.get("control") or {}).get("rows", 0)
            )
        out["model_differs"] = reading(
            arm_total.get("model_differs", 0), arm_total.get("samples")
        )
    return out


# --- An authors' list --------------------------------------------------------------


def _level_formulas(frame: pd.DataFrame, prefix: str) -> set:
    """The distinct neutral formulas an engine commits as monoisotopic rows at
    level 4 or above: engine A's level, the reference's own on Mascope's scale
    (``b_engine_level``, as G2 on the level reads it)."""
    levels = _column(frame, "a_level") if prefix == "a" else _b_levels(frame)
    formula = frame[f"{prefix}_formula"]
    mine = (frame[f"{prefix}_role"] == ROLE_MAIN) & at_4_or_above(levels)
    return set(formula[mine & formula.notna()])


def _main_formulas(frame: pd.DataFrame, prefix: str, tiers: Iterable[str]) -> set:
    """The distinct neutral formulas an engine commits as monoisotopic rows at
    ``tiers``: engine A's tier, the reference's own (``b_engine_tier``, as G2
    reads it)."""
    tier = (
        _column(frame, "b_engine_tier").astype(str).str.lower()
        if prefix == "b"
        else frame["a_tier"]
    )
    formula = frame[f"{prefix}_formula"]
    mine = (frame[f"{prefix}_role"] == ROLE_MAIN) & tier.isin(list(tiers))
    return set(formula[mine & formula.notna()])


def truth_readings(
    sets: Iterable[tuple[pd.DataFrame, AbstractSet[str]]],
) -> dict[str, dict]:
    """Both engines read against an authors' published list of the set's
    neutral formulas.

    A set's list (its ``truth``) holds the formulas a study's authors assigned
    on the data, written as ``compare_runs.canonical`` writes the ledgers'
    formulas, element counts in a fixed order, so two spellings of one
    formula are one. Per engine three readings, over distinct formulas pooled
    over the set's samples: the share of its assigned monoisotopic formulas
    that the list holds, the share of the list it assigns, and the share of
    the list it commits at assigned or candidate. Engine A's tier is its own;
    the reference's is its own too (``b_engine_tier``), read on the samples
    that carry a reference run. With several sets, as in the pooled column,
    each set is read against its own list and the counts are added.

    A list is not exhaustive: the authors assigned what their study needed,
    so a formula off the list is not wrong, and a share of the list is not a
    recall. These are readings, never targets.

    On the level (decision 39), two more per engine: the share of its
    formulas at level 4 or above that the list holds (``held_level``), and
    the share of the list it states at 4 or above (``found_level``), each
    engine at its own level, the reference's on Mascope's scale. A set whose
    engine states no level adds nothing to them, and with no such set they
    are not read.

    :param sets: Per set, its frame and its list, which is never empty.
    """
    sets = list(sets)
    listed = sum(len(truth) for _, truth in sets)
    parts = ("held", "found", "found_candidate", "held_level", "found_level")
    counts = {f"{name}_{key}": [0, 0] for name in ("list", "ref_list") for key in parts}
    levelled = {"list": False, "ref_list": False}
    referenced = False
    for frame, truth in sets:
        sides = [("list", frame)]
        ref = with_reference(frame)
        if not ref.empty:
            referenced = True
            sides.append(("ref_list", ref))
        for name, rows in sides:
            prefix = "b" if name == "ref_list" else "a"
            assigned = _main_formulas(rows, prefix, [ASSIGNED])
            committed = _main_formulas(rows, prefix, [ASSIGNED, CANDIDATE])
            found = [
                ("held", len(assigned & truth), len(assigned)),
                ("found", len(truth & assigned), len(truth)),
                ("found_candidate", len(truth & committed), len(truth)),
            ]
            if not _unread_on_level(rows, True, prefix):
                levelled[name] = True
                at_4 = _level_formulas(rows, prefix)
                found += [
                    ("held_level", len(at_4 & truth), len(at_4)),
                    ("found_level", len(truth & at_4), len(truth)),
                ]
            for key, hit, n in found:
                counts[f"{name}_{key}"][0] += hit
                counts[f"{name}_{key}"][1] += n
    out = {"list_formulas": reading(listed)}
    for key, _, _ in TRUTH_METRICS[1:]:
        hit, n = counts[key]
        side = "ref_list" if key.startswith("ref_") else "list"
        if (side == "ref_list" and not referenced) or (
            key.endswith("_level") and not levelled[side]
        ):
            out[key] = reading()
        else:
            out[key] = reading(pct(hit, n), n)
    return out


def unread_truth_readings(truth: AbstractSet[str]) -> dict[str, dict]:
    """The list's readings on a column on which no sample was read: its size,
    and nothing else."""
    out = {key: reading() for key, _, _ in TRUTH_METRICS}
    out["list_formulas"] = reading(len(truth))
    return out


# --- Every metric of the card ------------------------------------------------------


#: The card's rows in order: key, label, unit. The decoy arms follow, one group
#: per arm the set reads. A reading on the tier that has one on the level
#: (decision 39) says "on the tier" and keeps its key; the one on the level
#: follows it, its key the tier's with ``_level``. The tier's are readings until
#: the tier leaves the user's view (MAS-1637). Of the level's, G5, G6, G7 and
#: the decoy arms' rows at 4 or above carry a target; the rest are readings
#: (decision 44, MAS-1654).
METRICS = (
    ("samples", "samples read", "count"),
    ("samples_skipped", "samples skipped: no ledger of the first engine", "count"),
    ("reference_samples", "of them with a reference run", "count"),
    ("model_v1", "of them read off a run at measurement model v1", "count"),
    ("model_v2", "of them read off a run at measurement model v2", "count"),
    ("model_before", "of them read off a run from before the model record", "count"),
    ("peaks", "peaks", "count"),
    ("assigned", "assigned monoisotopic rows", "count"),
    ("detail_failed", "committed rows whose detail read failed", "count"),
    ("ref_level_failed", "reference rows whose level read failed", "count"),
    ("G1", "G1 on the tier: assigned rows the reference does not confirm", "%"),
    ("G1_contradicts", "  G1: the reference reads another ion or no analyte", "%"),
    ("G1_split", "  G1: the same ion, another neutral and adduct", "%"),
    ("G1_silent", "  G1: the reference commits nothing", "%"),
    (
        "G1_level",
        "G1 on the level: rows at 4 or above the reference does not confirm",
        "%",
    ),
    (
        "G1_level_contradicts",
        "  G1 on the level: the reference reads another ion or no analyte",
        "%",
    ),
    ("G1_level_split", "  G1 on the level: the same ion, another neutral", "%"),
    ("G1_level_silent", "  G1 on the level: the reference commits nothing", "%"),
    ("G1_conditioned", "G1 on the tier over the rows the reference commits", "%"),
    (
        "G1_level_conditioned",
        "G1 on the level over the rows the reference commits an M0 on",
        "%",
    ),
    (
        "G2_formula",
        "G2 on the tier: reference Assigned peaks recovered, same formula",
        "%",
    ),
    ("G2_ion", "G2 on the tier: reference Assigned peaks recovered, same ion", "%"),
    (
        "G2_level_formula",
        "G2 on the level: reference peaks at 4 or above, same formula",
        "%",
    ),
    (
        "G2_level_formula_at_4",
        "  G2 on the level: the same formula, and at 4 or above",
        "%",
    ),
    ("G2_level_held", "  G2 on the level: the same formula, held below 4", "count"),
    *(
        (
            f"G2_level_held_{hold}",
            f"    on the level, held by {LEVEL_HOLD_WORDS[hold]}",
            "count",
        )
        for hold in LEVEL_HOLDS
    ),
    ("G2_level_ion", "G2 on the level: reference peaks at 4 or above, same ion", "%"),
    ("G3_N5", "G3 committed formulas with N >= 5", "%"),
    ("G3_carbon_free", "G3 carbon-free formulas", "count"),
    ("G3_carbon_free_untargeted", "G3 carbon-free formulas off the lists", "count"),
    ("G4", "G4 reference reagent peaks labelled reagent or artifact", "%"),
    ("G4a", "G4a of those, the ones that name an ion", "%"),
    ("G5", "G5 on the tier: reference Assigned peaks never searched", "count"),
    (
        "G5_level",
        "G5 on the level: reference peaks at 4 or above never searched",
        "count",
    ),
    ("G6", "G6 main peaks on reference isotopologues", "count"),
    ("G6_assigned", "G6 on the tier: of them at assigned", "count"),
    ("G6_level", "G6 on the level: of them at 4 or above", "count"),
    ("G7", "G7 on the tier: uncorroborated commits beyond 3 sigma", "count"),
    (
        "G7_level",
        "G7 on the level: uncorroborated rows at 4 or above beyond 3 sigma",
        "count",
    ),
    ("G8", "G8 untargeted isotopologue rows without an owner", "count"),
    ("MAD", "mass error of committed peaks, MAD", "ppm"),
    ("reasons", "committed rows carrying tier reasons", "%"),
    ("G9", "G9 on the tier: implausible assigned neutrals", "%"),
    ("G9_level", "G9 on the level: implausible neutrals at 4 or above", "%"),
    ("G10", "G10 source ions named", "%"),
    ("G11", "G11 on the tier: formate pseudo-acids at assigned", "%"),
    ("G11_committed", "G11 on the tier: at assigned plus candidate", "%"),
    ("G11_level", "G11 on the level: formate pseudo-acids at 4 or above", "%"),
    ("G12", "G12 on the tier: lone peaks", "count"),
    ("G12_level", "G12 on the level: lone peaks at 4 or above", "count"),
    ("G13", "G13 on the tier: absent lines", "count"),
    ("G14", "G14 on the tier: unseparated peaks", "count"),
    ("G15_level", "G15 on the level: rows at 4 or above a 5b rule names", "count"),
    ("level_2c", "level 2c: committed readings, one structure", "%"),
    ("level_3c", "level 3c: committed readings, one named compound", "%"),
    ("level_4a", "level 4a: committed readings, the split pinned and a fact", "%"),
    ("level_4b", "level 4b: committed readings, the neutral by exclusion", "%"),
    ("level_4c", "level 4c: committed readings, the ion's formula only", "%"),
    ("level_5a", "level 5a: committed readings, a competitor or a ceiling", "%"),
    ("level_5b", "level 5b: committed readings, rejected or untestable", "%"),
    *(
        (
            f"level_5b_{hold}",
            f"  5b: of them, {LEVEL_HOLD_WORDS[hold].removesuffix(' (5b)')}",
            "%",
        )
        for hold in LEVEL_5B_HOLDS
    ),
    ("level_assigned_at_5", "assigned readings at level 5", "%"),
    ("level_under_assigned_at_4", "readings under assigned at level 4 or above", "%"),
    ("level_at_4", "readings at level 4 or above", "%"),
    ("level_radicals_at_4", "  of those rows, radicals", "count"),
    ("ref_level_at_4", "reference readings at level 4 or above", "%"),
    ("ref_level_above_4", "  reference: level 2 or 3, a name or a class", "%"),
    ("ref_level_4a", "  reference: level 4a, the split pinned and a fact", "%"),
    ("ref_level_4b", "  reference: level 4b, the neutral by exclusion", "%"),
    ("ref_level_4c", "  reference: level 4c, the ion's formula only", "%"),
    ("ref_level_5a", "  reference: level 5a, rivals remain", "%"),
    ("ref_level_5b", "  reference: level 5b, refuted or untestable", "%"),
    ("ref_level_not_assessed", "  reference: not assessed on the instrument", "%"),
    ("level_same", "same formula, both levelled: the same level", "%"),
    ("level_letter", "  same formula: the same number, another letter", "%"),
    ("level_first_lower", "  same formula: the first engine's number lower", "%"),
    ("level_reference_lower", "  same formula: the reference's number lower", "%"),
)

#: The rows of a set that carries an authors' list (:func:`truth_readings`),
#: after :data:`METRICS` and before the decoy arms. No target names them: a
#: list is not exhaustive, so they are readings.
TRUTH_METRICS = (
    ("list_formulas", "authors' list: its formulas", "count"),
    ("list_held", "authors' list: assigned formulas it holds", "%"),
    ("list_found", "authors' list: its formulas assigned", "%"),
    (
        "list_found_candidate",
        "authors' list: its formulas at assigned or candidate",
        "%",
    ),
    ("list_held_level", "authors' list: formulas at 4 or above it holds", "%"),
    ("list_found_level", "authors' list: its formulas at 4 or above", "%"),
    (
        "ref_list_held",
        "authors' list: reference Assigned formulas it holds",
        "%",
    ),
    ("ref_list_found", "authors' list: its formulas the reference assigns", "%"),
    (
        "ref_list_found_candidate",
        "authors' list: its formulas at the reference's Assigned or Candidate",
        "%",
    ),
    (
        "ref_list_held_level",
        "authors' list: reference formulas at 4 or above it holds",
        "%",
    ),
    (
        "ref_list_found_level",
        "authors' list: its formulas the reference states at 4 or above",
        "%",
    ),
)

#: Every row the card can print, with its label and unit: :data:`METRICS`,
#: the series-lifted readings beside G12 (:data:`SERIES_LIFTED_METRICS`) and
#: the authors' lists' (:data:`TRUTH_METRICS`).
CARD_ROWS = METRICS + SERIES_LIFTED_METRICS + TRUTH_METRICS

#: The readings that read the reference run: a set with none is not marked on
#: them, where a set whose runs predate a record is marked "not read".
REFERENCE_METRICS = frozenset(
    {
        "G1",
        "G1_contradicts",
        "G1_split",
        "G1_silent",
        "G1_conditioned",
        "G2_formula",
        "G2_ion",
        "G4",
        "G4a",
        "G5",
        "G5_level",
        "G6",
        "G6_assigned",
        *(key for key, _, _ in SERIES_LIFTED_METRICS if key != "G12_series"),
        "ref_level_failed",
        "G1_level",
        "G1_level_contradicts",
        "G1_level_split",
        "G1_level_silent",
        "G1_level_conditioned",
        "G2_level_formula",
        "G2_level_formula_at_4",
        "G2_level_held",
        *(f"G2_level_held_{hold}" for hold in LEVEL_HOLDS),
        "G2_level_ion",
        "G6_level",
        "ref_level_at_4",
        *(f"ref_level_{level}" for level in REFERENCE_CARD_LEVELS),
        "ref_level_not_assessed",
        *(f"level_{key}" for key in LEVEL_AGAINST),
    }
)

#: The readings that leave out a row whose detail read failed, so that a failed
#: read can hide a miss on them. G7 is not one: it counts such a row against
#: itself.
DETAIL_METRICS = frozenset({"reasons", "G13", "G14", "G15_level"})

#: The labels of an arm's readings, after the arm's name.
DECOY_LABELS = {
    "held": "held at assigned",
    "held_lt_350": "held below m/z 350",
    "held_ge_350": "held from m/z 350",
    "held_intensity": "held intensity",
    "new_ion": "new ions",
    "on_control_reagent": "rows on the control's reagent peaks",
    "at_4_or_above": "committed rows at level 4 or above",
    "radicals_at_4": "of those rows, radicals",
    "model_differs": "decoys at another model version than their control",
    **{
        f"{tier}_{part}": (
            f"{tier.replace('_', ' ')} rows, "
            + ("main peaks" if part == "main" else "with isotope lines")
        )
        for tier in DECOY_TIERS + ("committed",)
        for part in DECOY_PARTS
    },
}

#: The decoy readings that are counts; every other one is a share.
DECOY_COUNTS = frozenset(
    {"on_control_reagent", "model_differs", "radicals_at_4", *tier_count_names()}
)


def decoy_label(name: str) -> str:
    """The label of an arm's reading, after the arm's name."""
    if name in DECOY_LABELS:
        return DECOY_LABELS[name]
    if name.startswith("held_model_"):
        version = name.removeprefix("held_model_")
        if version == MODEL_BEFORE:
            return "held at assigned, controls from before the model record"
        return f"held at assigned, controls at model {version}"
    return name


def decoy_key(arm: str, name: str) -> str:
    """A decoy reading's card key: ``decoy <arm> <reading>``."""
    return f"decoy {arm} {name}"


def unread_readings(
    skipped: int, truth: AbstractSet[str] | None = None
) -> dict[str, dict]:
    """The readings of a column on which no sample was read: none but the
    samples it read, none, and the ones it skipped, and its authors' list's
    size where it has one."""
    out = {key: reading() for key, _, _ in METRICS}
    out["samples"] = reading(0)
    out["samples_skipped"] = reading(skipped)
    if truth:
        out.update(unread_truth_readings(truth))
    return out


def card_readings(
    frame: pd.DataFrame,
    *,
    skipped: int = 0,
    source_ions: Mapping[str, tuple[Iterable[float], float]] | None = None,
    decoy_arms: Mapping[str, Mapping] | None = None,
    truth: Sequence[tuple[pd.DataFrame, AbstractSet[str]]] | None = None,
    model_versions: Mapping[str, int] | None = None,
) -> dict[str, dict]:
    """Every reading of one card column, in :data:`METRICS` order, then the
    authors' lists' readings where the column has any, then the arms.

    :param frame: The column's frame (one set, or every set pooled).
    :param skipped: How many of the column's samples were not read: no
        completed run of engine A, or an empty ledger.
    :param source_ions: Per sample, its profile's source ions and match window
        (:func:`g10_source_ions_named`).
    :param decoy_arms: The arms' totals over the column, by arm.
    :param truth: Per set of the column that carries an authors' list, its
        frame and its list (:func:`truth_readings`): one pair on a set's
        column, one per such set on the pooled one.
    :param model_versions: How many of the column's samples were read off a
        run at each measurement model version (:func:`model_readings`).
    """
    samples = frame["sample_item_id"].nunique() if len(frame) else 0
    reference = (
        frame.loc[
            frame["reference"].fillna(False).astype(bool), "sample_item_id"
        ].nunique()
        if "reference" in frame.columns and len(frame)
        else 0
    )
    parts = g1_parts(frame)
    level_parts = g1_parts(frame, on_level=True)
    recovered = g2_recovered(frame)
    level_recovered = g2_recovered(frame, on_level=True)
    out = {
        "samples": reading(samples),
        "samples_skipped": reading(skipped),
        "reference_samples": reading(reference),
        **model_readings(model_versions),
        "peaks": reading(len(frame)),
        "assigned": reading(len(_a_assigned_main(frame))),
        "detail_failed": detail_failed(frame),
        "ref_level_failed": reference_level_failed(frame),
        "G1": g1_unconfirmed(frame),
        "G1_contradicts": parts["contradicts"],
        "G1_split": parts["split"],
        "G1_silent": parts["silent"],
        "G1_level": g1_unconfirmed(frame, on_level=True),
        "G1_level_contradicts": level_parts["contradicts"],
        "G1_level_split": level_parts["split"],
        "G1_level_silent": level_parts["silent"],
        "G1_conditioned": g1_conditioned(frame),
        "G1_level_conditioned": g1_conditioned(frame, on_level=True),
        "G2_formula": recovered["formula"],
        "G2_ion": recovered["ion"],
        "G2_level_formula": level_recovered["formula"],
        "G2_level_formula_at_4": level_recovered["formula_at_4"],
        **{f"G2_level_{key}": one for key, one in g2_held_below_4(frame).items()},
        "G2_level_ion": level_recovered["ion"],
        "G3_N5": g3_nitrogen_rich(frame),
        "G3_carbon_free": g3_carbon_free(frame),
        "G3_carbon_free_untargeted": g3_carbon_free(frame, untargeted_only=True),
        "G4": g4_reagent_agreement(frame),
        "G4a": g4_reagent_agreement(frame, naming_an_ion=True),
        "G5": g5_unsearched(frame),
        "G5_level": g5_unsearched(frame, on_level=True),
        "G6": g6_main_on_isotopologue(frame),
        "G6_assigned": g6_main_on_isotopologue(frame, assigned_only=True),
        "G6_level": g6_main_on_isotopologue(frame, on_level=True),
        "G7": g7_uncorroborated_beyond_3(frame),
        "G7_level": g7_uncorroborated_beyond_3(frame, on_level=True),
        "G8": g8_ownerless(frame),
        "MAD": mass_error_mad(frame),
        "reasons": reason_coverage(frame),
        "G9": g9_implausible(frame),
        "G9_level": g9_implausible(frame, on_level=True),
        "G10": g10_source_ions_named(frame, source_ions or {}),
        "G11": g11_formate_pseudo_acids(frame),
        "G11_committed": g11_formate_pseudo_acids(frame, committed=True),
        "G11_level": g11_formate_pseudo_acids(frame, on_level=True),
        "G12": g12_lone_peaks(frame),
        **series_lifted(frame),
        "G12_level": g12_lone_peaks(frame, on_level=True),
        "G13": g13_absent_lines(frame),
        "G14": g14_unseparated(frame),
        "G15_level": g15_level_5b_rules(frame),
        **{f"level_{level}": level_share(frame, level) for level in CARD_LEVELS},
        **{f"level_5b_{hold}": level_5b_hold(frame, hold) for hold in LEVEL_5B_HOLDS},
        "level_assigned_at_5": level_crossing(frame, assigned=True),
        "level_under_assigned_at_4": level_crossing(frame, assigned=False),
        "level_at_4": level_at_4_share(frame),
        "level_radicals_at_4": radicals_at_4(frame),
        "ref_level_at_4": level_at_4_share(frame, reference=True),
        **{
            f"ref_level_{level}": reference_level_share(frame, level)
            for level in REFERENCE_CARD_LEVELS
        },
        "ref_level_not_assessed": reference_not_assessed(frame),
        **{f"level_{key}": one for key, one in level_against_reference(frame).items()},
    }
    if truth:
        out.update(truth_readings(truth))
    for arm, total in sorted((decoy_arms or {}).items()):
        for name, one in decoy_arm_readings(total).items():
            out[decoy_key(arm, name)] = one
    return out
