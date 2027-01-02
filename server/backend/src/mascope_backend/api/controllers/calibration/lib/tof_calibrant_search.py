"""
Find a TOF file's calibrants by a consensus in TOF space.

The TOF fit is absolute: it fits each calibrant peak's TOF index ``i`` to its
calibrant's exact mass, ``i = p1 * sqrt(m) + p2`` (Tofwerk's mode 0). The
file's own m/z axis, the acquisition software's until a fit replaces it, is
used for one thing only: finding the calibrants. Matched within a window of
where that axis puts each line, they are lost as soon as the axis is further
off than the window, and peaks beside them that happen to agree are fitted
instead (GitHub #2776).

So the calibrants are found by the axis on which the most of them agree,
whatever the file's axis says:

1. Each calibrant line has candidates: the most intense peaks within a
   window of where the file's axis puts it, wider than any drift seen. The
   node searches a window as wide as the drift seen first, and a wider one
   only when too few ions agree there (``TofCalibrationHandler``).
2. Every two candidates of two different ions make a hypothesis: the mode-0
   axis through both. One whose slope p1 is far from the file's own is
   dropped; two candidates of nearby lines can make an axis of any slope.
3. A hypothesis is scored by how many ions have a candidate within the
   residual tolerance of it, after it is refitted by least squares to the
   lines it holds: the axis through two candidates is exact at them and
   only as good as they are. The fit's own selection then decides which of
   the lines the axis holds the fit keeps, as it always has. The ions
   counted first are those held by a candidate its ion's other lines do
   not contradict (below), then all the ions held. Axes that find as many
   are told apart by how many ions they find within a tighter tolerance,
   then by the intensity of the lines they found.
4. Each line takes its most intense candidate within the tolerance of the
   winning axis, contradicted or not.

A candidate is contradicted when another line of its ion should show and does
not (:func:`contradicted`). An ion's lines keep their abundance ratio, and the
file's axis is off by the same ppm at two lines a few Th apart. So a candidate
of S/N 169 on Br2-'s 159.835 line says that its 157.837 line, half as
abundant, shows at S/N 87 at the same offset; where no peak does, the
candidate is a chance peak, not Br2-. On a bromide TOF whose Br2- and Br3-
had all but gone, faint peaks in their windows agreed with Br- on an axis of
their own, and counted as three ions they beat the right axis, which held Br-
and BrH2O- alone (MAS-1810). An ion offered with one line is never
contradicted, so a set of single-line ions is searched as it was.

A contradicted candidate is not dropped: it still counts after the
uncontradicted ones, and the axis that wins still takes it. Dropped outright,
it took real calibrants away: on a normal day of that TOF it moved 23 of 48
fits by more than 5 ppm at 400 Th.

A hypothesis need not include the reagent ion. The collection marks none,
and agreement is the evidence: four or five ions within 15 ppm of one axis do
not line up by chance, while a reagent ion whose own line sits further than
the tolerance from the axis the others agree on is one the fit would drop
anyway.

An instrument with a fixed exponent (``instrument.tof_fixed_p3``) is fitted on
``i = p1 * m**p3 + p2``, and its calibrants are searched for on that axis too:
the same search with ``m**p3`` in place of ``sqrt(m)``, so that the lines are
held to the tolerance on the axis they are then fitted on. Lines between 46 and
240 Th on a curve of p3 = 0.50003 sit up to 13 ppm off the square root fitted
to them, most of the 15 ppm tolerance.

This is a RANSAC search ([Fischler and Bolles, 1981](https://doi.org/10.1145/358669.358692)),
exhaustive rather than random: a TOF collection offers a handful of lines and a
few candidates each, so every pair is tried.
"""

from dataclasses import dataclass

import numpy as np


#: Hypotheses scored at once: each is an array over every candidate.
_CHUNK = 4096


