"""The instrument class and the TOF test set: facts, with no verdict.

The reference engine's level rules assess a source only where its width model
resolves at least :data:`ORBITRAP_R200` at m/z 200, or where it is a TOF-class
batch whose mass axis was fitted; every other source reads ``NA`` (peaky's
contract at ``v0.11.0b1``, section 1.2). On a TOF batch they read the mass
axis, the isotope lines, silicon, the split and the reagent differently
(section 1.3). This module holds those rules as Mascope measures their inputs,
for the identification level to read (MAS-1634). Nothing reads them yet
(``docs/dev/assignment_levels.md``, "The fact map", the run and the source).

**The instrument class** (:func:`instrument_class_record`): R(200) of the
file's width model and the class it gives, ``orbitrap`` at
:data:`ORBITRAP_R200` or more, else ``tof``, and none without a width model.
The file's type (``.raw``, ``.h5``) is Mascope's class; the contract's reads
the width alone, so an Orbitrap file at R(200) 30,000 is TOF-class here. A run
is assessed only on an Orbitrap-class file: a TOF-class file is assessed on
its batch, with the TOF test set, and only where the batch fitted an axis.

**The axis** (:func:`fit_residual_axis`, :class:`TofAxis`). Mascope fits each
TOF file's mass axis on its calibration collection's lines and applies it to
the file's m/z (``calibration_mz_fit``). The contract reads such a batch by
the residual axis, centred where the applied fit leaves the reference ions.
That axis is pooled here from the batch's files' calibration records
(``quality.points``): one row per calibrant ion kept in at least
:data:`AXIS_MIN_OCC` of the batch's fitted files, its residual the median over
them. The centre is their median, constant over m/z; sigma is the scaled MAD
about it, at least :data:`SIGMA_FLOOR_PPM`, and grows by
:data:`GROWTH_PPM_PER_DA` per Da outside the span; the span runs from the
lowest to the highest such ion. An axis needs :data:`AXIS_MIN_IONS` ions.
Mascope fits no self-calibrated TOF axis, so the self-calibrated stretch and
its leave-one-out sigma are recorded as none, and ``tof_extrapolated`` never
holds.

**A pair's window** (:func:`pair_window`, :func:`read_position`): the axis's
centre and sigma at the pair's pooled m/z, its files' median
(:func:`pool_files`), its sigma widened by the pair's own position
uncertainty over its files (:func:`position_uncertainty`). Its mono
ion outside the unwidened window is ``tof_off_window``; an observed m/z past
the span's end, beyond :data:`EDGE_K` sigma of the window there, is
``tof_below_span`` or ``tof_above_span``.

**The lines** (:func:`tof_lines`): only a nominal line that 34S, 37Cl or 81Br
carry at least half of, at :data:`MAJOR_RATIO` of the mono line or more, is
testable (never an M+1 line); only one 37Cl or 81Br carry half of at
:data:`TOF_FACT_RATIO` or more can be a positive fact. Its position tolerance
is :data:`TOF_POS_FWHM` of the line's FWHM. A TOF does not resolve a nominal
line's fine structure, so each nominal shift is one line here.

**Silicon** (:func:`step_components`): a siloxane-step chain links Si
readings one :data:`SILOXANE_STEP` apart; the family is evidenced by a chain
of :data:`SI_CHAIN_MIN` readings the level counts as Assigned. Decision
MAS-1710's 1C reads "Assigned" as a fact: a committed reading at evidence (fit
x plausibility) :data:`ASSIGNED_EVIDENCE` or above that no 5b setter names.
That constant is the level's own, not the tier's band.

**The split** (:func:`twin_channels`): on a TOF, the HNO3 twins
(:data:`TWIN_CHANNELS`) join the decompositions where their base channel is in
the grid; a row read through an acid-cluster channel
(:data:`ACID_CLUSTER_CHANNELS`) is ion-only.

**The reagent carried over** (:func:`carryover`): a bromide TOF batch whose
probe finds NO3- in :data:`CARRY_MIN_OCC` of its spectra and
:data:`CARRY_MIN_CLUSTERS` nitrate clusters of non-reagent neutrals carries
the nitrate reagent over: :data:`CARRY_ADDUCT` joins the competitors'
channels. Mascope's spectra here are the batch's samples.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Optional

import numpy as np
from pyteomics.mass import nist_mass

from mascope_tools.composition.utils import parse_composition, to_hill_order


# --- the instrument class -------------------------------------------------------

#: The m/z the class is read at.
REFERENCE_MZ = 200.0
#: An Orbitrap-class width model resolves at least this at m/z 200
#: (``evidence.ORBITRAP_R200``).
ORBITRAP_R200 = 50_000.0
CLASS_ORBITRAP = "orbitrap"
CLASS_TOF = "tof"
#: Why a source is not assessed.
NOT_ASSESSED_NO_WIDTH = "no_width_model"
NOT_ASSESSED_TOF_FILE = "tof_file"
NOT_ASSESSED_NO_AXIS = "no_tof_axis"


def _finite(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def instrument_class(r200: Any) -> Optional[str]:
    """The contract's class of a width model: ``orbitrap`` at
    :data:`ORBITRAP_R200` or more at m/z 200, ``tof`` below, None without
    one."""
    r = _finite(r200)
    if r is None or r <= 0:
        return None
    return CLASS_ORBITRAP if r >= ORBITRAP_R200 else CLASS_TOF


def instrument_class_record(r200: Any, file_type: Optional[str] = None) -> dict:
    """A run's instrument class, as its record holds it.

    :param r200: The resolving power the file's width model gives at
        :data:`REFERENCE_MZ`, or None where it has none.
    :param file_type: Mascope's class, the file's type (``orbi``, ``tof``).
    :return: ``r200``, the ``class`` it gives, the file's type, and whether
        the run is ``assessed`` on its own: only on an Orbitrap-class file. A
        TOF-class file is assessed on its batch (:data:`NOT_ASSESSED_TOF_FILE`),
        and a file with no width model is not (:data:`NOT_ASSESSED_NO_WIDTH`).
    """
    r = _finite(r200)
    klass = instrument_class(r)
    record: dict = {
        "reference_mz": REFERENCE_MZ,
        "orbitrap_r200": ORBITRAP_R200,
        "r200": None if r is None or r <= 0 else round(r, 1),
        "class": klass,
        "file_type": file_type,
        "assessed": klass == CLASS_ORBITRAP,
    }
    if klass is None:
        record["reason"] = NOT_ASSESSED_NO_WIDTH
    elif klass == CLASS_TOF:
        record["reason"] = NOT_ASSESSED_TOF_FILE
    return record


def batch_class(r200s: Iterable[Any]) -> tuple[Optional[str], Optional[float]]:
    """A batch's class and R(200): the median of its samples' R(200), read
    as one source's width model; (None, None) where no sample has one."""
    values = [r for value in r200s if (r := _finite(value)) is not None and r > 0]
    if not values:
        return None, None
    r = float(np.median(values))
    return instrument_class(r), round(r, 1)


