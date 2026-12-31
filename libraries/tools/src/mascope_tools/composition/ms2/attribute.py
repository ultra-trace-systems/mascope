"""Which window ion made each MS2 fragment: composition, then the intact test.

Pure, on the readings of ONE isolation window across its energies
(:func:`.hygiene.read_window`, then :func:`.readings.ladder_gate`): no I/O. The
readings say which window ions CAN make a peak (``n_parents``); this module
decides, per fragment, which of them did, as far as the spectra say, and no
further. No least-squares deconvolution: with two or three window ions and five
or six energies a fit has as many unknowns as points, and it would hand back a
number for a fragment the data cannot attribute.

:func:`attribute_window` runs the steps in order:

1. :func:`peak_roles`: one row per (spectrum, peak) and its role. A peak
   :mod:`.hygiene` flags (a harmonic ghost, a side lobe) is no fragment and is
   out of the TIC.
2. :func:`merge_fragment_peaks`: one name per physical fragment across the
   energies.
3. :func:`intensity_matrices`, the TIC and :func:`absent_ions`: a named ion
   the sample lacks decides nothing and takes nothing.
4. :func:`candidates_across`: the window ions that read a fragment as a formula
   within the reading window of its signal-weighted m/z (:func:`fragment_mz`),
   an organic reading outranking a carbon-poor polyoxy one.
5. :func:`attribute_fragments`: one candidate takes it; several go to the
   intact test, the mass-balance guard, else a split by :func:`share_weights`.
6. :func:`branching`: what each ion gave each fragment, per energy.

The rules and every threshold are in ``libraries/tools/docs/ms2.md``, section
12. They are peaky's (``peaky/ms2/attribute.py``, peaky PRs 80 and 84), ported
with peaky's known answers as tests (``tests/test_ms2_attribute.py``).
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from mascope_tools.composition.ms2.frame import (
    ATTRIBUTION_COLUMNS,
    BRANCHING_COLUMNS,
    FRAGMENTS_COLUMNS,
    ROLES_COLUMNS,
    readings_frame,
    table_frame,
)
from mascope_tools.composition.ms2.readings import (
    FLAG_ROLES,
    ROLE_FRAGMENT,
    ROLE_PRECURSOR,
    ROLE_UNEXPLAINED,
)
from mascope_tools.composition.ms2.subformula import (
    DEFAULT_TOLERANCE,
    Tolerance,
    ion_mz,
    parse_ion,
)


#: A candidate still at >= this share of its lowest-energy TIC fraction where
#: the fragment appears has not fragmented: a margin over the scatter of an ion
#: that does not fragment (an intact precursor wanders about +-2 % between
#: energies), not a fit.
INTACT_FRACTION = 0.98
#: A branching sum above this is flagged: the products of an ion grew by more
#: than it lost. 5 % over 1 is room for the averaged spectra's noise.
BRANCHING_FLAG = 1.05
#: The intact test moves a fragment's onset to the first energy at which every
#: candidate reads it only when what some of them read before it is a stray: at
#: most this share of the fragment's TIC fraction at that energy, at every
#: earlier energy.
ONSET_STRAY_SHARE = 0.05
#: A carbon-poor polyoxy composition: at most this many C, at least
#: :data:`POLYOXY_MIN_O` O, nothing but C, H, N, [15N] and O.
POLYOXY_MAX_C = 1
POLYOXY_MIN_O = 4
_POLYOXY_ELEMENTS = frozenset({"C", "H", "N", "[15N]", "O"})

BASIS_COMPOSITION = "composition"
BASIS_INTACT = "intact test"
BASIS_AMBIGUOUS = "ambiguous"
#: A fragment only named ions the sample lacks can make: no window ion takes it
#: (call ``''``, every weight 0).
BASIS_ABSENT = "absent only"
BASES: tuple[str, ...] = (
    BASIS_COMPOSITION,
    BASIS_INTACT,
    BASIS_AMBIGUOUS,
    BASIS_ABSENT,
)
#: Where a fragment's weights came from: one candidate, the intact test, the
#: parts of a split (:func:`share_weights`), an equal split, or none
#: (:data:`BASIS_ABSENT`).
WEIGHT_SOURCES: tuple[str, ...] = (
    "composition",
    "intact test",
    "ms2 survivors",
    "ms2 survivors + ms1 window",
    "ms2 survivors + ms2 first seen",
    "ms2 survivors + ms2 first seen + ms1 window",
    "ms2 first seen",
    "ms1 window",
    "equal",
    "none",
)
_ABSENT_SAID = "in no MS2 spectrum of the window nor in the MS1 window"


# ---------------------------------------------------------------------------
# Peaks and fragments
# ---------------------------------------------------------------------------
def fragment_key(formulas: Sequence[str]) -> str:
    """A fragment's name: its formula when every window ion that reads it reads
    it as one formula (the usual case), else the formulas, sorted and joined by
    ``' | '``."""
    return " | ".join(sorted(set(formulas)))


def _readings(readings) -> pd.DataFrame:
    if isinstance(readings, pd.DataFrame):
        return readings
    return readings_frame(readings)


def _peak_row(g: pd.DataFrame, pos: Mapping[str, int]) -> tuple[str, ...]:
    """(role, ion, key, candidates, formulas, losses) of one peak's rows."""
    r0 = g.iloc[0]
    flag = r0.get("role", "")
    if isinstance(flag, str) and flag in FLAG_ROLES:
        return flag, "", "", "", "", ""
    best = g[g["rank"] == 1]
    best = best.sort_values("parent", key=lambda s: s.map(pos), kind="stable")
    prec = best[best["is_precursor"].astype(bool)]
    if len(prec):
        ion = str(prec["parent"].iloc[0])
        return ROLE_PRECURSOR, ion, "", ";".join(dict.fromkeys(prec["parent"])), "", ""
    if not len(best):
        return ROLE_UNEXPLAINED, "", "", "", "", ""
    parents, formulas = list(best["parent"]), list(best["formula"])
    return (
        ROLE_FRAGMENT,
        "",
        fragment_key(formulas),
        ";".join(parents),
        "; ".join(f"{p}: {f}" for p, f in zip(parents, formulas)),
        "; ".join(f"{p}: {n}" for p, n in zip(parents, best["loss_name"])),
    )


