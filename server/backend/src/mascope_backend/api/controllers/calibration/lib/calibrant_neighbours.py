"""
What sits beside a TOF calibrant's peak: the two readings a TOF fit's record
lists on each of its points (``quality.points``,
``TofCalibrationHandler._fitted_on``), and the calibration audit reports per
ion (``tof_calibration_audit``).

A TOF peak is fitted with its width fixed by the instrument function, so no
peak of the store says it is wider than it should be. What the store does
say is where the other peaks are, and how strong. So each reading is a
distance in FWHM, the width ``mz / R(mz)`` the instrument function gives at
the calibrant's m/z, and an intensity ratio. Neither assumes a reagent or a
matrix, and neither is a flag: they record what a flag would rest on, and no
threshold is set here.

- ``neighbour``: the nearest other peak of the fit's polarity. A neighbour
  closer than about one FWHM merges with the calibrant's peak and pulls its
  centroid; the node's overlap filter looks no further than
  ``TOF_OVERLAP_REACH_PPM``, a fraction of a TOF's FWHM.
- ``c13_below``: the peak nearest to ``observed_mz - 1.003355 / z``, whose
  13C line falls near the calibrant, and the shift of the calibrant's
  centroid that line would cause. The 13C line is ``f`` times the peak below,
  ``f = ratio * 0.0107 * n_C``, and a line ``dm`` from the calibrant moves
  the centroid of the two by ``dm * f / (1 + f)``. Where the peak below is a
  line of the calibrant collection, ``n_C`` is its ion's carbon count. Where
  it is not, ``n_C`` is ``floor(m / 14)``, the most carbons a CnH2n chain of
  that mass holds, and the shift is an upper bound (``bound``).

The readings are taken off every peak of the polarity the store keeps (not
weak, not a satellite), before the S/N, the dominance and the overlap
filters choose the candidates: a neighbour those drop is the one to see.
"""

import math
from collections.abc import Callable, Iterable

import numpy as np

from mascope_tools.composition.diagnostic_isotopologues import ion_charge
from mascope_tools.composition.utils import parse_composition


#: How far a 13C line sits above its 12C line, in Da: 13C less 12C.
C13_SPACING = 1.003355

#: The 13C line's share of the 12C line per carbon atom: the natural
#: abundance of 13C over that of 12C.
C13_SHARE_PER_CARBON = 0.0107

#: The mass of a CH2 unit, rounded as the bound on the carbon count takes it:
#: a CnH2n chain of mass m holds at most ``floor(m / 14)`` carbons.
CH2_MASS = 14.0

#: Two m/z of one peak, as the store and the matches read it, agree to this
#: share: they are the same float, so this only guards a rounding.
_SAME_PEAK = 1e-9


def carbon_count(ion_formula) -> int | None:
    """How many carbon atoms an ion formula holds; None for no formula.

    :param ion_formula: The ion's formula, its charge at the end (``C7H19N2O+``)
    """
    if not isinstance(ion_formula, str) or not ion_formula.strip():
        return None
    neutral = ion_formula.strip().rstrip("+-")
    try:
        return int(parse_composition(neutral).get("C", 0))
    except Exception:  # noqa: BLE001 - a formula the parser refuses has no count
        return None


def charge_of(ion_formula) -> int:
    """The size of an ion formula's charge; 1 where it writes none."""
    charge = ion_charge(ion_formula) if isinstance(ion_formula, str) else None
    return abs(charge) if charge else 1