# --- the axis --------------------------------------------------------------------

#: The window's half-width, in sigma.
K_SIGMA = 3.0
#: The least sigma of a TOF axis, in ppm: analyte lines scatter about 1.5 to
#: 2 ppm about a TOF axis even where the reference ions sit tighter
#: (``tofaxis.SIGMA_FLOOR_PPM``).
SIGMA_FLOOR_PPM = 2.0
#: How much sigma grows per Da outside the span (``tofaxis.GROWTH_PPM_PER_DA``).
GROWTH_PPM_PER_DA = 0.03
#: The window's half-width beyond the span's end ions, in sigma: an observed
#: m/z within it of the window at an end is inside (``tofaxis.EDGE_K``).
EDGE_K = 3.0
#: An ion is one of the axis's where the fit kept it in this share of the
#: batch's fitted files (``tofaxis.MIN_OCC``, its occurrence).
AXIS_MIN_OCC = 0.5
#: The ions an axis needs (``tofaxis.MIN_IONS_FEW``).
AXIS_MIN_IONS = 3
#: The MAD's scale to a normal sigma.
MAD_SCALE = 1.4826
#: A self-calibrated stretch is in the window only while its self-calibrants'
#: leave-one-out sigma is at most this (``tofaxis.SELF_SCOPE_MAX_SIGMA_PPM``).
SELF_SCOPE_MAX_SIGMA_PPM = 2.5

