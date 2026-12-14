"""MS2 readings: which sub-formulas of a window ion fit a fragment peak, and
what the ion must have lost to make each of them.

A fragment of a singly charged precursor is an element-wise sub-formula of the
precursor ION (the charge stays on the fragment), and the difference is the
neutral the ion lost. Every peak of an MS2 spectrum is read against every ion
of its isolation window - the target and its co-isolates - with the same rules,
and a sub-formula is a reading only when its loss passes one test:

* DBE is affine in the element counts, so DBE(loss) = DBE(parent) -
  DBE(fragment) + 1. A loss between two ions of the same electron parity has an
  integer DBE (closed-shell); between ions of opposite parity a half-integer
  one (a radical).
* The loss must split into at most ``k_max`` molecules, not be ONE molecule:
  MS2 fragments are often second-generation. An ammonium adduct declusters and
  then dehydrates (loss H3N + H2O + H2O, DBE -2: no single molecule has it).
  k molecules each of DBE >= 0 sum to DBE(loss) + k - 1, so k >= 1 - DBE(loss)
  is a necessary bound that refuses the absurd ones (H8 needs four H2) before
  any search.
* The pieces come from an ordered library of common neutrals
  (:data:`CLOSED_SHELL_LOSSES`, :data:`RADICAL_LOSSES`) plus at most ONE
  unnamed remainder, which must be a plausible molecule on its own: integer
  DBE >= 0, Senior's second rule, and at least one H or halogen. The last
  clause keeps a bare-carbon "loss" out: C3H6NS+ fits C7H6NS+ minus C4 at
  -0.5 ppm in peaky's exploratory fixture, but the window also held C4H10NS2+,
  and that ion minus CH4S is the reading.

Loss names are formulas joined by ``' + '`` - never trivial names, never a
structure: ``C3H6O`` is a composition, whatever the reader thinks left.

Readings are ranked per (peak, parent) and never across parents: which window
ion made a fragment needs intensities across collision energies, which this
module does not see. :func:`read_fragments` reports, for every peak, every
parent that can explain it (``n_parents`` above 1 is composition-ambiguous).
:func:`ladder_gate` reads the readings of one window across its energies and
keeps a fourth loss piece only on a ladder.

The rules are peaky's (``peaky/ms2/subformula.py`` and ``readings.py``, peaky
PRs 78 and 80), ported with its known answers as tests, so the two engines read
one spectrum alike; ``libraries/tools/docs/ms2.md`` documents every rule and
threshold. Formulas are written in Mascope's notation (:func:`to_hill_order`,
15N as ``[15N]``); peaky's caret label ``^N`` is accepted on input and written
as ``[15N]``. A labelled atom is its own element, in masses and in counts: a
labelled-ammonium adduct loses H3[15N], 18.0236, which is neither H3N
(17.0265) nor H2O (18.0106).

Every peak given is read here. Harmonic ghosts and side lobes, centroids that
are no ions, are :mod:`.hygiene`'s: its ``read_window`` reads a window's
spectra with this module and makes each such peak one row with no formula
(``role`` ``'harmonic'`` or ``'satellite'``).

Pure: numpy and Mascope's formula layer only, no I/O. :mod:`.frame` builds a
DataFrame from the readings.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache

import numpy as np

from mascope_tools.composition.ms2.subformula import (
    _GRID_CACHE as _GRID_CACHE,
)
from mascope_tools.composition.ms2.subformula import (
    _LIB_INDEX,
    _LOSS_CACHE,
    _N_CLOSED,
    CLOSED_SHELL_LOSSES,
    DEFAULT_TOLERANCE,
    ELEMENTS,
    FRAGMENT_DBE_MIN_EVEN,
    FRAGMENT_DBE_MIN_ODD,
    FRAGMENT_SENIOR_MARGIN,
    GRID_MAX_ROWS,
    H_OR_HALOGEN,
    K_MAX_DEFAULT,
    K_MAX_LIMIT,
    LADDER_K,
    RADICAL_LOSSES,
    READING_TOLERANCE_MDA,
    READING_TOLERANCE_PPM,
    SENIOR_CAP_BASE,
    SENIOR_CAP_PER_ATOM,
    VALENCES,
    AnchorResidual,
    FragmentCandidate,
    LossDecomposition,
    MassOffset,
    Tolerance,
    _candidates,
    _check_grid_size,
    _check_k_max,
    _check_tolerance,
    _finite_number,
    _formula_of,
    _parent_grid,
    _parse_body,
    _resolve_parent,
    _vec,
    apply_offset,
    decompose_loss,
    format_ion,
    fragment_candidates,
    fragment_ok,
    ion_mz,
    ion_parity,
    mass_offset,
    parse_ion,
)
from mascope_tools.composition.ms2.subformula import (
    _LIB_NAMES as _LIB_NAMES,
)
from mascope_tools.composition.ms2.subformula import (
    _LIB_VEC as _LIB_VEC,
)
from mascope_tools.composition.ms2.subformula import (
    _VM2 as _VM2,
)
from mascope_tools.composition.ms2.subformula import (
    _decompose as _decompose,
)
from mascope_tools.composition.ms2.subformula import (
    _ion_key as _ion_key,
)
from mascope_tools.composition.ms2.subformula import (
    _remainder_ok as _remainder_ok,
)


__all__ = [
    "CLOSED_SHELL_LOSSES",
    "CORE_VERSION",
    "DEFAULT_TOLERANCE",
    "ELEMENTS",
    "FLAG_ROLES",
    "FRAGMENT_DBE_MIN_EVEN",
    "FRAGMENT_DBE_MIN_ODD",
    "FRAGMENT_SENIOR_MARGIN",
    "GRID_MAX_ROWS",
    "H_OR_HALOGEN",
    "K_MAX_DEFAULT",
    "K_MAX_LIMIT",
    "LADDER_K",
    "RADICAL_LOSSES",
    "READING_TOLERANCE_MDA",
    "READING_TOLERANCE_PPM",
    "ROLE_FRAGMENT",
    "ROLE_HARMONIC",
    "ROLE_PRECURSOR",
    "ROLE_SATELLITE",
    "ROLE_UNEXPLAINED",
    "ROLES",
    "SENIOR_CAP_BASE",
    "SENIOR_CAP_PER_ATOM",
    "VALENCES",
    "AnchorResidual",
    "FragmentCandidate",
    "LossDecomposition",
    "MassOffset",
    "Reading",
    "Tolerance",
    "apply_offset",
    "best_readings",
    "decompose_loss",
    "format_ion",
    "fragment_candidates",
    "fragment_ok",
    "ion_mz",
    "ion_parity",
    "ladder_gate",
    "mass_offset",
    "parse_ion",
    "read_fragments",
]

#: The composition core's version: what a reading made by this package was
#: made by. The readings route caches its readings under it, so a reading
#: cached by another version is never served. Raised whenever a rule, a
#: threshold, the loss library or the masses change what a reading, a flag or
#: a count says; ``test_ms2_hygiene`` pins the readings of peaky's public
#: fixtures to it and fails on such a change until it is raised.
CORE_VERSION = 1


# ---------------------------------------------------------------------------
# A whole spectrum x the window ions -> readings
# ---------------------------------------------------------------------------
#: The role of a reading row (:attr:`Reading.role`): a window ion's precursor,
#: a fragment, a peak no window ion reads, and the two peaks that are no ion at
#: all (:mod:`.hygiene`): an Orbitrap harmonic ghost and a side lobe.
ROLE_PRECURSOR = "precursor"
ROLE_FRAGMENT = "fragment"
ROLE_UNEXPLAINED = "unexplained"
ROLE_HARMONIC = "harmonic"
ROLE_SATELLITE = "satellite"
ROLES: tuple[str, ...] = (
    ROLE_PRECURSOR,
    ROLE_FRAGMENT,
    ROLE_UNEXPLAINED,
    ROLE_HARMONIC,
    ROLE_SATELLITE,
)
#: The roles of a flagged peak: one row with no formula (:mod:`.hygiene`).
FLAG_ROLES: tuple[str, ...] = (ROLE_HARMONIC, ROLE_SATELLITE)


@dataclass(frozen=True)
class Reading:
    """One row of a spectrum's readings: one (peak, parent, candidate), or the
    one row of a peak no parent explains or that is no ion.

    ``spectrum`` is the caller's key for the spectrum (an energy of a window).
    ``peak`` is the 0-based position of the peak in the input. ``rank`` 1 is the
    best within (spectrum, peak, parent), 0 an unexplained or a flagged row;
    ``n_candidates`` counts the readings within (spectrum, peak, parent),
    ``n_parents`` the parents with at least one reading of the peak.
    ``ladder_support`` is the earlier step a four-piece reading stands on
    (:func:`ladder_gate`), ``''`` otherwise. An unexplained row carries ``''`` in
    every text field but ``role``, 0 in every count, False in both flags and NaN
    in ``dbe`` and ``ppm``, so a filter on a flag or a piece count never picks it
    up as a reading.

    ``role`` is the row's: ``'precursor'`` for a precursor reading,
    ``'fragment'`` for any other reading, ``'unexplained'`` for a peak no window
    ion reads - all three follow from ``rank`` and ``is_precursor``, and are
    always written so, whatever was given - and ``'harmonic'`` or
    ``'satellite'`` for a peak :mod:`.hygiene` flags as no ion: one row laid out
    as an unexplained one, whose ``flag_note`` says what it is (``''`` on every
    other row).

    :raises ValueError: For a role that is not one of :data:`ROLES`, a flag role
        on a reading (rank above 0), or a ``flag_note`` on an unflagged row.
    """

    spectrum: str
    peak: int
    mz: float
    mz_cal: float
    intensity: float
    parent: str
    parent_ion: str
    formula: str
    parity: str
    dbe: float
    ppm: float
    loss: str
    loss_pieces: int
    loss_name: str
    unnamed_pieces: int
    radical_loss: bool
    is_precursor: bool
    rank: int
    n_candidates: int
    n_parents: int
    ladder_support: str = ""
    pieces: tuple[str, ...] = ()
    role: str = ""
    flag_note: str = ""

    def __post_init__(self) -> None:
        if self.rank > 0:
            read = ROLE_PRECURSOR if self.is_precursor else ROLE_FRAGMENT
        else:
            read = ROLE_UNEXPLAINED
        if self.role in FLAG_ROLES:
            if self.rank != 0:
                raise ValueError(
                    f"a {self.role} row is no reading: rank 0, got {self.rank}"
                )
            return
        if self.role and self.role not in ROLES:
            raise ValueError(
                f"role must be one of {', '.join(ROLES)}, got {self.role!r}"
            )
        if self.flag_note:
            raise ValueError(f"a flag_note on a {read} row")
        # written over what was given, so that dataclasses.replace of rank or
        # is_precursor keeps the role true
        object.__setattr__(self, "role", read)


def _unexplained(
    spectrum: str, peak: int, mz: float, mz_cal: float, intensity: float
) -> Reading:
    return Reading(
        spectrum,
        peak,
        mz,
        mz_cal,
        intensity,
        "",
        "",
        "",
        "",
        math.nan,
        math.nan,
        "",
        0,
        "",
        0,
        False,
        False,
        0,
        0,
        0,
    )


def _peak_arrays(peaks) -> tuple[np.ndarray, np.ndarray]:
    """-> (m/z, intensity) from a 1-D array-like of m/z, or from a mapping or a
    frame with an ``mz`` column and optionally ``intensity``."""
    if isinstance(peaks, Mapping) or hasattr(peaks, "columns"):
        if "mz" not in peaks:
            raise ValueError("peaks need an 'mz' column")
        mz = np.asarray(peaks["mz"], dtype=np.float64)
        inten = (
            np.asarray(peaks["intensity"], dtype=np.float64)
            if "intensity" in peaks
            else np.full(mz.shape, np.nan)
        )
    else:
        mz = np.asarray(peaks, dtype=np.float64)
        inten = np.full(mz.shape, np.nan)
    if mz.ndim > 1:
        # (mz, intensity) pairs or an (n, 2) centroid array: flattening would
        # read every intensity as one more m/z
        raise ValueError(
            f"peaks must be a 1-D array-like of m/z, got shape {mz.shape}; pass "
            f"a mapping or frame with 'mz' and 'intensity' columns instead"
        )
    mz, inten = mz.reshape(-1), inten.reshape(-1)
    if len(inten) != len(mz):
        raise ValueError("peaks' 'mz' and 'intensity' differ in length")
    if not np.isfinite(mz).all() or (mz <= 0).any():
        raise ValueError("every peak m/z must be finite and positive")
    return mz, inten


def _window_ions(window_ions) -> list[tuple[str, str, tuple, int]]:
    """-> [(label, ion formula, key, charge)] in the order given."""
    if isinstance(window_ions, str):
        items = [(window_ions, window_ions)]
    elif isinstance(window_ions, Mapping):
        items = [(str(k), v) for k, v in window_ions.items()]
    elif isinstance(window_ions, Sequence):
        items = [(str(p), p) for p in window_ions]
    else:
        raise ValueError(
            f"window ions must be an ion formula, a sequence of them or a mapping "
            f"label -> ion formula, got {type(window_ions).__name__}"
        )
    if not items:
        raise ValueError("no window ions given")
    labels = [label for label, _ in items]
    if len(set(labels)) != len(labels):
        raise ValueError(f"duplicate window ion labels: {labels}")
    out = []
    seen: dict[str, str] = {}
    for label, ion in items:
        pkey, charge = _resolve_parent(ion)
        formula = format_ion(dict(pkey), charge)
        # one ion under two labels or spellings would be read as two parents
        # (n_parents 2): composition cannot tell isomers apart, so it is a mistake
        if formula in seen:
            raise ValueError(
                f"duplicate window ion {formula}: labels {seen[formula]!r} and "
                f"{label!r}"
            )
        seen[formula] = label
        _check_grid_size(pkey, charge)  # refused up front, peaks or not
        out.append((label, formula, pkey, charge))
    if len({charge for *_, charge in out}) > 1:
        raise ValueError("window ions of both polarities in one window")
    return out


def read_fragments(
    peaks,
    window_ions,
    *,
    k_max: int = K_MAX_DEFAULT,
    tolerance: Tolerance = DEFAULT_TOLERANCE,
    offset_ppm: float = 0.0,
    allow_radical: bool = True,
    spectrum: str = "",
) -> tuple[Reading, ...]:
    """Read every peak of one MS2 spectrum against every ion of its isolation window.

    This is the COMPOSITION test only: a peak readable from two window ions
    keeps both readings (``n_parents`` 2); picking one needs intensities across
    collision energies and is not done here. Every window ion's sub-formula
    grid is size-checked before any peak.

    The readings come in input peak order, then window ion order as given,
    then rank. A peak no window ion explains still gets one row, so every input
    peak is in the output. ``mz_cal`` = ``apply_offset(mz, offset_ppm)`` is the
    axis every candidate is judged on. Without intensities ``intensity`` is NaN.

    :param peaks: A 1-D array-like of m/z, or a mapping or a frame with an
        ``mz`` column and optionally ``intensity``. 2-D input raises.
    :param window_ions: One ion formula, a sequence of them (labelled by
        themselves), or a mapping label -> ion formula: the target plus the
        co-isolated window ions.
    :param k_max: The most pieces a loss may split into.
    :param tolerance: The reading window.
    :param offset_ppm: The spectrum's constant-ppm axis offset
        (:func:`mass_offset`).
    :param allow_radical: Whether a radical loss is a reading.
    :param spectrum: The caller's key for this spectrum, carried on every row
        (:func:`ladder_gate` reads one window's spectra together).
    :raises ValueError: For malformed peaks, window ions, ``k_max``, tolerance or
        offset, and for one window ion given twice (under two labels or two
        spellings of one ion).
    """
    tolerance = _check_tolerance(tolerance)
    k_max = _check_k_max(k_max)
    offset_ppm = _finite_number("offset_ppm", offset_ppm)
    if not isinstance(spectrum, str):
        raise ValueError(f"spectrum must be a string, got {spectrum!r}")
    mz, inten = _peak_arrays(peaks)
    ions = _window_ions(window_ions)
    if not len(mz):
        return ()
    # each grid once per call, not once per peak: a window of more ions than
    # the grid cache holds would rebuild every grid at every peak
    parents = [
        (label, ion, _parent_grid(pkey, charge), charge)
        for label, ion, pkey, charge in ions
    ]
    mz_cal = apply_offset(mz, offset_ppm)
    out: list[Reading] = []
    for i in range(len(mz)):
        m, mc, it = float(mz[i]), float(mz_cal[i]), float(inten[i])
        per_ion = [
            (
                label,
                ion,
                _candidates(grid, charge, mc, tolerance, k_max, bool(allow_radical)),
            )
            for label, ion, grid, charge in parents
        ]
        n_parents = sum(1 for *_, cands in per_ion if cands)
        if n_parents == 0:
            out.append(_unexplained(spectrum, i, m, mc, it))
            continue
        for label, ion, cands in per_ion:
            for rank, c in enumerate(cands, start=1):
                out.append(
                    Reading(
                        spectrum,
                        i,
                        m,
                        mc,
                        it,
                        label,
                        ion,
                        c.formula,
                        c.parity,
                        c.dbe,
                        c.ppm,
                        c.loss,
                        c.loss_pieces,
                        c.loss_name,
                        c.unnamed_pieces,
                        c.radical_loss,
                        c.is_precursor,
                        rank,
                        len(cands),
                        n_parents,
                        "",
                        c.pieces,
                    )
                )
    return tuple(out)


def best_readings(readings: Iterable[Reading]) -> tuple[Reading, ...]:
    """The rank-1 reading of every (spectrum, peak, parent) plus the unexplained
    and flagged rows: one row per peak and explaining parent, in the input
    order."""
    return tuple(r for r in readings if r.rank == 1 or r.n_candidates == 0)


# ---------------------------------------------------------------------------
# The ladder gate on a fourth loss piece
# ---------------------------------------------------------------------------
@lru_cache(maxsize=_LOSS_CACHE)
def _loss_vec(formula: str) -> tuple[int, ...]:
    return tuple(int(n) for n in _vec(_parse_body(formula, f"loss {formula!r}")))


def _one_molecule(vec: np.ndarray) -> bool:
    """Is this count vector ONE named closed-shell library molecule - what
    :func:`decompose_loss` reads in a single piece, with no unnamed remainder
    and no radical?"""
    if (vec < 0).any() or not vec.any():
        return False
    i = _LIB_INDEX.get(tuple(int(n) for n in vec))
    return i is not None and i < _N_CLOSED


def _ladder_step(
    loss: str, pieces: Sequence[str], steps: set[tuple[int, ...]]
) -> np.ndarray | None:
    """The read step (a count vector of ``steps``) a reading of ``loss`` stands
    on, or None: a read step that is this loss minus ONE named closed-shell
    library molecule (:func:`_one_molecule`). First the pieces its
    decomposition prints that are one, in that order (``ladder_support`` names
    the first that finds a step); then any read step one such molecule back, the
    steps in the axis's lexicographic order. The printed decomposition is one of
    several of the same loss and need not hold the piece the ladder took:
    CH11NO5 prints as H3N + CH4O + H2O2 + H2O2, with no H2O, while the step one
    H2O back (CH9NO4) is read. Nor is every printed piece a step: an unnamed
    remainder or a radical (OH) is no molecule the chain lost."""
    # a step is a read loss: never empty, no count negative
    whole = np.array(_loss_vec(loss), dtype=np.int64)
    for piece in pieces:
        piece_vec = np.array(_loss_vec(piece), dtype=np.int64)
        prev = whole - piece_vec
        if tuple(prev.tolist()) in steps and _one_molecule(piece_vec):
            return prev
    for step in sorted(steps):
        prev = np.array(step, dtype=np.int64)
        if _one_molecule(whole - prev):
            return prev
    return None


def _rerank(rows: Sequence[Reading], keep: Sequence[bool]) -> tuple[Reading, ...]:
    """Keep the rows ``keep`` marks and re-rank: ``rank`` and ``n_candidates``
    within (spectrum, peak, parent), ``n_parents`` within (spectrum, peak). A
    peak whose every reading was dropped becomes ONE unexplained row, at the
    place its first row held; the order of everything else is kept."""
    if all(keep):
        return tuple(rows)
    groups: dict[tuple[str, int], list[int]] = {}
    for i, r in enumerate(rows):
        groups.setdefault((r.spectrum, r.peak), []).append(i)
    out: list[Reading] = []
    for idx in groups.values():
        kept = [rows[i] for i in idx if keep[i]]
        if not kept:
            first = rows[idx[0]]
            out.append(
                _unexplained(
                    first.spectrum, first.peak, first.mz, first.mz_cal, first.intensity
                )
                if first.rank
                else first
            )
            continue
        if any(r.rank > 0 for r in kept):
            size: dict[str, int] = {}
            for r in kept:
                size[r.parent] = size.get(r.parent, 0) + 1
            seen: dict[str, int] = {}
            ranked = []
            for r in kept:
                seen[r.parent] = seen.get(r.parent, 0) + 1
                ranked.append(
                    replace(
                        r,
                        rank=seen[r.parent],
                        n_candidates=size[r.parent],
                        n_parents=len(size),
                    )
                )
            kept = ranked
        out.extend(kept)
    return tuple(out)


def _check_row_order(rows: Sequence[Reading]) -> None:
    """Refuse rows that are not :func:`read_fragments`' own order: each (spectrum,
    peak) together and at one m/z, an unexplained row alone, and the ranks of
    each (spectrum, peak, parent) 1, 2, ... in row order. Spectra that share a
    ``spectrum`` key, or a table re-sorted by ppm or intensity, would otherwise
    be read with the wrong steps and re-ranked across spectra."""
    done: set[tuple[str, int]] = set()
    group: tuple[str, int] | None = None
    mz = math.nan
    ranks: dict[str | None, int] = {}  # parent -> last rank; None: unexplained
    for r in rows:
        key = (r.spectrum, r.peak)
        if key != group:
            if key in done:
                raise ValueError(
                    f"ladder_gate: the rows of spectrum {r.spectrum!r} peak "
                    f"{r.peak} are not together; give each spectrum its own "
                    f"spectrum key and keep read_fragments' row order"
                )
            if group is not None:
                done.add(group)
            group, mz, ranks = key, r.mz, {}
        elif r.mz != mz:
            raise ValueError(
                f"ladder_gate: spectrum {r.spectrum!r} peak {r.peak} has two m/z, "
                f"{mz!r} and {r.mz!r}; give each spectrum its own spectrum key"
            )
        if r.rank == 0 or None in ranks:
            if ranks:
                raise ValueError(
                    f"ladder_gate: spectrum {r.spectrum!r} peak {r.peak} has an "
                    f"unexplained row beside readings; give each spectrum its own "
                    f"spectrum key"
                )
            ranks[None] = 0
            continue
        expected = ranks.get(r.parent, 0) + 1
        if r.rank != expected:
            raise ValueError(
                f"ladder_gate: spectrum {r.spectrum!r} peak {r.peak} parent "
                f"{r.parent!r} has rank {r.rank} where {expected} belongs; keep "
                f"read_fragments' row order"
            )
        ranks[r.parent] = r.rank


def ladder_gate(
    readings: Iterable[Reading], *, k: int = LADDER_K
) -> tuple[Reading, ...]:
    """Keep a ``k``-piece reading only when the same window ion's step before it
    is read, at any spectrum of the readings (one window, every energy).

    The step is a reading of the same ``parent`` that is first among the
    non-precursor readings of its (spectrum, peak, parent) with at most ``k`` -
    1 pieces - what ``k_max`` ``k`` - 1 would rank first - and whose loss is this
    loss minus ONE named closed-shell library molecule, printed among this
    reading's pieces or not; an unnamed remainder or a radical is no step.
    ``ladder_support`` records that step's loss (the first printed piece, in
    the decomposition's order, that is one and finds one; else the first such
    step). Readings above ``k`` pieces are dropped, every other reading is kept
    as it is, and the readings are re-ranked; a four-piece reading never
    supports another, and neither does a flagged peak (:mod:`.hygiene`), which
    is no reading.

    The readings must hold ONE window, read at ``k_max`` >= ``k``
    (:func:`read_fragments` with ``k_max=LADDER_K``, once per spectrum, each
    with its own ``spectrum`` key, or :func:`.hygiene.read_window`), in
    :func:`read_fragments`' row order. An
    ammonium adduct of a polyol walks a chain - [M+NH4]+ loses NH3 and then
    water step by step - whose fourth step (NH3 + 3 H2O, DBE -3) needs four
    molecules in any library; the gate admits it only when its previous step is
    observed.

    :raises ValueError: For ``k`` outside 2 to :data:`K_MAX_LIMIT`, and for rows
        out of :func:`read_fragments`' order: a (spectrum, peak) that comes back
        after another or carries two m/z, an unexplained row beside readings,
        or ranks of a (spectrum, peak, parent) that are not 1, 2, ... in order.
        Two spectra under one ``spectrum`` key, or a table re-sorted before the
        gate, are refused rather than read wrong.
    """
    k = _check_k_max(k, lowest=2)
    rows = tuple(readings)
    if not rows:
        return rows
    _check_row_order(rows)
    # each window ion's read steps as count vectors (never strings): the first
    # <= k-1-piece non-precursor reading of each (spectrum, peak, parent)
    steps: dict[str, set[tuple[int, ...]]] = {}
    first_seen: set[tuple[str, int, str]] = set()
    for r in rows:
        if r.rank > 0 and r.loss_pieces <= k - 1 and not r.is_precursor:
            key = (r.spectrum, r.peak, r.parent)
            if key not in first_seen:
                first_seen.add(key)
                steps.setdefault(r.parent, set()).add(_loss_vec(r.loss))
    keep = [r.rank == 0 or r.loss_pieces < k for r in rows]
    out = list(rows)
    for i, r in enumerate(rows):
        if r.rank > 0 and r.loss_pieces == k:
            # a reading rebuilt from a table carries its pieces in loss_name
            pieces = r.pieces or tuple(r.loss_name.split(" + "))
            prev = _ladder_step(r.loss, pieces, steps.get(r.parent, set()))
            if prev is not None:
                keep[i] = True
                out[i] = replace(r, ladder_support=_formula_of(prev))
    return _rerank(out, keep)