@dataclass(frozen=True)
class Candidates:
    """The peaks a fit may take for each calibrant line.

    ``L`` lines and at most ``K`` candidates each; a line with fewer has its
    remaining places padded (``peak`` -1, ``tof`` NaN).
    """

    #: Each line's exact m/z, (L,).
    exact_mz: np.ndarray
    #: Each line's ion, as an index, (L,): lines of one ion count once.
    ion: np.ndarray
    #: Each candidate's TOF index, (L, K).
    tof: np.ndarray
    #: Each candidate's intensity, (L, K).
    intensity: np.ndarray
    #: Each candidate's peak, as an index into the peaks searched, (L, K).
    peak: np.ndarray
    #: Whether another line of the candidate's ion contradicts it
    #: (:func:`contradicted`), False for padding, (L, K).
    contradicted: np.ndarray


@dataclass(frozen=True)
class Consensus:
    """The axis most calibrant ions agree on, and the peak each line takes."""

    #: The mode-0 axis, ``i = p1 * sqrt(m) + p2``, or the one of the p3 the
    #: search was given, ``i = p1 * m**p3 + p2``.
    p1: float
    p2: float
    #: Each line's peak, as an index into the peaks searched, or -1 where
    #: no candidate of the line is within the tolerance of the axis, (L,).
    peak: np.ndarray
    #: How many lines, and how many ions, found a peak.
    n_lines: int
    n_ions: int
    #: How many ions the axis holds a candidate of that no other line of
    #: the ion contradicts.
    n_uncontradicted_ions: int


def linear_mass(mz: np.ndarray, p3: float | None) -> np.ndarray:
    """What the TOF index is linear in: ``sqrt(m)``, or ``m**p3`` on an
    instrument whose exponent is fixed."""
    return np.sqrt(mz) if p3 is None else np.power(mz, p3)


def search(
    candidates: Candidates,
    reference_p1: float,
    tolerance_ppm: float,
    tight_ppm: float,
    p1_prior: float,
    p3: float | None = None,
) -> Consensus | None:
    """The axis on which the most calibrant ions find a peak.

    :param candidates: Each line's candidates.
    :param reference_p1: The slope p1 of the file's own axis, against the
        same :func:`linear_mass`.
    :param tolerance_ppm: How far a candidate may sit from an axis and still
        count, in ppm of its line's exact m/z: the fit's residual tolerance.
    :param tight_ppm: The tighter tolerance that tells apart axes finding as
        many ions.
    :param p1_prior: The share of ``reference_p1`` a hypothesis' slope may
        differ from it by.
    :param p3: The instrument's fixed exponent; None for a square root.
    :return: The winning axis and the peak each line takes from it; None
        when no two candidates of two ions make a hypothesis within the
        prior.
    """
    n_lines, n_candidates = candidates.tof.shape
    flat = np.flatnonzero(np.isfinite(candidates.tof.ravel()))
    line = flat // n_candidates
    x = linear_mass(candidates.exact_mz, p3)[line]
    y = candidates.tof.ravel()[flat]
    ion = candidates.ion[line]

    first, second = np.triu_indices(flat.size, k=1)
    # Lines are told apart by their m/z, so two of two ions never share one
    pair = ion[first] != ion[second]
    first, second = first[pair], second[pair]
    p1 = (y[first] - y[second]) / (x[first] - x[second])
    p2 = y[first] - p1 * x[first]
    plausible = np.abs(p1 / reference_p1 - 1.0) <= p1_prior
    p1, p2 = p1[plausible], p2[plausible]
    if p1.size == 0:
        return None

    best = None
    for start in range(0, p1.size, _CHUNK):
        chunk = _score(
            candidates,
            p1[start : start + _CHUNK],
            p2[start : start + _CHUNK],
            tolerance_ppm,
            tight_ppm,
            p3,
        )
        if best is None or chunk[0] > best[0]:
            best = chunk
    score, (axis_p1, axis_p2), chosen = best
    found = chosen >= 0
    peak = np.where(
        found,
        candidates.peak[np.arange(n_lines), np.where(found, chosen, 0)],
        -1,
    )
    return Consensus(
        p1=float(axis_p1),
        p2=float(axis_p2),
        peak=peak,
        n_lines=int(found.sum()),
        n_ions=int(np.unique(candidates.ion[found]).size),
        # The score leads with them (``_score``)
        n_uncontradicted_ions=score[0],
    )