#: Why a batch has no axis.
NO_AXIS_NO_FILES = "no_fitted_file"
NO_AXIS_NO_POINTS = "no_points"
NO_AXIS_TOO_FEW_IONS = "too_few_ions"


@dataclass(frozen=True)
class TofAxis:
    """The residual axis a TOF batch's level reads: a constant centre, a
    sigma that grows outside the span, and the span's ends (exact m/z of the
    lowest and the highest ion)."""

    mu: float
    sigma: float
    first: float
    last: float
    n: int
    growth: float = GROWTH_PPM_PER_DA

    def centre(self, mz: float) -> float:
        """The expected error (observed - exact) at an m/z, in ppm."""
        return self.mu

    def sigma_at(self, mz: float) -> float:
        """sigma at an m/z: the axis's inside the span, growing past it."""
        out = max(0.0, mz - self.last) + max(0.0, self.first - mz)
        return self.sigma + self.growth * out

    def _bounds(self) -> tuple[float, float]:
        """The observed m/z past which a position is outside the span: an end
        ion's own peak sits at its m/z plus the axis's offset, so a position
        within :data:`EDGE_K` sigma of the window at an end is inside."""
        lo = self.first * (1 + (self.centre(self.first) - EDGE_K * self.sigma) * 1e-6)
        hi = self.last * (1 + (self.centre(self.last) + EDGE_K * self.sigma) * 1e-6)
        return lo, hi

    def below_span(self, mz: float) -> bool:
        """An observed m/z below the span, past its edge window."""
        return mz < self._bounds()[0]

    def above_span(self, mz: float) -> bool:
        """An observed m/z above the span, past its edge window."""
        return mz > self._bounds()[1]

    def to_json(self) -> dict:
        lo, hi = self._bounds()
        return {
            "model": "constant",
            "mu_ppm": round(self.mu, 4),
            "sigma_ppm": round(self.sigma, 4),
            "span": [round(self.first, 6), round(self.last, 6)],
            "inside_mz": [round(lo, 6), round(hi, 6)],
            "ions": self.n,
            "growth_ppm_per_da": self.growth,
            "edge_k": EDGE_K,
            # Mascope fits no self-calibrated TOF axis (batch.tofselfcal).
            "self_calibrated": None,
        }

    @classmethod
    def from_json(cls, record: Any) -> Optional[TofAxis]:
        """The axis a record holds, or None where it holds none."""
        if not isinstance(record, dict):
            return None
        mu, sigma = _finite(record.get("mu_ppm")), _finite(record.get("sigma_ppm"))
        span = record.get("span") or ()
        if mu is None or sigma is None or len(span) != 2:
            return None
        first, last = _finite(span[0]), _finite(span[1])
        if first is None or last is None:
            return None
        return cls(
            mu=mu,
            sigma=sigma,
            first=first,
            last=last,
            n=int(record.get("ions") or 0),
            growth=_finite(record.get("growth_ppm_per_da")) or GROWTH_PPM_PER_DA,
        )


def calibration_points(record: Any) -> Optional[list[tuple[str, float, float]]]:
    """The calibrant points a TOF file's calibration record kept: each line's
    ion, exact m/z and residual under the fit, in ppm (``quality.points``,
    ``retained``). None where the record holds no fit with its points: no
    record, one the fit failed or never made (``status`` ``failed`` or
    ``unfitted``), or one written before points were kept."""
    if not isinstance(record, dict):
        return None
    if record.get("status") in ("failed", "unfitted"):
        return None
    points = (record.get("quality") or {}).get("points")
    if not isinstance(points, list):
        return None
    kept = []
    for point in points:
        if not isinstance(point, dict) or not point.get("retained"):
            continue
        target = _finite(point.get("target_mz"))
        residual = _finite(point.get("residual_ppm"))
        if target is None or residual is None:
            continue
        kept.append((str(point.get("ion") or round(target, 4)), target, residual))
    return kept