def peak_roles(readings, order: Sequence[str] | None = None) -> pd.DataFrame:
    """One row per (spectrum, peak) of a window's readings, with its role.

    ``'precursor'`` (``ion``: the window ion it is the precursor of - a
    precursor reading wins over any fragment reading of the same peak;
    ``candidates``: every window ion whose rank-1 precursor reading it is, and
    ``ion`` the first of them), ``'fragment'`` (``key``: :func:`fragment_key` of
    the rank-1 formulas; ``candidates``: the window ions that read it;
    ``formulas`` / ``losses``: each one's rank-1 formula / loss, as
    ``'ion: formula; ...'``, in the same order), ``'unexplained'``, or the flag
    of a peak :mod:`.hygiene` flags (``'harmonic'``, ``'satellite'``): no ion,
    no fragment, out of the TIC.

    :param readings: The readings (:class:`~.readings.Reading` rows, or their
        frame, :func:`~.frame.readings_frame`).
    :param order: The window order (the target first, then the co-isolates);
        the ions the readings name and it does not follow it, in the order
        they first appear.
    :returns: The columns of :data:`~.frame.ROLES_COLUMNS`. A fragment's key is
        its spectrum's: :func:`merge_fragment_peaks` names one physical
        fragment once across the window.
    """
    rd = _readings(readings)
    rows = []
    if len(rd):
        seen = list(dict.fromkeys(rd.loc[rd["parent"] != "", "parent"]))
        pos = {p: i for i, p in enumerate(dict.fromkeys([*(order or ()), *seen]))}
        for (spectrum, peak), g in rd.groupby(["spectrum", "peak"], sort=False):
            r0 = g.iloc[0]
            role, ion, key, cands, forms, losses = _peak_row(g, pos)
            rows.append(
                {
                    "spectrum": spectrum,
                    "peak": int(peak),
                    "mz": r0["mz"],
                    "mz_cal": r0["mz_cal"],
                    "intensity": r0["intensity"],
                    "role": role,
                    "ion": ion,
                    "key": key,
                    "candidates": cands,
                    "formulas": forms,
                    "losses": losses,
                }
            )
    return table_frame(rows, ROLES_COLUMNS)


def _links(
    fr: list[int],
    mz: Mapping[int, float],
    keys: Mapping[int, list[str]],
    skip: set[int],
    tolerance: Tolerance,
) -> list[tuple[int, int]]:
    """The candidate links among the fragment peaks not in ``skip``: a shared
    rank-1 formula (neighbours in m/z among the peaks that read it), then m/z
    within the reading window (every such pair); each kind shortest first."""

    def gap(e: tuple[int, int]) -> tuple[float, tuple[int, int]]:
        d = abs(mz[e[0]] - mz[e[1]])
        return (d if math.isfinite(d) else math.inf), e

    by_formula: dict[str, list[int]] = {}
    for i in fr:
        if i not in skip:
            for f in keys[i]:
                by_formula.setdefault(f, []).append(i)
    f_links = set()
    for members in by_formula.values():
        ms = sorted(members, key=lambda i: (_finite_or_inf(mz[i]), i))
        f_links.update((min(a, b), max(a, b)) for a, b in zip(ms[:-1], ms[1:]))
    finite = sorted(
        (i for i in fr if i not in skip and math.isfinite(mz[i])),
        key=lambda i: (mz[i], i),
    )
    m_links = set()
    for k, a in enumerate(finite):
        for b in finite[k + 1 :]:
            if mz[b] - mz[a] > tolerance.window_da(max(mz[a], mz[b])):
                break
            m_links.add((min(a, b), max(a, b)))
    return sorted(f_links, key=gap) + sorted(m_links - f_links, key=gap)


def _finite_or_inf(x: float) -> float:
    return x if math.isfinite(x) else math.inf


def _clash(a: dict, b: dict, tolerance: Tolerance) -> bool:
    """Two groups' peaks, ``{spectrum: (lowest, highest m/z)}``: does one
    spectrum hold a peak of each more than the reading window apart?"""
    for s, (lo_a, hi_a) in a.items():
        if s in b:
            lo_b, hi_b = b[s]
            if max(hi_a - lo_b, hi_b - lo_a) > tolerance.window_da(max(hi_a, hi_b)):
                return True
    return False


def _union(fr, mz, spec, links, tolerance):
    """Single linkage over ``links`` under the cannot-link: -> (root of a peak,
    each root's reach, the links refused)."""
    parent = {i: i for i in fr}
    reach = {i: _span(i, mz, spec) for i in fr}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    refused = []
    for a, b in links:
        ra, rb = root(a), root(b)
        if ra == rb:
            continue
        if _clash(reach[ra], reach[rb], tolerance):
            refused.append((a, b))
            continue
        keep, gone = min(ra, rb), max(ra, rb)
        parent[gone] = keep
        merged = dict(reach[keep])
        for s, (lo, hi) in reach[gone].items():
            lo0, hi0 = merged.get(s, (lo, hi))
            merged[s] = (min(lo, lo0), max(hi, hi0))
        reach[keep] = merged
        del reach[gone]
    return root, reach, refused


def _span(i: int, mz: Mapping[int, float], spec: Mapping[int, str]) -> dict:
    return {spec[i]: (mz[i], mz[i])} if math.isfinite(mz[i]) else {}


def merge_fragment_peaks(
    roles: pd.DataFrame, *, tolerance: Tolerance = DEFAULT_TOLERANCE
) -> pd.DataFrame:
    """One name per physical fragment across a window's spectra.

    :func:`peak_roles` keys a fragment peak by THAT spectrum's rank-1 formulas,
    and the rank-1 formula of one peak can change between energies where two
    compositions lie within the reading window of each other (the N[15N] / CHO
    alias, 0.44 mDa). The fragment peaks of the window are linked when they
    share a rank-1 formula or when their calibrated m/z lie within the reading
    window of each other (single linkage, shortest links first, the formula
    links before the m/z ones), and each group is named by
    :func:`fragment_key` of every rank-1 formula read in it.

    Never two resolved peaks: two peaks of one spectrum more than the reading
    window apart are two ions, and no chain of links makes them one group (a
    cannot-link). A peak that reaches two groups which cannot be one - a weak
    centroid between two resolved fragments - joins neither and keeps its own
    name. Two peaks of one spectrum in a group are one fragment, summed
    (:func:`intensity_matrices`). Every other row and column is returned as it
    is.
    """
    out = roles.copy()
    fr = list(out.index[out["role"] == ROLE_FRAGMENT])
    if not fr:
        return out
    mz = {i: float(out.at[i, "mz_cal"]) for i in fr}
    spec = {i: str(out.at[i, "spectrum"]) for i in fr}
    keys = {i: str(out.at[i, "key"]).split(" | ") for i in fr}
    alone: set[int] = set()
    while True:
        links = _links(fr, mz, keys, alone, tolerance)
        root, reach, refused = _union(fr, mz, spec, links, tolerance)
        # a peak that could join a group on its own, but whose own group
        # cannot, is torn between two: it joins neither
        torn = {
            p
            for a, b in refused
            for p, q in ((a, b), (b, a))
            if not _clash(_span(p, mz, spec), reach[root(q)], tolerance)
        }
        if not torn - alone:
            break
        alone |= torn
    groups: dict[int, list[str]] = {}
    for i in fr:
        groups.setdefault(root(i), []).extend(keys[i])
    out.loc[fr, "key"] = [fragment_key(groups[root(i)]) for i in fr]
    return out