def _score(
    candidates: Candidates,
    p1: np.ndarray,
    p2: np.ndarray,
    tolerance_ppm: float,
    tight_ppm: float,
    p3: float | None,
) -> tuple[tuple, tuple[float, float], np.ndarray]:
    """The best of some hypotheses, refitted to the lines each finds.

    :return: The best one's score, its refitted axis, and the column of the
        candidate each line takes under it, -1 for none.
    """
    _, chosen = _within(candidates, p1, p2, tolerance_ppm, p3)
    p1, p2 = _refit(candidates, p1, p2, chosen, p3)
    error, chosen = _within(candidates, p1, p2, tolerance_ppm, p3)
    tight, _ = _within(candidates, p1, p2, tight_ppm, p3)
    found = chosen >= 0

    n_uncontradicted = _ions(
        candidates,
        (np.isfinite(error) & ~candidates.contradicted[None, :, :]).any(axis=2),
    )
    n_ions = _ions(candidates, found)
    n_tight = _ions(candidates, np.isfinite(tight).any(axis=2))
    rows = np.arange(p1.size)[:, None]
    lines = np.arange(found.shape[1])[None, :]
    taken = np.where(found, chosen, 0)
    intensity = np.where(
        found, np.nan_to_num(candidates.intensity[lines, taken], nan=0.0), 0.0
    ).sum(axis=1)
    residual = np.where(found, np.abs(error[rows, lines, taken]), 0.0).sum(
        axis=1
    ) / np.maximum(found.sum(axis=1), 1)

    # More ions held by an uncontradicted candidate, then more ions, then
    # more ions held tight, then more intensity, then the smaller mean
    # residual; among the rest, the first one met
    order = np.lexsort((residual, -intensity, -n_tight, -n_ions, -n_uncontradicted))
    winner = int(order[0])
    score = (
        int(n_uncontradicted[winner]),
        int(n_ions[winner]),
        int(n_tight[winner]),
        float(intensity[winner]),
        -float(residual[winner]),
    )
    return score, (p1[winner], p2[winner]), chosen[winner]


def contradicted(
    exact_mz: np.ndarray,
    ion: np.ndarray,
    abundance: np.ndarray,
    candidate_mz: np.ndarray,
    candidate_snr: np.ndarray,
    peak_mz: np.ndarray,
    tolerance_ppm: float,
    snr_threshold: float,
) -> np.ndarray:
    """Which candidates another line of their ion contradicts.

    A candidate is contradicted when another line of its ion should be
    visible and is not:

    - should be visible: the candidate's S/N times the other line's
      abundance over its own line's is at least the S/N gate;
    - is not: no peak the search was given lies within the residual
      tolerance of the place at the candidate's own ppm offset from that
      other line, on the file's axis.

    An ion offered with one line is never contradicted.

    :param exact_mz: Each line's exact m/z, (L,).
    :param ion: Each line's ion, as an index, (L,).
    :param abundance: Each line's relative abundance, (L,).
    :param candidate_mz: Each candidate's m/z on the file's axis, NaN for
        padding, (L, K).
    :param candidate_snr: Each candidate's S/N, NaN for padding, (L, K).
    :param peak_mz: The m/z of every peak the search was given, on the
        file's axis.
    :param tolerance_ppm: The fit's residual tolerance, in ppm.
    :param snr_threshold: The S/N gate the peaks the search was given passed.
    :return: (L, K), False for padding.
    """
    exact_mz = np.asarray(exact_mz, dtype=np.float64)
    candidate_mz = np.asarray(candidate_mz, dtype=np.float64)
    candidate_snr = np.asarray(candidate_snr, dtype=np.float64)
    peak_mz = np.asarray(peak_mz, dtype=np.float64)
    # Each candidate's place on the file's axis relative to its line's
    shift = candidate_mz / exact_mz[:, None]
    result = np.zeros(candidate_mz.shape, dtype=bool)
    for line in range(exact_mz.size):
        others = np.flatnonzero(ion == ion[line])
        for other in others[others != line]:
            expected = exact_mz[other] * shift[line]
            # Padding is NaN, and compares as neither visible nor seen
            with np.errstate(invalid="ignore"):
                visible = (
                    candidate_snr[line] * abundance[other] / abundance[line]
                    >= snr_threshold
                )
                error = 1e6 * (peak_mz[None, :] / expected[:, None] - 1.0)
                seen = (np.abs(error) <= tolerance_ppm).any(axis=1)
            result[line] |= visible & ~seen
    return result