def fit_residual_axis(
    files: Mapping[str, Optional[Sequence[tuple[str, float, float]]]],
) -> tuple[Optional[TofAxis], dict]:
    """The batch's residual axis (the module's docstring), and its record.

    :param files: Each TOF file's kept calibrant points
        (:func:`calibration_points`), by sample id; None for a file whose
        record holds none.
    :return: The axis, or None where the batch has none; and a
        JSON-serializable record: ``fitted``, the axis (``axis``) or why not
        (``reason``), how many files held points, the ions it took (exact
        m/z, median residual, files kept in) and the share they needed.
    """
    with_points = {sid: pts for sid, pts in files.items() if pts}
    record: dict = {
        "fitted": False,
        "files": len(files),
        "files_with_points": len(with_points),
        "min_occurrence": AXIS_MIN_OCC,
        "min_ions": AXIS_MIN_IONS,
        "sigma_floor_ppm": SIGMA_FLOOR_PPM,
    }
    if not files:
        record["reason"] = NO_AXIS_NO_FILES
        return None, record
    if not with_points:
        record["reason"] = NO_AXIS_NO_POINTS
        return None, record
    residuals: dict[str, list[float]] = defaultdict(list)
    exact: dict[str, float] = {}
    for points in with_points.values():
        seen: dict[str, float] = {}
        for ion, target, residual in points:
            # One reading per ion and file: the line nearest the axis.
            if ion not in seen or abs(residual) < abs(seen[ion]):
                seen[ion] = residual
                exact[ion] = target
        for ion, residual in seen.items():
            residuals[ion].append(residual)
    least = AXIS_MIN_OCC * len(with_points)
    kept = sorted(
        (ion for ion, values in residuals.items() if len(values) >= least),
        key=lambda ion: (exact[ion], ion),
    )
    record["ions"] = [
        {
            "ion": ion,
            "mz": round(exact[ion], 6),
            "residual_ppm": round(float(np.median(residuals[ion])), 4),
            "files": len(residuals[ion]),
        }
        for ion in kept
    ]
    if len(kept) < AXIS_MIN_IONS:
        record["reason"] = NO_AXIS_TOO_FEW_IONS
        return None, record
    values = np.array([float(np.median(residuals[ion])) for ion in kept])
    mu = float(np.median(values))
    sigma = max(float(MAD_SCALE * np.median(np.abs(values - mu))), SIGMA_FLOOR_PPM)
    axis = TofAxis(
        mu=mu, sigma=sigma, first=exact[kept[0]], last=exact[kept[-1]], n=len(kept)
    )
    record.update(fitted=True, axis=axis.to_json())
    return axis, record


# --- a pair's window ------------------------------------------------------------


def pool_files(file_mz: Iterable[Any]) -> Optional[tuple[float, list[float]]]:
    """A pair's pooled m/z, the median of its files' m/z (as the Orbitrap
    window pools a batch peak, ``calibrated_window.peak_window``), and each
    file's offset from it in ppm, which :func:`position_uncertainty` reads.
    None where no file has an m/z."""
    values = [v for value in file_mz if (v := _finite(value)) is not None and v > 0]
    if not values:
        return None
    pooled = float(np.median(values))
    return pooled, [(v - pooled) / pooled * 1e6 for v in values]


def position_uncertainty(offsets_ppm: Iterable[Any]) -> Optional[float]:
    """A pair's own position uncertainty over its files, in ppm: its files'
    m/z against its pooled m/z, sqrt(median offset^2 + (1.4826 MAD)^2 / n)
    (``RunContext.pair_window``). None where no file has an offset."""
    values = np.array(
        [v for value in offsets_ppm if (v := _finite(value)) is not None], dtype=float
    )
    if not len(values):
        return None
    med = float(np.median(values))
    scatter = (
        MAD_SCALE * float(np.median(np.abs(values - med))) / math.sqrt(len(values))
    )
    return math.sqrt(med * med + scatter * scatter)