def _number(value) -> float | None:
    """A JSON-safe float: None for anything not finite."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _ratio(numerator: float, denominator: float) -> float | None:
    return _number(numerator / denominator) if denominator > 0 else None


class PolarityPeaks:
    """The peaks of one polarity a file's calibrants are read beside.

    :param mz: Each peak's m/z, on the axis the calibrants were matched on
    :param intensity: Each peak's intensity, on one scale for all of them
    :param carbons: The carbon count of each peak a line of the calibrant
        collection was matched to, as ``(peak m/z, ion formula)`` pairs
    """

    def __init__(
        self,
        mz: Iterable[float],
        intensity: Iterable[float],
        carbons: Iterable[tuple[float, object]] = (),
    ):
        mz = np.asarray(mz, dtype=np.float64)
        intensity = np.nan_to_num(np.asarray(intensity, dtype=np.float64), nan=0.0)
        order = np.argsort(mz, kind="stable")
        self.mz = mz[order]
        self.intensity = intensity[order]
        #: Each peak's carbon count where a collection line names it, -1
        #: where none does. A peak is one line's reading
        #: (``_one_reading_per_peak``), so it is named once.
        self.carbons = np.full(self.mz.size, -1, dtype=int)
        for peak_mz, formula in carbons:
            count = carbon_count(formula)
            index = self._index_of(peak_mz)
            if count is not None and index is not None:
                self.carbons[index] = count

    def _index_of(self, mz: float) -> int | None:
        """The index of the peak at this m/z, None where no peak is."""
        if self.mz.size == 0 or not math.isfinite(mz):
            return None
        index = int(np.argmin(np.abs(self.mz - mz)))
        return index if abs(self.mz[index] - mz) <= _SAME_PEAK * abs(mz) else None


def point_readings(
    observed_mz: float,
    ion_formula,
    peaks: PolarityPeaks,
    resolution_function: Callable,
) -> dict:
    """The two readings beside one calibrant's peak.

    :param observed_mz: The m/z of the peak the calibrant was matched to
    :param ion_formula: The calibrant's ion formula, which gives the charge
    :param peaks: The file's peaks of the fit's polarity
    :param resolution_function: The instrument's resolving power at an m/z
    :return: ``neighbour`` and ``c13_below``, each None where the file has no
        other peak (or the calibrant no m/z):

        - ``neighbour``: ``mz``, the nearest other peak's m/z;
          ``offset_mz``, its distance from the calibrant's peak, signed, in
          Th; ``distance_fwhm``, that distance in FWHM; ``ratio``, its
          intensity over the calibrant peak's.
        - ``c13_below``: ``mz``, the m/z of the peak nearest to
          ``observed_mz - 1.003355 / z``; ``offset_mz`` and
          ``distance_fwhm``, how far its 13C line falls from the calibrant's
          peak; ``ratio``, the peak's intensity over the calibrant peak's;
          ``n_carbon``, the carbon count taken; ``shift_ppm``, the shift of
          the calibrant's centroid that line would cause, signed, in ppm;
          ``bound``, whether the count, and so the shift, is the upper bound.
    """
    none = {"neighbour": None, "c13_below": None}
    observed = _number(observed_mz)
    if observed is None or observed <= 0 or peaks.mz.size < 2:
        return none
    own = int(np.argmin(np.abs(peaks.mz - observed)))
    others = np.delete(np.arange(peaks.mz.size), own)
    own_intensity = float(peaks.intensity[own])
    power = float(np.asarray(resolution_function(np.array([observed])))[0])
    fwhm = observed / power if power > 0 else math.nan

    near = others[np.argmin(np.abs(peaks.mz[others] - observed))]
    offset = float(peaks.mz[near]) - observed
    neighbour = {
        "mz": _number(peaks.mz[near]),
        "offset_mz": _number(offset),
        "distance_fwhm": _number(abs(offset) / fwhm),
        "ratio": _ratio(float(peaks.intensity[near]), own_intensity),
    }

    charge = charge_of(ion_formula)
    spacing = C13_SPACING / charge
    below = others[np.argmin(np.abs(peaks.mz[others] - (observed - spacing)))]
    below_mz = float(peaks.mz[below])
    line_offset = below_mz + spacing - observed
    ratio = _ratio(float(peaks.intensity[below]), own_intensity)
    known = int(peaks.carbons[below])
    bound = known < 0
    n_carbon = int(below_mz * charge // CH2_MASS) if bound else known
    shift = None
    if ratio is not None:
        share = ratio * C13_SHARE_PER_CARBON * n_carbon
        shift = _number(1e6 * line_offset * share / (1 + share) / observed)
    c13_below = {
        "mz": _number(below_mz),
        "offset_mz": _number(line_offset),
        "distance_fwhm": _number(abs(line_offset) / fwhm),
        "ratio": ratio,
        "n_carbon": n_carbon,
        "shift_ppm": shift,
        "bound": bound,
    }
    return {"neighbour": neighbour, "c13_below": c13_below}