def _within(
    candidates: Candidates,
    p1: np.ndarray,
    p2: np.ndarray,
    tolerance_ppm: float,
    p3: float | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Each candidate's error under each axis, and each line's pick.

    :return: The error in ppm of each candidate under each axis, NaN where it
        is outside the tolerance, (H, L, K); and the column of the most
        intense candidate within it on each line, -1 for none, (H, L).
    """
    tof = candidates.tof[None, :, :]
    flight = (tof - p2[:, None, None]) / p1[:, None, None]
    with np.errstate(invalid="ignore"):
        mz = flight**2 if p3 is None else flight ** (1 / p3)
        error = 1e6 * (mz / candidates.exact_mz[None, :, None] - 1.0)
        # Mode 0 squares the flight time: a peak before the offset p2 would
        # read a mirrored mass, which is no reading
        within = (np.abs(error) <= tolerance_ppm) & (flight > 0)
    intensity = np.nan_to_num(candidates.intensity, nan=0.0)
    ranked = np.where(within, intensity[None, :, :], -np.inf)
    chosen = np.where(within.any(axis=2), np.argmax(ranked, axis=2), -1)
    return np.where(within, error, np.nan), chosen


def _refit(
    candidates: Candidates,
    p1: np.ndarray,
    p2: np.ndarray,
    chosen: np.ndarray,
    p3: float | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Each axis refitted by least squares to the lines it found.

    The axis through two candidates passes exactly through them, so a third
    line's error under it is the error of those two as much as its own. An
    axis with fewer than two lines to refit to, which only a degenerate
    hypothesis has, is kept as it was.
    """
    found = chosen >= 0
    lines = np.arange(found.shape[1])[None, :]
    weight = found.astype(np.float64)
    x = linear_mass(candidates.exact_mz, p3)[None, :]
    y = np.where(found, candidates.tof[lines, np.where(found, chosen, 0)], 0.0)
    sw = weight.sum(axis=1)
    sx = (weight * x).sum(axis=1)
    sy = (weight * y).sum(axis=1)
    sxx = (weight * x * x).sum(axis=1)
    sxy = (weight * x * y).sum(axis=1)
    determinant = sw * sxx - sx * sx
    solvable = (sw >= 2) & (determinant > 0)
    safe = np.where(solvable, determinant, 1.0)
    fitted_p1 = (sw * sxy - sx * sy) / safe
    fitted_p2 = (sy - fitted_p1 * sx) / np.where(solvable, sw, 1.0)
    return np.where(solvable, fitted_p1, p1), np.where(solvable, fitted_p2, p2)


def _ions(candidates: Candidates, found: np.ndarray) -> np.ndarray:
    """How many ions each axis found a line of.

    :param found: Whether each axis found each line, (H, L).
    :return: (H,)
    """
    n_ions = int(candidates.ion.max()) + 1 if candidates.ion.size else 0
    membership = np.zeros((found.shape[1], n_ions), dtype=np.float64)
    membership[np.arange(found.shape[1]), candidates.ion] = 1.0
    return ((found.astype(np.float64) @ membership) > 0).sum(axis=1)