def pair_window(axis: TofAxis, pooled_mz: float, offsets_ppm: Iterable[Any]) -> dict:
    """A pair's calibrated window on a TOF: the axis's centre and sigma at
    its pooled m/z, and that sigma widened by its position uncertainty, in
    quadrature. The widening serves the competitors only.

    :return: ``mu_ppm``, ``axis_sigma_ppm``, ``position_ppm`` (None where no
        file has an offset) and ``sigma_ppm``, the widened sigma.
    """
    mu, sigma = axis.centre(pooled_mz), axis.sigma_at(pooled_mz)
    spread = position_uncertainty(offsets_ppm)
    widened = math.sqrt(sigma * sigma + (spread or 0.0) ** 2)
    return {
        "mu_ppm": round(mu, 4),
        "axis_sigma_ppm": round(sigma, 4),
        "position_ppm": None if spread is None else round(spread, 4),
        "sigma_ppm": round(widened, 4),
    }


def read_position(
    axis: TofAxis,
    pooled_mz: float,
    exact_mz: Optional[float],
    offsets_ppm: Iterable[Any],
) -> dict:
    """A pair's place on the axis: its window (:func:`pair_window`), its mono
    ion's error at the pooled m/z and z in the unwidened window, and its
    flags: ``tof_off_window`` (outside the unwidened window),
    ``tof_below_span`` and ``tof_above_span`` (past the span's ends), and
    ``tof_extrapolated`` (on a self-calibrated stretch whose leave-one-out
    sigma is above :data:`SELF_SCOPE_MAX_SIGMA_PPM`: Mascope has none, so
    False). Flags no rule could read are left out: an off-window test needs
    the ion's exact m/z."""
    record: dict = {
        "pooled_mz": round(pooled_mz, 6),
        **pair_window(axis, pooled_mz, offsets_ppm),
        "tof_below_span": axis.below_span(pooled_mz),
        "tof_above_span": axis.above_span(pooled_mz),
        "tof_extrapolated": False,
    }
    if exact_mz is not None and exact_mz > 0:
        error = (pooled_mz - exact_mz) / exact_mz * 1e6
        z = (error - record["mu_ppm"]) / record["axis_sigma_ppm"]
        record.update(
            error_ppm=round(error, 4),
            z=round(z, 2),
            tof_off_window=abs(z) > K_SIGMA,
        )
    return record


# --- the lines ------------------------------------------------------------------

#: A line at this share of the mono line or more may test by its height.
MAJOR_RATIO = 0.03
#: The heavy isotopes a TOF tests a nominal line by.
TOF_HEAVY_ISO = frozenset({"34S", "37Cl", "81Br"})
#: ... and the ones that can confirm an element.
TOF_HALO_ISO = frozenset({"37Cl", "81Br"})
#: A TOF line is testable when the heavy isotopes carry this share of it.
TOF_HEAVY_SHARE = 0.5
#: ... and a positive fact may rest on it when 37Cl or 81Br carry that share
#: and it is this share of the mono line or more.
TOF_FACT_RATIO = 0.25
#: The isotope position window: this share of the line's FWHM.
TOF_POS_FWHM = 0.15
#: A testable line lies at most this many nominal Da from the mono line.
MAX_NOMINAL = 6
#: An isotope below this abundance is left out.
_MIN_ABUNDANCE = 1e-6


@lru_cache(maxsize=None)
def _isotopes(element: str) -> tuple[tuple[int, str, float], ...]:
    """An element's isotopes: (nominal shift from the lightest, label,
    abundance), the lightest first; () for an element with no record."""
    table = nist_mass.get(element)
    if not table:
        return ()
    found = sorted(
        (number, abundance)
        for number, (_mass, abundance) in table.items()
        if number and abundance >= _MIN_ABUNDANCE
    )
    if not found:
        return ()
    base = found[0][0]
    return tuple((number - base, f"{number}{element}", ab) for number, ab in found)