def _pairs(text: str) -> list[tuple[str, str]]:
    """:func:`peak_roles`' ``'ion: value; ion: value'`` cells -> [(ion, value)]."""
    items = (item.partition(": ") for item in str(text).split("; ") if item)
    return [(a, b) for a, _, b in items]


def fragment_mz(roles: pd.DataFrame) -> dict[str, float]:
    """Where each fragment of a window sits: the mean of its peaks' calibrated
    m/z, each peak weighted by the share of its spectrum's TIC it holds (a
    flagged peak out of the TIC). A centroid of a few counts moves it little,
    and a spectrum scaled as a whole not at all. A fragment whose peaks hold no
    intensity gets their plain mean; one with no finite m/z, NaN.
    -> ``{fragment key: m/z}``."""
    r = roles.assign(intensity=roles["intensity"].fillna(0.0).clip(lower=0.0))
    counted = r[~r["role"].isin(FLAG_ROLES)]
    tic = counted.groupby("spectrum", sort=False)["intensity"].sum()
    out: dict[str, float] = {}
    for key, g in r[r["role"] == ROLE_FRAGMENT].groupby("key", sort=False):
        mz = g["mz_cal"].to_numpy(dtype=float)
        t = tic.reindex(g["spectrum"]).to_numpy(dtype=float)
        w = np.divide(
            g["intensity"].to_numpy(dtype=float), t, out=np.zeros(len(t)), where=t > 0
        )
        ok = np.isfinite(mz)
        if not ok.any():
            out[key] = math.nan
        elif w[ok].sum() > 0:
            out[key] = float(np.average(mz[ok], weights=w[ok]))
        else:
            out[key] = float(mz[ok].mean())
    return out


def fragment_compositions(
    roles: pd.DataFrame, *, tolerance: Tolerance = DEFAULT_TOLERANCE
) -> dict[str, tuple[float, list[str]]]:
    """What each fragment of a window can be where it sits: its m/z
    (:func:`fragment_mz`) and the formulas read anywhere in it (rank 1, any
    window ion) whose exact m/z lies within the reading window of that m/z.
    -> ``{key: (m/z, formulas, sorted)}``."""
    where = fragment_mz(roles)
    fr = roles[roles["role"] == ROLE_FRAGMENT]
    read: dict[str, set[str]] = {}
    for key, text in zip(fr["key"], fr["formulas"]):
        read.setdefault(key, set()).update(f for _, f in _pairs(text))
    out = {}
    for key, formulas in read.items():
        mz = where.get(key, math.nan)
        tol = tolerance.window_da(mz) if math.isfinite(mz) else math.nan
        out[key] = (mz, sorted(f for f in formulas if abs(ion_mz(f) - mz) <= tol))
    return out


def polyoxy_inorganic(formula: str) -> bool:
    """Is ``formula`` a carbon-poor polyoxy H/N/O composition (at most
    :data:`POLYOXY_MAX_C` C, at least :data:`POLYOXY_MIN_O` O, nothing but C,
    H, N, [15N] and O)? In 15N data such a composition aliases a fluorinated
    organic ion: C2F3 = H2[15N]O4 within 0.21 mDa, so CF3COO- (C2F3O2-) reads as
    H2[15N]O6-, a sub-formula of every [M+[15N]O3]- cluster."""
    counts, _ = parse_ion(formula)
    return (
        set(counts) <= _POLYOXY_ELEMENTS
        and counts.get("C", 0) <= POLYOXY_MAX_C
        and counts.get("O", 0) >= POLYOXY_MIN_O
    )


def _organic(formula: str) -> bool:
    return parse_ion(formula)[0].get("C", 0) > POLYOXY_MAX_C


def _ppm(mz: float, formula: str) -> float:
    theo = ion_mz(formula)
    return (mz - theo) / theo * 1e6


def _polyoxy_rule(
    d: Mapping[str, set[str]],
    ok: Sequence[str],
    inside: Sequence[str],
    cands: list[str],
    absent: Sequence[str],
) -> tuple[list[str], str]:
    """The polyoxy rule on one fragment: -> (its candidates, the note)."""
    organic = [f for f in inside if _organic(f)]
    poor = {f for f in inside if polyoxy_inorganic(f)}
    if not (organic and poor):
        return cands, ""
    kept = [ion for ion in ok if (d[ion] & set(inside)) - poor]
    gone = [ion for ion in cands if ion not in kept]
    held = [ion for ion in kept if ion not in absent]
    if held and gone:
        said = "; ".join(
            f"{ion} reads it only as " + ", ".join(sorted(d[ion] & poor))
            for ion in gone
        )
        return kept, (
            f"not a candidate: {said} -- a carbon-poor polyoxy composition, while "
            f"{', '.join(organic)} (organic) is read there too"
        )
    if kept and gone:
        one, sole = len(kept) == 1, len(gone) == 1
        return cands, (
            f"{', '.join(kept)} read{'s' if one else ''} it as {', '.join(organic)} "
            f"(organic) but {'is' if one else 'are'} absent from this sample: "
            f"{', '.join(gone)}, which read{'s' if sole else ''} it only as "
            f"carbon-poor polyoxy, stay{'s' if sole else ''} a candidate"
        )
    return cands, ""