def _line_shares(counts: Mapping[str, int]) -> dict[int, tuple[float, float, float]]:
    """The ion's nominal lines up to :data:`MAX_NOMINAL`: each one's
    abundance, and the shares of it carried by a heavy isotope a TOF tests
    and by 37Cl or 81Br. Read as one distribution per nominal shift and per
    whether a component holds such an isotope."""
    # state -> probability; state = (shift, holds a heavy, holds a halogen)
    dist: dict[tuple[int, bool, bool], float] = {(0, False, False): 1.0}
    for element, count in counts.items():
        isotopes = _isotopes(element)
        if not isotopes or count <= 0:
            continue
        for _ in range(int(count)):
            step: dict[tuple[int, bool, bool], float] = defaultdict(float)
            for (shift, heavy, halo), p in dist.items():
                for delta, label, abundance in isotopes:
                    moved = shift + delta
                    if moved > MAX_NOMINAL:
                        continue
                    step[
                        (
                            moved,
                            heavy or label in TOF_HEAVY_ISO,
                            halo or label in TOF_HALO_ISO,
                        )
                    ] += p * abundance
            dist = step
    lines: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for (shift, heavy, halo), p in dist.items():
        line = lines[shift]
        line[0] += p
        if heavy:
            line[1] += p
        if halo:
            line[2] += p
    return {shift: (a, h / a, x / a) for shift, (a, h, x) in lines.items() if a > 0}


def tof_lines(
    ion_formula: Optional[str],
    mono_mz: Optional[float] = None,
    resolution: Optional[float] = None,
) -> Optional[list[dict]]:
    """An ion's nominal isotope lines as a TOF reads them (the module's
    docstring).

    :param ion_formula: The ion, charge signs and all (``C2HF3O2Br-``).
    :param mono_mz: Its mono line's m/z, for the position tolerance.
    :param resolution: The resolving power its FWHM is read at.
    :return: One record per line from M+1 to M+:data:`MAX_NOMINAL` at
        :data:`MAJOR_RATIO` / 10 of the mono line or more: its ``nominal``
        shift, ``ratio`` to the mono line, the shares the heavy isotopes and
        the halogen isotopes carry, ``testable``, ``fact``, and
        ``tolerance_da`` where the FWHM is known. None where the ion cannot
        be read.
    """
    if not ion_formula:
        return None
    body = ion_formula.strip().rstrip(".•·").rstrip("+-")
    if not body or "[" in body:
        return None
    try:
        counts = {el: int(n) for el, n in parse_composition(body).items() if n}
    except Exception:  # noqa: BLE001 - an ion nobody can parse reads no lines
        return None
    if not counts or any(n < 0 for n in counts.values()):
        return None
    shares = _line_shares(counts)
    mono = shares.get(0, (0.0, 0.0, 0.0))[0]
    if mono <= 0:
        return None
    known = mono_mz is not None and resolution is not None and resolution > 0
    out = []
    for shift in range(1, MAX_NOMINAL + 1):
        if shift not in shares:
            continue
        abundance, heavy, halo = shares[shift]
        ratio = abundance / mono
        if ratio < MAJOR_RATIO / 10:
            continue
        testable = shift >= 2 and heavy >= TOF_HEAVY_SHARE and ratio >= MAJOR_RATIO
        line = {
            "nominal": shift,
            "ratio": round(ratio, 4),
            "heavy_share": round(heavy, 3),
            "halogen_share": round(halo, 3),
            "testable": testable,
            "fact": testable and halo >= TOF_HEAVY_SHARE and ratio >= TOF_FACT_RATIO,
        }
        if known:
            # The line's FWHM at its own m/z, at the resolving power given.
            line["tolerance_da"] = round(
                TOF_POS_FWHM * (mono_mz + shift) / resolution, 5
            )
        out.append(line)
    return out


# --- silicon --------------------------------------------------------------------

#: One dimethylsiloxane unit.
SILOXANE_STEP = {"C": 2, "H": 6, "O": 1, "Si": 1}
#: A TOF opens silicon on a chain of this many Assigned Si readings.
SI_CHAIN_MIN = 3
#: The evidence (fit x plausibility) at or above which a committed reading
#: counts as Assigned (decision MAS-1710, 1C). The level's own constant: a
#: change to the tier's bands moves no level.
ASSIGNED_EVIDENCE = 0.75


def _counts(formula: Optional[str]) -> Optional[dict[str, int]]:
    if not formula:
        return None
    try:
        counts = {el: int(n) for el, n in parse_composition(formula).items() if n}
    except Exception:  # noqa: BLE001 - an unreadable formula is no member
        return None
    return counts or None


def carries(formula: Optional[str], element: str) -> bool:
    """Whether a neutral formula carries an element."""
    counts = _counts(formula)
    return bool(counts) and counts.get(element, 0) > 0


def canonical(formula: Optional[str]) -> Optional[str]:
    """A neutral formula in Hill order, or None where it cannot be read."""
    counts = _counts(formula)
    return to_hill_order(counts) if counts else None


def step_components(
    neutrals: Iterable[Optional[str]], step: Mapping[str, int], need: str
) -> list[frozenset[str]]:
    """The chains among some neutrals: sets of distinct formulas linked one
    ``step`` apart, each member keeping a carbon and no count below zero
    (``context.step_components``), largest first. A carbon-free formula is
    left out of every chain, so the chains do not depend on the order the
    formulas come in.

    :param neutrals: The formulas, in any spelling.
    :param step: The unit (:data:`SILOXANE_STEP`).
    :param need: The element the chain is about, which no member may lose.
    """
    formulas: dict[str, dict[str, int]] = {}
    for neutral in neutrals:
        counts = _counts(neutral)
        # A member keeps a carbon: a carbon-free formula is on no chain,
        # whichever member it would be reached from.
        if counts and counts.get("C", 0) >= 1:
            formulas[to_hill_order(counts)] = counts
    seen: set[str] = set()
    chains: list[frozenset[str]] = []
    for start in sorted(formulas):
        if start in seen:
            continue
        chain, stack = {start}, [start]
        while stack:
            counts = formulas[stack.pop()]
            for sign in (-1, 1):
                moved = dict(counts)
                for element, n in step.items():
                    moved[element] = moved.get(element, 0) + sign * n
                if (
                    moved.get("C", 0) < 1
                    or moved.get(need, 0) < 0
                    or any(n < 0 for n in moved.values())
                ):
                    continue
                name = to_hill_order({el: n for el, n in moved.items() if n})
                if name in formulas and name not in chain:
                    chain.add(name)
                    stack.append(name)
        seen |= chain
        chains.append(frozenset(chain))
    return sorted(chains, key=lambda c: (-len(c), sorted(c)))


def siloxane_chain_of(
    formula: Optional[str], chains: Sequence[frozenset[str]]
) -> frozenset[str]:
    """The siloxane-step chain a formula sits on, among a batch's chains;
    empty where it sits on none."""
    name = canonical(formula)
    for chain in chains:
        if name in chain:
            return chain
    return frozenset()


# --- the split ------------------------------------------------------------------

#: The HNO3 twins: (M - HNO3).HNO3.X- reads the same ion as M.X-, so on a TOF
#: each joins the decompositions where its base channel is in the grid
#: (``context.TOF_TWIN_ADDUCTS``).
TWIN_CHANNELS = {"[M+NO3]-": "[M+HNO3+NO3]-", "[M+Br]-": "[M+HNO3+Br]-"}
#: The nitrate acid-cluster channels: a row read through one is ion-only
#: (``evidence.ACID_CLUSTER_ADDUCTS``).
ACID_CLUSTER_CHANNELS = ("[M+HNO3+NO3]-", "[M+H^NO3+^NO3]-")


def _key(notation: Optional[str]) -> str:
    return "".join(str(notation or "").split())


def twin_channels(grid: Iterable[Optional[str]]) -> list[str]:
    """The HNO3 twins whose base channel is in a grid and which the grid
    lacks, in :data:`TWIN_CHANNELS` order."""
    keys = {_key(notation) for notation in grid}
    return [
        twin
        for base, twin in TWIN_CHANNELS.items()
        if _key(base) in keys and _key(twin) not in keys
    ]


def is_acid_cluster(notation: Optional[str]) -> bool:
    """Whether a channel is a nitrate acid cluster (:data:`ACID_CLUSTER_CHANNELS`)."""
    return _key(notation) in {_key(c) for c in ACID_CLUSTER_CHANNELS}


# --- the reagent carried over ---------------------------------------------------