def candidates_across(
    roles: pd.DataFrame,
    order: Sequence[str],
    *,
    tolerance: Tolerance = DEFAULT_TOLERANCE,
    absent: Sequence[str] = (),
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """The composition candidates of every fragment of a window, across its
    energies: the window ions that read it, in some spectrum, as one of the
    formulas it can be where it sits (:func:`fragment_compositions`). Weighted
    by the signal each spectrum holds, a stray centroid neither makes a
    candidate nor vetoes one. An ion that reads it only as formulas beyond the
    reading window of that m/z is left out, said; when no formula read in it
    lies within the window (the readings disagree), every ion that reads it is
    a candidate, said.

    The polyoxy rule: where the formulas it can be hold an organic one (more
    than :data:`POLYOXY_MAX_C` C) and a carbon-poor polyoxy one
    (:func:`polyoxy_inorganic`), an ion that reads it only as the latter is no
    candidate, said - unless every organic reader is in ``absent``
    (:func:`absent_ions`): an ion the sample lacks cannot have made the peak.

    -> ``({fragment key: candidates in window order}, {key: note})``.
    """
    pos = {f: i for i, f in enumerate(order)}

    def rank(f: str) -> tuple[int, str]:
        return pos.get(f, len(pos)), f

    comp = fragment_compositions(roles, tolerance=tolerance)
    fr = roles[roles["role"] == ROLE_FRAGMENT]
    read: dict[str, dict[str, set[str]]] = {}
    for key, text in zip(fr["key"], fr["formulas"]):
        d = read.setdefault(key, {})
        for ion, f in _pairs(text):
            d.setdefault(ion, set()).add(f)
    cand, notes = {}, {}
    for key, d in read.items():
        mz, inside = comp[key]
        ok = [ion for ion, fs in d.items() if fs & set(inside)]
        cand[key] = sorted(ok or d, key=rank)
        if not ok:
            notes[key] = (
                "no formula read in it lies within the reading tolerance of its "
                f"signal-weighted m/z {mz:.5f}: every window ion that reads it is a "
                "candidate"
            )
            continue
        said_out = []
        out = sorted(set(d) - set(ok), key=rank)
        if out:
            said = "; ".join(
                f"{ion} reads it only as "
                + ", ".join(f"{f} ({_ppm(mz, f):+.2f} ppm)" for f in sorted(d[ion]))
                for ion in out
            )
            said_out.append(
                f"not a candidate: {said} -- beyond the reading tolerance of its "
                f"signal-weighted m/z {mz:.5f}"
            )
        cand[key], poly = _polyoxy_rule(d, ok, inside, cand[key], absent)
        if poly:
            said_out.append(poly)
        if said_out:
            notes[key] = "; ".join(said_out)
    return cand, notes


def live_candidates(
    candidates: Mapping[str, Sequence[str]], absent: Sequence[str]
) -> dict[str, list[str]]:
    """Each fragment's candidates the sample holds, the ``absent`` ones
    (:func:`absent_ions`) set aside, in the order given; a fragment whose every
    candidate is absent keeps them all."""
    gone = set(absent)
    return {
        k: ([c for c in v if c not in gone] or list(v)) for k, v in candidates.items()
    }


def shared_presence(
    roles: pd.DataFrame,
    candidates: Mapping[str, Sequence[str]],
    spectra: Sequence[str],
    absent: Sequence[str] = (),
) -> pd.DataFrame:
    """Where each fragment is read by EVERY one of its candidates the sample
    holds: rows ``spectra`` in the order given, columns the fragment keys in
    first-seen order, True where every such candidate reads one of the
    fragment's peaks in that spectrum (rank 1, any formula). The ``absent``
    ions are set aside before the intact test, so they are not waited for here
    either (:func:`live_candidates`)."""
    live = live_candidates(candidates, absent)
    fr = roles[roles["role"] == ROLE_FRAGMENT]
    keys = list(dict.fromkeys(fr["key"]))
    out = pd.DataFrame(False, index=list(spectra), columns=keys)
    for (key, spec), g in fr.groupby(["key", "spectrum"], sort=False):
        if spec in out.index:
            readers = set().union(*(str(c).split(";") for c in g["candidates"]))
            out.at[spec, key] = set(live.get(key, ())) <= readers
    return out


def intensity_matrices(
    roles: pd.DataFrame, spectra: Sequence[str], ions: Sequence[str]
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(ion intensities, fragment intensities, precursor-peak counts): rows
    ``spectra`` in the order given (the lowest energy first), columns ``ions`` /
    the fragment keys in first-seen order. A precursor or a fragment split over
    two peaks is summed; absent is 0."""

    def pivot(sel: pd.DataFrame, column: str, agg: str) -> pd.DataFrame:
        if not len(sel):
            return pd.DataFrame()
        return sel.pivot_table(
            index="spectrum", columns=column, values="intensity", aggfunc=agg
        )

    # a NaN intensity is summed as 0 and its peak still counted
    pre = roles[roles["role"] == ROLE_PRECURSOR]
    fr = roles[roles["role"] == ROLE_FRAGMENT]
    idx = list(spectra)
    ion_i = pivot(pre, "ion", "sum").reindex(index=idx, columns=list(ions))
    ion_n = pivot(pre, "ion", "size").reindex(index=idx, columns=list(ions))
    keys = list(dict.fromkeys(fr["key"]))
    frag_i = pivot(fr, "key", "sum").reindex(index=idx, columns=keys)
    return (
        ion_i.fillna(0.0).astype("float64"),
        frag_i.fillna(0.0).astype("float64"),
        ion_n.fillna(0).astype("int64"),
    )


# ---------------------------------------------------------------------------
# Absence and the split
# ---------------------------------------------------------------------------
def absent_ions(
    ions: Sequence[str],
    survivors: Mapping[str, float],
    ms1_shares: Mapping[str, float] | None = None,
) -> list[str]:
    """The named ions the sample lacks: no precursor intensity in ``survivors``
    (missing, NaN or <= 0) AND a measured MS1 window share of 0. For a window,
    ``survivors`` is each ion's precursor at ANY energy (its largest): an ion
    seen only at a later energy is not absent. An unknown MS1 share (NaN, or no
    entry) is not 0: such an ion is not absent. In ``ions`` order."""
    ms1 = ms1_shares or {}
    out = []
    for c in ions:
        s, m = float(survivors.get(c, math.nan)), float(ms1.get(c, math.nan))
        if not (math.isfinite(s) and s > 0) and math.isfinite(m) and m <= 0:
            out.append(c)
    return out


def _norm(cands: Sequence[str], v: Mapping[str, float]) -> dict[str, float]:
    tot = sum(v.values())
    return {c: (float(v[c]) / tot if c in v else 0.0) for c in cands}


def _equal(cands, live, why: str) -> tuple[dict[str, float], str, str]:
    pool = live or cands
    return {c: (1.0 / len(pool) if c in pool else 0.0) for c in cands}, "equal", why


def _unknown_note(unknown: Sequence[str], m: Mapping[str, float]) -> str:
    miss = [c for c in unknown if not math.isfinite(m[c])]
    noscale = [c for c in unknown if c not in miss]
    why = []
    if miss:
        why.append(
            f"{', '.join(miss)}: in no MS2 spectrum of the window and no MS1 share known"
        )
    if noscale:
        why.append(
            f"{', '.join(noscale)}: in no MS2 spectrum of the window, and no "
            "candidate with a survivor has an MS1 share to set the scale"
        )
    return "; ".join(why) + ": an equal split"


def _split_notes(by_seen, seen, by_ms1, both, m, k) -> list[str]:
    """The notes of a split that weighs some candidates by another source
    than their survivor: the later precursors first, then the MS1 shares."""
    notes = []
    if by_seen:

        def share(c: str) -> str:
            if not math.isfinite(m[c]):
                return "unknown"
            return "0" if m[c] <= 0 else f"{m[c]:.4g}, no scale"

        said = ", ".join(
            f"{c} ({seen[c][1]:.4g} at {seen[c][0]}; MS1 share {share(c)})"
            for c in by_seen
        )
        notes.append(
            "no MS2 survivor at the lowest energy and no MS1 share that can weigh "
            f"it for {said}: weighed by its precursor where first seen, as read (a "
            "lower bound: it may be fragmenting there already)"
        )
    if by_ms1:
        said = ", ".join(f"{c} (share {m[c]:.4g})" for c in by_ms1)
        notes.append(
            f"no MS2 survivor at the lowest energy for {said}: weighed by its MS1 "
            f"window share on the survivors' scale ({k:.4g} per unit share, from "
            f"{', '.join(both)})"
        )
    return notes


def share_weights(
    candidates: Sequence[str],
    survivors: Mapping[str, float],
    ms1_shares: Mapping[str, float] | None = None,
    first_seen: Mapping[str, tuple[str, float]] | None = None,
) -> tuple[dict[str, float], str, str]:
    """Split a shared fragment among ``candidates``, each by what is measured of
    IT: one candidate's missing number never changes how the others split,
    except where nothing at all is measured of it (the equal split: a prior,
    said).

    ``survivors``: each candidate's precursor intensity in the window's
    lowest-energy spectrum (> 0: there). ``ms1_shares``: its share of the MS1
    isolation window (0: measured and not there; NaN or missing: unknown).
    ``first_seen``: for one not at the lowest energy, the spectrum in which its
    precursor is first seen and its intensity there.

    - Absent - no precursor at any energy and an MS1 share of 0
      (:func:`absent_ions`): weight 0.
    - A survivor: split by it (``'ms2 survivors'``), whatever the MS1 window
      holds.
    - No survivor, an MS1 share above 0 and candidates with both to set the
      scale: the share on the survivors' scale (``'ms1 window'``).
    - No survivor and no MS1 share that can weigh it, but a precursor at a later
      energy: that precursor where first seen (``'ms2 first seen'``), a lower
      bound.
    - No candidate has a survivor and every one has an MS1 share: the shares
      alone (``'ms1 window'``).
    - Else an equal split over the candidates not absent (``'equal'``).

    -> ``({candidate: weight}, source, note)``. The source names the parts
    used, in this order: ``'ms2 survivors'``, ``'ms2 first seen'``, ``'ms1
    window'`` (joined by ``' + '``), or ``'equal'``; the note names every
    candidate weighed by another source than its survivor, and why.
    """
    cands = list(dict.fromkeys(candidates))
    ms1, later = ms1_shares or {}, first_seen or {}
    s = {c: float(survivors.get(c, math.nan)) for c in cands}
    m = {c: float(ms1.get(c, math.nan)) for c in cands}
    alive = [c for c in cands if math.isfinite(s[c]) and s[c] > 0]
    seen = {
        c: (str(later[c][0]), float(later[c][1]))
        for c in cands
        if c not in alive
        and c in later
        and math.isfinite(float(later[c][1]))
        and float(later[c][1]) > 0
    }
    # absent = no precursor at ANY energy and a measured MS1 share of 0: the
    # rule attribute_fragments sets ions aside by
    measured = {**{c: s[c] for c in alive}, **{c: v for c, (_, v) in seen.items()}}
    absent = absent_ions(cands, measured, ms1)
    live = [c for c in cands if c not in absent]
    rest = [c for c in live if c not in alive]

    def has_ms1(c: str) -> bool:
        return math.isfinite(m[c]) and m[c] > 0

    if not live:
        return _equal(cands, live, f"every candidate is {_ABSENT_SAID}: an equal split")
    if not rest:
        return _norm(cands, {c: s[c] for c in alive}), "ms2 survivors", ""
    if not alive and all(has_ms1(c) for c in rest):
        said = ", ".join(f"{c} (share {m[c]:.4g})" for c in rest)
        return (
            _norm(cands, {c: m[c] for c in rest}),
            "ms1 window",
            "no candidate has an MS2 survivor at the lowest energy: split by the "
            f"MS1 window shares alone, {said}",
        )
    both = [c for c in alive if has_ms1(c)]
    k = sum(s[c] for c in both) / sum(m[c] for c in both) if both else math.nan
    by_ms1 = [c for c in rest if has_ms1(c) and bool(both)]
    by_seen = [c for c in rest if c not in by_ms1 and c in seen]
    unknown = [c for c in rest if c not in by_ms1 and c not in by_seen]
    if unknown:
        return _equal(cands, live, _unknown_note(unknown, m))
    w = _norm(
        cands,
        {
            **{c: s[c] for c in alive},
            **{c: m[c] * k for c in by_ms1},
            **{c: seen[c][1] for c in by_seen},
        },
    )
    parts = ["ms2 survivors"] if alive else []
    parts += ["ms2 first seen"] if by_seen else []
    parts += ["ms1 window"] if by_ms1 else []
    notes = _split_notes(by_seen, seen, by_ms1, both, m, k)
    return w, " + ".join(parts), "; ".join(notes)


# ---------------------------------------------------------------------------
# The intact test and the guard
# ---------------------------------------------------------------------------
def intact_test(
    candidates: Sequence[str], frac: pd.DataFrame, present: pd.Series
) -> tuple[list[str], str]:
    """The candidates the intact test excludes, and why it could not run.

    ``frac``: TIC-normalised precursor fractions, rows the spectra (the lowest
    energy first), columns the window ions; ``present``: the fragment's presence
    on the same rows. A candidate is excluded when its fraction at the
    fragment's onset is >= :data:`INTACT_FRACTION` of its fraction at the
    lowest energy; a candidate absent at the lowest energy cannot be tested and
    stays. Not run (-> ``[]``, the reason) when the fragment is present at the
    lowest energy, never present, or when it would exclude every candidate."""
    present = present.astype(bool)
    if not present.any():
        return [], "never present"
    if bool(present.iloc[0]):
        return [], (
            "present at the lowest energy (in-source, or formed below the lowest step)"
        )
    onset = present.index[int(np.argmax(present.to_numpy()))]
    lo = frac.iloc[0]
    out = [
        c
        for c in candidates
        if lo[c] > 0 and frac.loc[onset, c] >= INTACT_FRACTION * lo[c]
    ]
    if len(out) == len(candidates):
        return [], "every candidate intact at the fragment's onset"
    return out, ""


def format_weights(w: Mapping[str, float]) -> str:
    """``{ion: weight}`` -> ``'ion=w;...'``, six significant figures."""
    return ";".join(f"{k}={v:.6g}" for k, v in w.items())


def held_at_lowest(
    ion: str,
    frac: pd.DataFrame,
    phi_f: pd.DataFrame,
    candidates: Mapping[str, Sequence[str]],
) -> float:
    """What ``ion`` held at the lowest energy, as a TIC fraction: its own
    precursor plus every fragment only it can make (one candidate by
    composition) - its in-source products are its signal too. A shared
    fragment is not counted: whose it is is what is being decided."""
    own = [k for k in phi_f.columns if list(candidates.get(k, ())) == [ion]]
    return float(frac[ion].iloc[0] + sum(float(phi_f[k].iloc[0]) for k in own))


def _tested_onset(
    present: pd.Series, shared: pd.Series, phi: pd.Series
) -> tuple[pd.Series, str]:
    """Where the intact test reads a fragment's presence, and why it moved the
    onset or did not: ``(rows, note)``. ``present``: the fragment's presence;
    ``shared``: where every candidate reads it; ``phi``: its TIC fraction.

    The onset moves to the first shared spectrum only when what was present
    before it is a stray: at every earlier spectrum at most
    :data:`ONSET_STRAY_SHARE` of the fragment's TIC fraction at that first
    shared one. Else the fragment's own onset stands. No shared spectrum: no
    onset, no test. Note ``''`` when nothing moved."""
    if not present.any():
        return present, ""
    tested = present & shared
    first = present.index[int(np.argmax(present.to_numpy()))]
    if not tested.any():
        return tested, (
            f"no spectrum in which every candidate reads it (present from {first}, "
            "read there by some of them only): the intact test has no onset"
        )
    on = tested.index[int(np.argmax(tested.to_numpy()))]
    if on == first:
        return tested, ""
    before = present & (np.arange(len(present)) < present.index.get_loc(on))
    at_on = float(phi.loc[on])
    stray = float(phi[before].max()) / at_on if at_on > 0 else math.inf
    if stray <= ONSET_STRAY_SHARE:
        return tested, (
            f"the intact test reads its onset at {on}, the first spectrum in which "
            f"every candidate reads it (present from {first}, read there by some of "
            f"them only, holding at most {stray:.3g}x its TIC fraction at {on}: a "
            "stray)"
        )
    return present, (
        f"present from {first}, read there by some of its candidates only, but "
        f"holding {stray:.3g}x its TIC fraction at {on} (the first spectrum in "
        f"which every candidate reads it) -- more than a stray (<= "
        f"{ONSET_STRAY_SHARE:g}x): the intact test reads the fragment's own onset"
    )


@dataclass(frozen=True)
class _Window:
    """What every fragment's call reads: the matrices and the absent ions."""

    frac: pd.DataFrame
    phi_f: pd.DataFrame
    survivors: dict[str, float]
    first: dict[str, tuple[str, float]]
    gone: list[str]
    live: dict[str, list[str]]
    ms1_shares: Mapping[str, float] | None
    shared: pd.DataFrame | None


def _guard(key: str, left: list[str], win: _Window) -> str:
    """The mass-balance guard on a call the intact test made: the note that
    withdraws it, or ``''`` when the called ion can carry the fragment."""
    phi = win.phi_f[key]
    gain = phi - phi.iloc[0]
    had = held_at_lowest(left[0], win.frac, win.phi_f, win.live)
    over = gain[gain > BRANCHING_FLAG * had]
    if not len(over):
        return ""
    return (
        f"intact test withdrawn: it left {left[0]}, but the fragment's TIC "
        f"fraction grew by {float(over.iloc[0]):.4g} at {over.index[0]}, more than "
        f"the {had:.4g} {left[0]} held at the lowest energy (its precursor and the "
        "fragments only it can make)"
    )


def _shared_call(
    key: str, cands: list[str], lv: list[str], present: pd.Series, win: _Window
) -> tuple[str, str, dict[str, float], str, list[str], str]:
    """The call on a fragment two or more candidates the sample holds can make:
    the intact test, the guard, else the split."""
    if win.shared is not None and key in win.shared.columns:
        sh = win.shared[key].reindex(present.index, fill_value=False).astype(bool)
    else:
        sh = present
    tested, onset_note = _tested_onset(present, sh, win.phi_f[key])
    excluded, note = intact_test(lv, win.frac, tested)
    if onset_note:
        note = (
            onset_note
            if not tested.any()
            else "; ".join(t for t in (onset_note, note) if t)
        )
    left = [c for c in lv if c not in excluded]
    if len(left) == 1:
        withdrawn = _guard(key, left, win)
        if withdrawn:
            note = "; ".join(t for t in (onset_note, withdrawn) if t)
            excluded, left = [], lv
    if len(left) == 1:
        w = {c: float(c == left[0]) for c in cands}
        return left[0], BASIS_INTACT, w, "intact test", excluded, note
    w_left, src, w_note = share_weights(left, win.survivors, win.ms1_shares, win.first)
    w = {c: w_left.get(c, 0.0) for c in cands}
    note = "; ".join(t for t in (note, w_note) if t)
    return BASIS_AMBIGUOUS, BASIS_AMBIGUOUS, w, src, excluded, note


def _call(key: str, cands: list[str], present: pd.Series, win: _Window) -> dict:
    """One fragment's row of :func:`attribute_fragments`."""
    excluded, note = [], ""
    lv = win.live[key]
    aside = [c for c in cands if c not in lv]
    aside_note = (
        f"{', '.join(aside)}: {_ABSENT_SAID} (absent from this sample): weight 0, "
        "set aside before the intact test"
        if aside
        else ""
    )
    if cands and all(c in win.gone for c in cands):
        # only ions the sample lacks can make it: no window ion's
        one = len(cands) == 1
        call, basis, src = "", BASIS_ABSENT, "none"
        w = {c: 0.0 for c in cands}
        note = (
            f"only {', '.join(cands)} read{'s' if one else ''} it, and "
            f"{'it is' if one else 'they are'} {_ABSENT_SAID} (absent from this "
            "sample): no window ion takes it"
        )
    elif len(cands) == 1:
        call, basis, w, src = (
            cands[0],
            BASIS_COMPOSITION,
            {cands[0]: 1.0},
            "composition",
        )
    elif len(lv) == 1:
        # one candidate the sample holds: as if the absent ones were not named
        call, basis, src = lv[0], BASIS_COMPOSITION, "composition"
        w = {c: float(c == lv[0]) for c in cands}
        note = aside_note
    else:
        call, basis, w, src, excluded, note = _shared_call(key, cands, lv, present, win)
        note = "; ".join(t for t in (aside_note, note) if t)
    return {
        "key": key,
        "candidates": ";".join(cands),
        "n_candidates": len(cands),
        "call": call,
        "basis": basis,
        "weights": w,
        "weight_source": src,
        "excluded": ";".join(excluded),
        "test_note": note,
    }


def _first_seen(ion_int: pd.DataFrame) -> dict[str, tuple[str, float]]:
    """Where each ion's precursor is first seen, and its intensity there."""
    first = {}
    for c in ion_int.columns:
        on = (ion_int[c] > 0).to_numpy()
        if on.any():
            i = int(np.argmax(on))
            first[c] = (str(ion_int.index[i]), float(ion_int[c].iloc[i]))
    return first


def attribute_fragments(
    ion_int: pd.DataFrame,
    frag_int: pd.DataFrame,
    tic: pd.Series,
    candidates: Mapping[str, Sequence[str]],
    ms1_shares: Mapping[str, float] | None = None,
    shared: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Per fragment: its candidates, the call, its basis and the weights.

    ``ion_int`` / ``frag_int`` from :func:`intensity_matrices` (the lowest
    energy first), ``tic`` per spectrum on the same index, ``candidates`` key ->
    the window ions that can make it (:func:`candidates_across`),
    ``ms1_shares`` ion -> MS1 window share, ``shared``
    (:func:`shared_presence`, same rows): where every candidate reads each
    fragment, where the intact test takes its onset when what was present
    before is a stray (without it, wherever the fragment is present).

    A candidate the sample lacks (:func:`absent_ions`, its precursor at ANY
    energy) is set aside first, said: weight 0, out of the intact test, the
    guard and the guard's bound; one candidate left so is the fragment's by
    composition. ``shared`` must set the same ions aside.

    :returns: The columns of :data:`~.frame.ATTRIBUTION_COLUMNS`: ``call`` an
        ion, ``'ambiguous'``, or ``''`` for a fragment only absent ions can
        make; ``basis`` one of :data:`BASES`; ``weights`` a dict that sums to 1
        (to 0 for ``'absent only'``); ``weight_source`` one of
        :data:`WEIGHT_SOURCES`; ``excluded`` the candidates the intact test
        excluded (``';'``); ``test_note`` why.
    """
    t = tic.replace(0, np.nan)
    frac = ion_int.div(t, axis=0).fillna(0.0)
    phi_f = frag_int.div(t, axis=0).fillna(0.0)
    named = list(dict.fromkeys(c for k in frag_int.columns for c in candidates[k]))
    # absent = in no MS2 spectrum of the window at ANY energy, and an MS1 share
    # of 0: an ion located at a later energy keeps its own fragments
    largest = ion_int.max().to_dict() if len(ion_int) else {}
    gone = absent_ions(named, largest, ms1_shares)
    win = _Window(
        frac=frac,
        phi_f=phi_f,
        survivors=ion_int.iloc[0].to_dict() if len(ion_int) else {},
        first=_first_seen(ion_int),
        gone=gone,
        live=live_candidates(candidates, gone),
        ms1_shares=ms1_shares,
        shared=shared,
    )
    rows = [
        _call(key, list(candidates[key]), frag_int[key] > 0, win)
        for key in frag_int.columns
    ]
    return table_frame(rows, ATTRIBUTION_COLUMNS)


# ---------------------------------------------------------------------------
# Branching
# ---------------------------------------------------------------------------
def _seen(
    ion_int: pd.DataFrame,
    frag_int: pd.DataFrame,
    candidates: Mapping[str, Sequence[str]],
) -> pd.DataFrame:
    """Where each ion is observed: its precursor, or a fragment it can make."""
    seen = ion_int > 0
    for key in frag_int.columns:
        for ion in candidates.get(key, ()):
            if ion in seen.columns:
                seen[ion] = seen[ion] | (frag_int[key] > 0)
    return seen


def branching(
    ion_int: pd.DataFrame,
    frag_int: pd.DataFrame,
    tic: pd.Series,
    weights: Mapping[str, Mapping[str, float]],
    candidates: Mapping[str, Sequence[str]] | None = None,
) -> pd.DataFrame:
    """Branching of every window ion into each fragment it is given, per energy.

    b(X, f, E) = w(X, f) (phi_f(E) - phi_f(E0)) / (phi_X(E0) - phi_X(E)), phi =
    intensity / TIC, E0 the lowest energy (the first row). NaN where X lost
    nothing; a fragment that shrinks counts negative. With ``candidates``
    (fragment key -> the window ions that can make it), an energy where X is
    unobserved - neither its precursor nor any fragment it can make is there -
    has no branching, gain or loss (NaN): X was not seen there.

    :returns: The columns of :data:`~.frame.BRANCHING_COLUMNS`, one row per
        (energy above E0, ion, fragment it weighs above 0).
    """
    if len(ion_int) < 2:
        return table_frame([], BRANCHING_COLUMNS)
    t = tic.replace(0, np.nan)
    phi_i = ion_int.div(t, axis=0)
    phi_f = frag_int.div(t, axis=0).fillna(0.0)
    seen = None if candidates is None else _seen(ion_int, frag_int, candidates)
    rows = []
    for spec in ion_int.index[1:]:
        for ion in ion_int.columns:
            loss = float(phi_i[ion].iloc[0] - phi_i.loc[spec, ion])
            hole = seen is not None and not bool(seen.loc[spec, ion])
            for key, w in weights.items():
                wx = float(w.get(ion, 0.0))
                if wx <= 0:
                    continue
                if hole:
                    gain = loss_ = b = math.nan
                else:
                    gain = wx * float(phi_f.loc[spec, key] - phi_f[key].iloc[0])
                    loss_ = loss
                    ok = math.isfinite(loss) and loss > 0
                    b = gain / loss if ok else math.nan
                row = {"spectrum": spec, "ion": ion, "key": key, "weight": wx}
                row.update({"frag_gain": gain, "ion_loss": loss_, "branching": b})
                rows.append(row)
    return table_frame(rows, BRANCHING_COLUMNS)


def branching_breach(gain: float, loss: float) -> bool:
    """The mass-balance flag of one (ion, energy): the weighted TIC-fraction gain
    of its products (summed over its fragments) exceeds :data:`BRANCHING_FLAG`
    times what it lost. Where it lost nothing or gained, the ratio is NaN and
    any growth of its products breaks the invariant: flagged too."""
    gain, loss = float(gain), float(loss)
    if not (math.isfinite(gain) and math.isfinite(loss)):
        return False
    return gain > 0 and gain > BRANCHING_FLAG * max(loss, 0.0)


# ---------------------------------------------------------------------------
# One window
# ---------------------------------------------------------------------------
@dataclass(frozen=True, eq=False)
class WindowAttribution:
    """The attribution of one window (:func:`attribute_window`).

    ``roles`` (:func:`peak_roles`, merged), the matrices of
    :func:`intensity_matrices` (``ion_int``, ``frag_int``, ``ion_n``) and the
    ``tic`` on the rows ``spectra`` (the spectra that measured something), the
    named ions the sample lacks (``absent``), each fragment's candidates, the
    ``fragments`` table (:data:`~.frame.FRAGMENTS_COLUMNS`) and the
    ``branching`` (:data:`~.frame.BRANCHING_COLUMNS`).

    ``candidates`` lists every window ion that can make a fragment by
    composition, the ``absent`` ones included, as the ``fragments`` table
    does. A survival curve takes :attr:`held_candidates` instead: an absent
    ion is in no curve, not even as an F_lo of 0 through a fragment it shares.
    """

    spectra: tuple[str, ...]
    order: tuple[str, ...]
    roles: pd.DataFrame
    ion_int: pd.DataFrame
    frag_int: pd.DataFrame
    ion_n: pd.DataFrame
    tic: pd.Series
    absent: tuple[str, ...]
    candidates: dict[str, tuple[str, ...]]
    fragments: pd.DataFrame
    branching: pd.DataFrame

    @property
    def weights(self) -> dict[str, dict[str, float]]:
        """``{fragment key: {candidate: weight}}``."""
        return dict(zip(self.fragments["key"], self.fragments["weights"]))

    @property
    def held_candidates(self) -> dict[str, tuple[str, ...]]:
        """``candidates`` without the ``absent`` ions: each fragment's
        candidates the sample holds, every key kept (``()`` for a fragment
        only absent ions can make), as survival reads them."""
        gone = set(self.absent)
        return {
            k: tuple(c for c in v if c not in gone) for k, v in self.candidates.items()
        }


def _tic(roles: pd.DataFrame, spectra: Sequence[str]) -> pd.Series:
    """Each spectrum's TIC: every peak's intensity but a flagged one's."""
    r = roles[~roles["role"].isin(FLAG_ROLES)]
    r = r.assign(intensity=r["intensity"].fillna(0.0))
    tic = r.groupby("spectrum", sort=False)["intensity"].sum()
    return tic.reindex(list(spectra)).fillna(0.0).astype("float64").rename("tic")


def fragment_losses(
    roles: pd.DataFrame,
    spectra: Sequence[str],
    compositions: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, dict[str, str]]:
    """Each candidate's loss per fragment: ``{key: {ion: loss name}}``, from the
    lowest energy at which it reads the fragment as one of its
    ``compositions`` (:func:`fragment_compositions`), else at which it reads it
    at all. One peak need not hold every candidate, and a candidate may read
    one fragment as two formulas at two energies."""
    pos = {s: i for i, s in enumerate(spectra)}
    fr = roles[roles["role"] == ROLE_FRAGMENT]
    fr = fr.iloc[
        np.argsort([pos.get(s, len(pos)) for s in fr["spectrum"]], kind="stable")
    ]
    loss_of: dict[str, dict[str, str]] = {}
    any_of: dict[str, dict[str, str]] = {}
    for key, forms, text in zip(fr["key"], fr["formulas"], fr["losses"]):
        inside = set((compositions or {}).get(key, ()))
        formula = dict(_pairs(forms))
        for ion, name in _pairs(text):
            any_of.setdefault(key, {}).setdefault(ion, name)
            if formula.get(ion) in inside:
                loss_of.setdefault(key, {}).setdefault(ion, name)
    return {k: {**v, **loss_of.get(k, {})} for k, v in any_of.items()}


def _fragment_rows(att, roles, spectra, comps, cand_notes) -> pd.DataFrame:
    """The ``fragments`` table: the calls with where each fragment sits, what
    it can be there and each candidate's loss."""
    where = {k: v[0] for k, v in comps.items()}
    losses = fragment_losses(roles, spectra, {k: v[1] for k, v in comps.items()})
    rows = []
    for a in att.to_dict("records"):
        key, mine = a["key"], losses.get(a["key"], {})
        formulas = key.split(" | ")
        cands = a["candidates"].split(";")
        note = "; ".join(t for t in (a["test_note"], cand_notes.get(key, "")) if t)
        rows.append(
            {
                **a,
                "mz": where.get(key, math.nan),
                "mz_theo": ion_mz(formulas[0]) if len(formulas) == 1 else math.nan,
                "compositions": " | ".join(comps.get(key, (math.nan, []))[1]),
                "losses": "; ".join(f"{c}: {mine[c]}" for c in cands if c in mine),
                "test_note": note,
            }
        )
    return table_frame(rows, FRAGMENTS_COLUMNS)


def _check_window(rd: pd.DataFrame, spectra, order) -> tuple[list[str], list[str]]:
    spectra, order = [str(s) for s in spectra], [str(o) for o in order]
    if not order:
        raise ValueError("a window needs at least one window ion")
    for name, seq in (("spectra", spectra), ("window ions", order)):
        if len(set(seq)) != len(seq):
            raise ValueError(f"{name} must be unique, got {seq!r}")
    named = set(rd.loc[rd["parent"] != "", "parent"])
    if named - set(order):
        raise ValueError(
            f"the readings name window ions not in the order: {sorted(named - set(order))}"
        )
    return spectra, order


def attribute_window(
    readings,
    spectra: Sequence[str],
    order: Sequence[str],
    *,
    ms1_shares: Mapping[str, float] | None = None,
    tolerance: Tolerance = DEFAULT_TOLERANCE,
) -> WindowAttribution:
    """The attribution of ONE window's fragments across its energies.

    :param readings: The window's readings (:class:`~.readings.Reading` rows or
        their frame): :func:`.hygiene.read_window` at ``k_max``
        :data:`~.readings.LADDER_K`, then :func:`.readings.ladder_gate`, as the
        readings route reads. Rows of a spectrum not in ``spectra`` are left
        out (an energy-averaged spectrum, another activation kind's).
    :param spectra: The spectrum keys of the breakdown, the lowest energy
        first, one activation kind. A key with no readings is a spectrum with
        no peaks: it measured nothing, is no energy of any curve and is left
        out, so it never becomes the lowest energy every test reads.
        ``WindowAttribution.spectra`` holds the keys that stay.
    :param order: The window ions' labels, as the readings name them, the
        target first.
    :param ms1_shares: Each window ion's share of the MS1 isolation window: 0
        where the window was read and holds no centroid at it (measured), NaN
        or no entry where it is not known.
    :param tolerance: The reading window, as the readings were read.
    :raises ValueError: For no window ion, a spectrum or an ion named twice, or
        readings that name an ion ``order`` does not.
    """
    rd = _readings(readings)
    spectra, order = _check_window(rd, spectra, order)
    rd = rd[rd["spectrum"].isin(spectra)]
    # every peak keeps a row (an unexplained one at least), so a key with no
    # readings had no peaks: it measured nothing (peaky's ``_window_parents``)
    measured = set(rd["spectrum"])
    spectra = [s for s in spectra if s in measured]
    roles = merge_fragment_peaks(peak_roles(rd, order), tolerance=tolerance)
    ion_int, frag_int, ion_n = intensity_matrices(roles, spectra, order)
    tic = _tic(roles, spectra)
    largest = ion_int.max().to_dict() if len(ion_int) else {}
    absent = absent_ions(order, largest, ms1_shares)
    comps = fragment_compositions(roles, tolerance=tolerance)
    cand, cand_notes = candidates_across(
        roles, order, tolerance=tolerance, absent=absent
    )
    shared = shared_presence(roles, cand, spectra, absent=absent)
    att = attribute_fragments(ion_int, frag_int, tic, cand, ms1_shares, shared=shared)
    weights = dict(zip(att["key"], att["weights"]))
    return WindowAttribution(
        spectra=tuple(spectra),
        order=tuple(order),
        roles=roles,
        ion_int=ion_int,
        frag_int=frag_int,
        ion_n=ion_n,
        tic=tic,
        absent=tuple(absent),
        candidates={k: tuple(v) for k, v in cand.items()},
        fragments=_fragment_rows(att, roles, spectra, comps, cand_notes),
        branching=branching(ion_int, frag_int, tic, weights, cand),
    )