#: The carried-over reagent's cluster channel.
CARRY_ADDUCT = "[M+NO3]-"
#: NO3- itself in this share of the spectra ...
CARRY_MIN_OCC = 0.9
#: ... and this many nitrate clusters of non-reagent neutrals located.
CARRY_MIN_CLUSTERS = 3
#: A cluster is located where it is found in this share of the spectra.
CARRY_CLUSTER_MIN_OCC = AXIS_MIN_OCC
#: The nitrate ion, as the probe reads it.
NITRATE_ION = "NO3-"
#: The nitrate clusters the probe looks for: the [M+NO3]- lines of the
#: non-reagent neutrals of the reference engine's nitrate reference core
#: (``reference_ions``, reagent ``NO3``, at ``v0.11.0b1``), formula-certain
#: ions a dual-reagent instrument carries into its bromide spectra.
CARRY_PROBE_NEUTRALS = (
    "CH2O2",
    "C2H2O4",
    "C2H4O4",
    "C4H4O3",
    "C3H4O4",
    "C2HF3O2",
    "C4H6O4",
    "C4H8O4",
    "C5H6O4",
    "C5H8O4",
)


def carryover(occurrence: Optional[float], located: Sequence[str]) -> dict:
    """The carry-over probe's record on a bromide TOF batch.

    :param occurrence: The share of the batch's spectra NO3- was found in;
        None where it was not asked.
    :param located: The probe's neutrals whose nitrate cluster was found in
        :data:`CARRY_CLUSTER_MIN_OCC` of them.
    :return: ``occurrence``, the ``clusters`` located, the thresholds, and
        ``carried``: whether :data:`CARRY_ADDUCT` joins the competitors'
        channels.
    """
    share = _finite(occurrence)
    clusters = sorted(set(located))
    return {
        "reagent": "NO3",
        "adduct": CARRY_ADDUCT,
        "occurrence": None if share is None else round(share, 3),
        "clusters": clusters,
        "min_occurrence": CARRY_MIN_OCC,
        "min_clusters": CARRY_MIN_CLUSTERS,
        "carried": share is not None
        and share >= CARRY_MIN_OCC
        and len(clusters) >= CARRY_MIN_CLUSTERS,
    }


def thresholds() -> dict:
    """The test set's constants, as a run records them."""
    return {
        "orbitrap_r200": ORBITRAP_R200,
        "k_sigma": K_SIGMA,
        "sigma_floor_ppm": SIGMA_FLOOR_PPM,
        "growth_ppm_per_da": GROWTH_PPM_PER_DA,
        "edge_k": EDGE_K,
        "axis_min_occurrence": AXIS_MIN_OCC,
        "axis_min_ions": AXIS_MIN_IONS,
        "self_scope_max_sigma_ppm": SELF_SCOPE_MAX_SIGMA_PPM,
        "major_ratio": MAJOR_RATIO,
        "heavy_share": TOF_HEAVY_SHARE,
        "fact_ratio": TOF_FACT_RATIO,
        "position_fwhm": TOF_POS_FWHM,
        "si_chain_min": SI_CHAIN_MIN,
        "assigned_evidence": ASSIGNED_EVIDENCE,
        "carry_min_occurrence": CARRY_MIN_OCC,
        "carry_min_clusters": CARRY_MIN_CLUSTERS,
    }


__all__ = [
    "ACID_CLUSTER_CHANNELS",
    "ASSIGNED_EVIDENCE",
    "AXIS_MIN_IONS",
    "AXIS_MIN_OCC",
    "CARRY_ADDUCT",
    "CARRY_MIN_CLUSTERS",
    "CARRY_MIN_OCC",
    "CARRY_PROBE_NEUTRALS",
    "CLASS_ORBITRAP",
    "CLASS_TOF",
    "EDGE_K",
    "K_SIGMA",
    "NITRATE_ION",
    "ORBITRAP_R200",
    "REFERENCE_MZ",
    "SIGMA_FLOOR_PPM",
    "SILOXANE_STEP",
    "SI_CHAIN_MIN",
    "TWIN_CHANNELS",
    "TofAxis",
    "batch_class",
    "calibration_points",
    "canonical",
    "carries",
    "carryover",
    "fit_residual_axis",
    "instrument_class",
    "instrument_class_record",
    "is_acid_cluster",
    "pair_window",
    "pool_files",
    "position_uncertainty",
    "read_position",
    "siloxane_chain_of",
    "step_components",
    "thresholds",
    "tof_lines",
    "twin_channels",
]
